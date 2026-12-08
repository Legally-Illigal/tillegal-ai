"""Standalone bounded Query refinement. No retrieval, graph changes or retries."""

import asyncio
import re
import unicodedata
from copy import deepcopy
from dataclasses import asdict, dataclass, field
from datetime import date
from typing import Literal, Self

from pydantic import ConfigDict, Field, StrictStr, field_validator, model_validator

from src.applications.tillegal.agents.judge.adapter import NativeJudgeResult, restore_judge_carrier
from src.applications.tillegal.agents.judge.schemas import validate_output
from src.applications.tillegal.agents.judge.support import canonical_json, strict_json
from src.applications.tillegal.agents.query.agent import QueryPlan, Subquery, understand
from src.applications.tillegal.agents.query.refine_prompts import REFINE_PROMPT_VERSION, REFINE_SYSTEM_PROMPT
from src.applications.tillegal.agents.query.schemas import SearchObjective, SemanticModel
from src.applications.tillegal.agents.query.semantic import StructuredCompletion


class QueryRefineError(RuntimeError):
    """Public content-free error code; upstream messages are never exposed."""

    def __init__(self, code: str):
        super().__init__(code)
        self.code = code


def normalize_query(text: str) -> str:
    """NFC, collapse Unicode whitespace, casefold; keep Vietnamese accents."""
    return " ".join(unicodedata.normalize("NFC", text).split()).casefold()


def observed_locations(rebuilt, result, incomplete):
    """Bounded source locators only; never pass raw archive text to the planner."""
    by_issue = {c["issue_id"]: set(c["evidence_ids"]) for c in result["issue_checks"] if c["issue_id"] in incomplete}
    rows, seen = [], set()
    question_words = re.findall(r"\w+", normalize_query(rebuilt.judge_input.get("question", "")))
    supplied = {e["evidence_id"] for e in rebuilt.judge_input["evidence"]}
    for eid, entry in rebuilt.evidence_map.items():
        issues = sorted(iid for iid, ids in by_issue.items() if eid in ids)
        if not issues or eid not in supplied:
            continue
        native = entry["native"]
        metadata = native.get("chunk_metadata") or {}
        breadcrumb = metadata.get("breadcrumb")
        if not isinstance(breadcrumb, str) or not breadcrumb.strip():
            continue
        # Strip the point from the locator: missing siblings belong to the parent clause.
        parts = breadcrumb.split(" > ")
        if parts and parts[-1].strip().casefold().startswith("điểm "):
            parts.pop()
        parent = " > ".join(parts)[:1600]
        title = str(native.get("title") or "")[:500]
        identity = (str(native.get("source_document_id") or ""), parent, tuple(issues))
        if identity in seen:
            continue
        seen.add(identity)
        clause = re.search(r"\bKhoản\s+(\d+[a-zđ]?)\b", parent, re.IGNORECASE)
        article = re.search(r"\bĐiều\s+(\d+[a-zđ]?)\b", parent, re.IGNORECASE)
        lookup = (
            f"Toàn bộ khoản {clause[1]} Điều {article[1]} {title}"
            if clause and article and breadcrumb != parent
            else None
        )
        content_words = " " + " ".join(re.findall(r"\w+", normalize_query(native.get("content", "")))) + " "
        overlap = sum(
            size
            for size in range(3, min(8, len(question_words) + 1))
            for start in range(len(question_words) - size + 1)
            if " " + " ".join(question_words[start : start + size]) + " " in content_words
        )
        rows.append(
            {
                "evidence_id": eid,
                "issue_ids": issues,
                "title": title,
                "parent_location": parent,
                "parent_lookup_query": lookup,
                "question_phrase_overlap": overlap,
            }
        )
    # Prefer observed wording matching the requested object, not the first source ID.
    # This is a lexical planning hint, never a legal-support judgment.
    return sorted(rows, key=lambda row: -row["question_phrase_overlap"])[:16]


class RefineCandidate(SemanticModel):
    text: StrictStr = Field(min_length=1, max_length=10000)
    purpose: Literal["lookup", "question_part", "topic"]
    issue_ids: list[StrictStr] = Field(min_length=1, max_length=4)

    @field_validator("text")
    @classmethod
    def searchable_text(cls, value: str) -> str:
        understand(value)  # reuse character/length/nonblank validation, not its plan
        return value

    @field_validator("issue_ids")
    @classmethod
    def unique_ids(cls, values: list[str]) -> list[str]:
        if len(set(values)) != len(values) or any(not 1 <= len(v) <= 256 for v in values):
            raise ValueError("Invalid issue IDs")
        return values


class RefineProposal(SemanticModel):
    candidates: list[RefineCandidate] = Field(max_length=4)
    reason_code: Literal["GAP_SEARCH", "NO_SEARCHABLE_GAP", "MISSING_USER_FACTS"]

    @model_validator(mode="after")
    def coherent_reason(self) -> Self:
        if bool(self.candidates) != (self.reason_code == "GAP_SEARCH"):
            raise ValueError("Reason/candidates mismatch")
        return self


class RefineAudit(SemanticModel):
    candidate_index: int = Field(ge=0, le=3, strict=True)
    text: StrictStr
    normalized_text: StrictStr
    issue_ids: list[StrictStr]
    action: Literal["KEPT", "EXECUTED_DUPLICATE", "CANDIDATE_DUPLICATE"]
    query_index: int | None = Field(default=None, ge=0, le=3, strict=True)


class RefineResult(SemanticModel):
    status: Literal["READY", "NO_NEW_PLAN"]
    reason_code: Literal["NEW_GAP_QUERIES", "ALL_QUERIES_REPEATED", "NO_SEARCHABLE_GAP", "MISSING_USER_FACTS"]
    plan: QueryPlan | None
    audit: list[RefineAudit]
    prompt_version: Literal["query-refine-v1", "query-refine-v2-source-gaps"] = REFINE_PROMPT_VERSION
    planning_source: Literal["refiner", "judge_hint_fallback", "source_location_fallback"] = "refiner"
    model: StrictStr

    @model_validator(mode="after")
    def consistent_result(self) -> Self:
        if (self.status == "READY") != (self.plan is not None):
            raise ValueError("READY alone carries a Search plan")
        if (self.status == "READY") != (self.reason_code == "NEW_GAP_QUERIES"):
            raise ValueError("Invalid result reason")
        return self


class RefineLimits(SemanticModel):
    model_config = ConfigDict(extra="forbid", frozen=True, allow_inf_nan=False)
    max_input_bytes: int = Field(default=2000000, ge=1024, le=8000000, strict=True)
    max_prompt_bytes: int = Field(default=100000, ge=1024, le=240000, strict=True)
    max_output_chars: int = Field(default=32000, ge=128, le=64000, strict=True)
    max_history_queries: int = Field(default=128, ge=1, le=512, strict=True)


def _context(original_question, previous_plan, carrier, as_of_date, query_history, limits):
    """Rebuild trusted adapter projections to detect cross-context/forged mappings."""
    try:
        if not isinstance(carrier, NativeJudgeResult):
            raise ValueError("Native Judge carrier required")
        carrier = deepcopy(carrier)
        plan = QueryPlan.model_validate(deepcopy(previous_plan))
        understand(original_question)
        if original_question != plan.original or plan.clarification or not plan.issues:
            raise ValueError("Original/plan mismatch or clarification pending")
        if type(as_of_date) is date:
            day = as_of_date
        elif isinstance(as_of_date, str) and len(as_of_date) == 10:
            day = date.fromisoformat(as_of_date)
        else:
            raise ValueError("Explicit calendar date required")
        if not isinstance(query_history, list) or len(query_history) > limits.max_history_queries:
            raise ValueError("Bounded executed text history required")
        history = deepcopy(query_history)
        for text in history:
            understand(text)
        payload = [original_question, plan.model_dump(mode="json"), asdict(carrier), day.isoformat(), history]
        if len(canonical_json(payload)) > limits.max_input_bytes:
            raise QueryRefineError("QUERY_REFINE_INPUT_LIMIT")
        restored = restore_judge_carrier(asdict(carrier))
        rebuilt = restored.adapted
        native = rebuilt.native_context
        ji = rebuilt.judge_input
        if native.get("schema_version") in {
            "multi-round-v1",
            "multi-round-packed-v1",
            "multi-round-batched-v1",
            "multi-round-batched-v2",
            "multi-round-batched-v3",
            "multi-round-batched-v4",
        }:
            states = [r["native_state"] for r in native["aggregate"]["search_rounds"]]
        else:
            states = [native]
        if QueryPlan.model_validate(states[-1]["plan"]) != plan or ji["as_of_date"] != day.isoformat():
            raise ValueError("Plan/date differs from assessed context")
        result = validate_output(carrier.judge_result, ji)
        if result["status"] != "INSUFFICIENT":
            raise QueryRefineError("QUERY_REFINE_REQUIRES_INSUFFICIENT")
        executed = {normalize_query(t) for t in history}
        required = [*ji["query_text_history"], *(r["query"] for state in states for r in state["requests"])]
        if not {normalize_query(t) for t in required} <= executed:
            raise ValueError("History omits executed queries")
        incomplete = {c["issue_id"] for c in result["issue_checks"] if c["coverage"] != "full"}
        user = {
            "original_question": original_question,
            "previous_plan": plan.model_dump(mode="json"),
            "as_of_date": day.isoformat(),
            "incomplete_issues": [
                {"issue_id": iid, **entry} for iid, entry in rebuilt.issue_map.items() if iid in incomplete
            ],
            "missing_items": result["missing_items"],
            "next_queries": result["next_queries"],
            "executed_query_history": history,
            "observed_source_locations": observed_locations(rebuilt, result, incomplete),
        }
        return plan, rebuilt.issue_map, incomplete, executed, user
    except QueryRefineError:
        raise
    except (ValueError, TypeError, KeyError, IndexError, AttributeError, RecursionError, OverflowError):
        raise QueryRefineError("QUERY_REFINE_INVALID_INPUT") from None


@dataclass(frozen=True)
class QueryRefiner:
    """One injected async StructuredCompletion call; independent from the graph.

    judge_result must be a NativeJudgeResult, not a bare status dict. query_history
    contains executed query TEXTS, not proposed queries or request IDs.
    """

    complete: StructuredCompletion
    model: str
    timeout_seconds: float = 15
    limits: RefineLimits = field(default_factory=RefineLimits)

    def __post_init__(self) -> None:
        if not self.model.strip() or not 0 < self.timeout_seconds <= 120:
            raise ValueError("Explicit model and timeout in (0,120] required")

    async def refine(
        self,
        original_question: str,
        previous_plan: QueryPlan | dict,
        judge_result: NativeJudgeResult,
        as_of_date: date | str,
        query_history: list[str],
    ) -> RefineResult:
        plan, mapping, incomplete, executed, user = _context(
            original_question,
            previous_plan,
            judge_result,
            as_of_date,
            query_history,
            self.limits,
        )
        schema = RefineProposal.model_json_schema()
        if len(canonical_json([REFINE_SYSTEM_PROMPT, user, schema])) > self.limits.max_prompt_bytes:
            raise QueryRefineError("QUERY_REFINE_PROMPT_LIMIT")
        try:
            async with asyncio.timeout(self.timeout_seconds):
                raw = await self.complete(
                    model=self.model,
                    system=REFINE_SYSTEM_PROMPT,
                    user=canonical_json(user).decode("utf-8"),
                    schema=deepcopy(schema),
                )
        except TimeoutError:
            raise QueryRefineError("QUERY_REFINE_TIMEOUT") from None
        except Exception:
            raise QueryRefineError("QUERY_REFINE_PROVIDER_ERROR") from None
        try:
            if not isinstance(raw, str) or len(raw) > self.limits.max_output_chars:
                raise ValueError("Output size/type")
            proposal = RefineProposal.model_validate(strict_json(raw))
            planning_source = "refiner"
            if any(not set(c.issue_ids) <= incomplete for c in proposal.candidates):
                raise ValueError("Unknown or already covered issue")
            # A model may declare no gap despite a new, already validated Judge hint.
            # Reuse only those hints, without an extra LLM call or invented legal locator.
            if not proposal.candidates and proposal.reason_code == "NO_SEARCHABLE_GAP":
                fallback = []
                targeted = set()
                for location in user["observed_source_locations"]:
                    text = location["parent_lookup_query"]
                    ids = [iid for iid in location["issue_ids"] if iid not in targeted]
                    if text and ids and normalize_query(text) not in executed:
                        fallback.append(RefineCandidate(text=text, purpose="lookup", issue_ids=ids))
                        targeted.update(ids)
                    if len(fallback) == 4:
                        break
                for hint in user["next_queries"]:
                    if len(fallback) == 4:
                        break
                    if hint["target_issue_id"] in targeted:
                        continue
                    if hint["target_issue_id"] in incomplete and normalize_query(hint["text"]) not in executed:
                        fallback.append(
                            RefineCandidate(
                                text=hint["text"],
                                purpose="lookup",
                                issue_ids=[hint["target_issue_id"]],
                            )
                        )
                if fallback:
                    proposal = RefineProposal(candidates=fallback, reason_code="GAP_SEARCH")
                    planning_source = "source_location_fallback" if targeted else "judge_hint_fallback"
            kept, links, seen, audit = [], [], {}, []
            for index, candidate in enumerate(proposal.candidates):
                key = normalize_query(candidate.text)
                position = None
                if key in executed:
                    action = "EXECUTED_DUPLICATE"
                elif key in seen:
                    action = "CANDIDATE_DUPLICATE"
                    position = seen[key]
                    links[position] = sorted(
                        set(links[position]) | {mapping[i]["issue_index"] for i in candidate.issue_ids}
                    )
                else:
                    action = "KEPT"
                    position = len(kept)
                    seen[key] = position
                    kept.append(Subquery(text=candidate.text, purpose=candidate.purpose))
                    links.append(sorted(mapping[i]["issue_index"] for i in candidate.issue_ids))
                audit.append(
                    RefineAudit(
                        candidate_index=index,
                        text=candidate.text,
                        normalized_text=key,
                        issue_ids=candidate.issue_ids,
                        action=action,
                        query_index=position,
                    )
                )
            new_plan = None
            if kept:
                # The model controls only candidate queries/links. Copy every other
                # field from the validated baseline, including analysis provenance.
                new_plan = QueryPlan.model_validate(
                    {
                        **plan.model_dump(),
                        "subqueries": [q.model_dump() for q in kept],
                        "search_objectives": [
                            SearchObjective(query_index=i, issue_indices=ids).model_dump()
                            for i, ids in enumerate(links)
                        ],
                    }
                )
            return RefineResult(
                status="READY" if new_plan else "NO_NEW_PLAN",
                plan=new_plan,
                audit=audit,
                reason_code="NEW_GAP_QUERIES"
                if new_plan
                else ("ALL_QUERIES_REPEATED" if proposal.candidates else proposal.reason_code),
                model=self.model,
                planning_source=planning_source,
            )
        except (ValueError, TypeError, KeyError, RecursionError, OverflowError):
            raise QueryRefineError("QUERY_REFINE_INVALID_RESPONSE") from None
