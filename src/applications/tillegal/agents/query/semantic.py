"""One bounded, injectable semantic model call; no silent deterministic fallback."""

import asyncio
import json
import re
import unicodedata
from dataclasses import dataclass
from typing import Protocol

from pydantic import ValidationError

from src.applications.tillegal.agents.query.agent import QueryPlan, Subquery, understand
from src.applications.tillegal.agents.query.context import (
    classify_model_time,
    parse_context,
    reconcile_missing,
    supplied_context,
)
from src.applications.tillegal.agents.query.prompts import SYSTEM_PROMPT
from src.applications.tillegal.agents.query.schemas import (
    SemanticAnalysis,
    normalize_fact_surface,
    normalize_fact_text,
)
from src.framework.llm.providers.gemini_adapter import GeminiProviderError


# An application adapter implements this boundary using its configured provider.
# Existing shared gateway/provider modules are placeholders and remain untouched.
class StructuredCompletion(Protocol):
    async def __call__(self, *, model: str, system: str, user: str, schema: dict) -> str:
        """Return a single JSON object string from the application's model gateway."""
        ...


def heal_fact_drift(value, question):
    """Normalise GLM's trimmed/padded fact spans to the exact question span.

    GLM sometimes writes text="xác định thiết kế..." against
    source_quote="thiết kế..." (a leading word trimmed from one side). The
    quote stays the extractive owner: when it occurs verbatim in the question,
    text is normalised to it; a fact whose quote is absent from the question is
    dropped instead of failing the whole analysis.
    """
    if not isinstance(value, dict) or not isinstance(value.get("facts"), list):
        return value
    healed = []
    for fact in value["facts"]:
        if not isinstance(fact, dict):
            continue
        text, quote = fact.get("text"), fact.get("source_quote")
        if not isinstance(text, str) or not isinstance(quote, str) or not quote:
            continue
        if quote in question:
            healed.append({**fact, "text": quote})
    value["facts"] = healed
    return value


_CITATION = re.compile(r"(?:điều|khoản)\s+\d+[\w.-]*|điểm\s+[a-zđ]\b|\b\d+/(?:19|20)\d{2}/[\wĐđ-]+", re.I)


def _has_vietnamese_diacritics(value: str) -> bool:
    # Precomposed Vietnamese letters (ã, ệ, ơ...) have combining class 0, so
    # decompose to NFD first and look for actual combining marks.
    return any(unicodedata.category(char) == "Mn" or char in "đĐ" for char in unicodedata.normalize("NFD", value))


def restore_fact_case(value, question):
    """Restore only unique case-insensitive source spans; validators stay authoritative."""
    if not isinstance(value, dict) or not isinstance(value.get("facts"), list):
        return value
    normalized_question = normalize_fact_text(question)
    folded = question.casefold()
    boundaries = {0: 0}
    offset = 0
    for index, char in enumerate(question):
        offset += len(char.casefold())
        boundaries[offset] = index + 1
    for fact in value["facts"]:
        if not isinstance(fact, dict):
            continue
        text, quote = fact.get("text"), fact.get("source_quote")
        if not isinstance(text, str) or not isinstance(quote, str) or not quote:
            continue
        norm_text = normalize_fact_surface(text)
        norm_quote = normalize_fact_surface(quote)
        if not norm_quote:
            continue
        # Fast path only for facts already verbatim in the question; normalized
        # equality alone is not enough because heal_fact_drift (next stage) keeps
        # facts by raw presence, so un-restored variants would be dropped.
        if text == quote and quote in question:
            continue
        needle = norm_quote.casefold()
        if norm_text.casefold() != needle:
            continue
        matches, start = [], 0
        while (position := folded.find(needle, start)) != -1:
            end = position + len(needle)
            if position in boundaries and end in boundaries:
                matches.append((boundaries[position], boundaries[end]))
                if len(matches) > 1:
                    break
            start = position + 1
        if len(matches) == 1:
            start, end = matches[0]
            fact["text"] = fact["source_quote"] = question[start:end]
    return value


class QueryAnalysisError(RuntimeError):
    """Content-free code suitable for the caller; never provider response text."""

    def __init__(self, code: str, *, provider_code=None, http_status=None):
        super().__init__(code)
        self.code = code
        self.provider_code = (
            provider_code if isinstance(provider_code, str) and re.fullmatch(r"GEMINI_[A-Z_]+", provider_code) else None
        )
        self.http_status = http_status if type(http_status) is int and 100 <= http_status <= 599 else None


@dataclass(frozen=True)
class SemanticQueryAgent:
    complete: StructuredCompletion
    model: str
    timeout_seconds: float = 15

    def __post_init__(self) -> None:
        if not self.model.strip() or not 0 < self.timeout_seconds < float("inf"):
            raise ValueError("Explicit model and finite positive timeout required")

    async def understand(self, question: str) -> dict:
        base = understand(question)  # deterministic input/date validation always runs
        if any(q["purpose"] == "document_lookup" for q in base["subqueries"]):
            return base
        if base["intent"] == "quote_lookup" and any(ref["kind"] == "document" for ref in base["citations"]):
            return base
        if base["clarification"] or base["intent"] == "quote_lookup":
            return base
        text = unicodedata.normalize("NFC", question).strip()
        references, temporal = parse_context(text)
        # Exact lookup has already returned above. Constrain the provider to the
        # only intent this semantic call can accept, rather than asking it to guess.
        schema = SemanticAnalysis.model_json_schema()
        schema["properties"]["intent"] = {"type": "string", "enum": ["legal_question", "off_topic"]}
        try:
            async with asyncio.timeout(self.timeout_seconds):
                raw = await self.complete(
                    model=self.model,
                    system=SYSTEM_PROMPT,
                    user=json.dumps(
                        {
                            "question": text,
                            "user_supplied_slots": supplied_context(text),
                            "reference_spans": [item.model_dump(mode="json") for item in references],
                            "temporal_candidates": [item.model_dump(mode="json") for item in temporal],
                        },
                        ensure_ascii=False,
                    ),
                    schema=schema,
                )
        except TimeoutError:
            raise QueryAnalysisError("QUERY_ANALYSIS_TIMEOUT") from None
        except GeminiProviderError as error:
            raise QueryAnalysisError(
                "QUERY_ANALYSIS_PROVIDER_ERROR", provider_code=error.code, http_status=error.http_status
            ) from None
        except Exception:
            raise QueryAnalysisError("QUERY_ANALYSIS_PROVIDER_ERROR") from None
        try:
            if not isinstance(raw, str) or len(raw) > 32000:
                raise ValueError("Response size/type")
            restored = heal_fact_drift(restore_fact_case(json.loads(raw), text), text)
            analysis = SemanticAnalysis.model_validate_json(json.dumps(restored, ensure_ascii=False))
            normalized_text = normalize_fact_text(text)
            if any(
                not (normalized_quote := normalize_fact_surface(fact.source_quote))
                or normalized_quote not in normalized_text
                for fact in analysis.facts
            ):
                raise ValueError("Unsupported fact")
            model_times = []
            planning_warnings = []
            for mention in analysis.temporal_mentions:
                role = classify_model_time(mention, text, references, temporal)
                if role == "reference":
                    planning_warnings.append("MODEL_REFERENCE_RECLASSIFIED")
                elif role == "negated_time":
                    planning_warnings.append("NEGATED_TEMPORAL_REFERENCE_IGNORED")
                else:
                    model_times.append(mention)
            if analysis.intent == "off_topic":
                # The model cannot know what a cited instrument contains (recent
                # local resolutions are beyond its knowledge), so its scope
                # judgment must not gate explicit document citations: the
                # retrieval corpus decides. The judge abstains honestly when the
                # corpus lacks the cited document.
                if any(ref.kind == "document" for ref in references):
                    # Accumulation requires at least one issue per round; the
                    # deterministic base searches the original question verbatim
                    # and maps issues 1:1, mirroring the semantic-plan shape.
                    issues = [item["text"] for item in base["subqueries"]] or [text]
                    return {
                        **base,
                        "issues": issues,
                        "search_objectives": [
                            {"query_index": index, "issue_indices": [index]} for index in range(len(issues))
                        ],
                        "planning_warnings": list(
                            dict.fromkeys([*base.get("planning_warnings", []), "DOCUMENT_CITATION_OVERRIDES_SCOPE"])
                        ),
                    }
                if analysis.scope_confidence == "uncertain":
                    # Uncertain scope must not gate retrieval either: the model's
                    # domain guess stays a guess. Proceed with the original
                    # question; the judge abstains honestly when the corpus has
                    # nothing relevant, and the workflow stops early on zero
                    # relevant coverage instead of burning refine rounds.
                    issues = [item["text"] for item in base["subqueries"]] or [text]
                    return {
                        **base,
                        "issues": issues,
                        "search_objectives": [
                            {"query_index": index, "issue_indices": [index]} for index in range(len(issues))
                        ],
                        "planning_warnings": list(
                            dict.fromkeys([*base.get("planning_warnings", []), "SCOPE_UNCERTAIN_PROCEED"])
                        ),
                    }
                # Out-of-scope or conversational input: stop after this single
                # provider call with a friendly reply instead of burning the
                # retrieval/judge/summary stages on an unanswerable run.
                return QueryPlan(
                    **{
                        **base,
                        "intent": "off_topic",
                        "domain": "unknown",
                        "clarification": None,
                        "direct_reply": analysis.direct_reply,
                        "subqueries": [Subquery(text=text, purpose="topic")],
                        "issues": [],
                        "facts": [],
                        "missing_information": [],
                        "analysis_method": "llm",
                        "analysis_model": self.model,
                        "planning_warnings": ["OFF_TOPIC_SHORT_CIRCUIT"],
                    }
                ).model_dump()
            if analysis.intent != "legal_question":
                raise ValueError("Model cannot promote an ordinary question to exact lookup")
            generated = " ".join(
                [item.issue + " " + item.search_query for item in analysis.issues]
                + analysis.missing_information
                + ([analysis.clarification] if analysis.clarification else [])
            )
            # Reject citation-like references not literally supplied by the user.
            # This is a conservative guard, not proof of semantic correctness.
            if any(m.group().casefold() not in text.casefold() for m in _CITATION.finditer(generated)):
                raise ValueError("Unsupported citation")
            if set(re.findall(r"\d+", generated)) - set(re.findall(r"\d+", text)):
                raise ValueError("Unsupported numeric fact or provision")
            queries = list(dict.fromkeys(item.search_query.strip() for item in analysis.issues))
            if analysis.clarification and not queries:
                # Clarification-only plan: keep the deterministic base subqueries
                # (QueryPlan requires at least one), but empty issues/objectives.
                # route_query short-circuits on clarification before any search.
                missing, consistency_warnings = reconcile_missing(text, analysis.missing_information)
                return QueryPlan(
                    **{
                        **base,
                        "domain": analysis.domain,
                        "clarification": analysis.clarification,
                        "issues": [],
                        "search_objectives": [],
                        "analysis_method": "llm",
                        "analysis_model": self.model,
                        "facts": [fact.model_dump() for fact in analysis.facts],
                        "missing_information": missing,
                        "planning_warnings": list(
                            dict.fromkeys([*base.get("planning_warnings", []), *consistency_warnings])
                        ),
                        "temporal_scope": list(dict.fromkeys(base["temporal_scope"] + model_times)),
                    }
                ).model_dump()
            # GLM behind vLLM batching occasionally returns ASCII-folded Vietnamese
            # search queries. BM25 recall depends on diacritics matching the indexed
            # corpus, so a fully unaccented rewrite of an accented question falls
            # back to the deterministic plan (which searches the original question).
            if _has_vietnamese_diacritics(text) and not any(_has_vietnamese_diacritics(query) for query in queries):
                return {
                    **base,
                    "planning_warnings": list(
                        dict.fromkeys([*base.get("planning_warnings", []), "SEMANTIC_QUERY_FOLDED_FALLBACK"])
                    ),
                }
            links = [
                {
                    "query_index": index,
                    "issue_indices": [
                        issue_index
                        for issue_index, item in enumerate(analysis.issues)
                        if item.search_query.strip() == query
                    ],
                }
                for index, query in enumerate(queries)
            ]
            # Shared context is copied only from verified source spans. Alleged
            # legal provisions/questions are not promoted to scenario facts.
            context = []
            for fact in analysis.facts:
                if not re.search(r"có phải|đúng không|\?", fact.text, re.I) and not parse_context(fact.text)[0]:
                    if fact.text not in context and sum(map(len, context)) + len(fact.text) <= 600:
                        context.append(fact.text)
            for supplied in supplied_context(text).values():
                if not any(supplied in item for item in context):
                    context.append(supplied)
            for index, query in enumerate(queries):
                omitted_context = [item for item in context if item.casefold() not in query.casefold()]
                if omitted_context:
                    queries[index] += "; tình huống người dùng: " + "; ".join(omitted_context)
            missing, consistency_warnings = reconcile_missing(text, analysis.missing_information)
            planning_warnings.extend(consistency_warnings)
            # One objective can safely retain all citation spans supplied in
            # this question. Multiple objectives require semantic association,
            # so never copy every citation into every unrelated search query.
            if len(queries) == 1:
                references = list(dict.fromkeys(match.group() for match in _CITATION.finditer(text)))
                omitted = [reference for reference in references if reference.casefold() not in queries[0].casefold()]
                if omitted:
                    queries[0] += " " + " ".join(omitted)
            if any(not query for query in queries):
                raise ValueError("Blank search objective")
            if analysis.scope_confidence == "uncertain":
                planning_warnings.append("SCOPE_UNCERTAIN_PROCEED")
            return QueryPlan(
                **{
                    **base,
                    "domain": analysis.domain,
                    "clarification": analysis.clarification,
                    "subqueries": [Subquery(text=query, purpose="question_part") for query in queries],
                    "analysis_method": "llm",
                    "analysis_model": self.model,
                    "facts": [fact.model_dump() for fact in analysis.facts],
                    "issues": [item.issue for item in analysis.issues],
                    "missing_information": missing,
                    "search_objectives": links,
                    "planning_warnings": list(dict.fromkeys(planning_warnings)),
                    "temporal_scope": list(dict.fromkeys(base["temporal_scope"] + model_times)),
                }
            ).model_dump()
        except (ValidationError, ValueError, TypeError):
            raise QueryAnalysisError("QUERY_ANALYSIS_INVALID_RESPONSE") from None
