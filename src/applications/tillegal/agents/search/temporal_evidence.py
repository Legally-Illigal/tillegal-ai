"""Fail closed on known postdated source representations in dated legal advice.

Source effective_from is a reported legal interval, not the date a consolidation
or version came into existence. No authenticated lineage verifier is available
at this boundary, so metadata lineage flags never exempt a postdated source.
"""

from datetime import date

from src.applications.tillegal.retrieval.contracts import RetrievalWarning


def postdated_reason(evidence, as_of_date):
    if evidence.issued_on is not None and evidence.issued_on > as_of_date:
        return "SOURCE_ISSUED_AFTER_AS_OF_DATE"
    if evidence.effective_from is not None and evidence.effective_from > as_of_date:
        return "SOURCE_NOT_YET_EFFECTIVE_AT_AS_OF_DATE"
    if evidence.effective_to is not None and evidence.effective_to <= as_of_date:
        return "SOURCE_EXPIRED_AT_AS_OF_DATE"
    # Explicit legal-version dates only. Crawler/DB updated_at/created_at and
    # storage snapshots do not establish a legal version's date or lineage.
    version = evidence.source_metadata.get("legal_version")
    if isinstance(version, dict):
        for field in ("issued_on", "created_on"):
            value = version.get(field)
            if value is not None:
                try:
                    formed = date.fromisoformat(value) if isinstance(value, str) else None
                except ValueError:
                    formed = None
                if formed is None:
                    return "LEGAL_VERSION_DATE_UNRESOLVED"
                if formed > as_of_date:
                    return "LEGAL_VERSION_CREATED_AFTER_AS_OF_DATE"
    return None


def advice_evidence(request, response):
    """Project usable chunks (including expanded context) without rewriting ranked records."""
    all_items = (*response.evidence, *getattr(response, "expanded_evidence", ()))
    if request.purpose == "document_lookup" or response.status != "OK":
        return all_items, ()
    kept, warnings = [], []
    for evidence in all_items:
        reason = postdated_reason(evidence, request.as_of_date)
        if reason is None:
            kept.append(evidence)
        else:
            warnings.append(
                RetrievalWarning(
                    code=reason,
                    message="Source representation cannot support advice at this date without authenticated lineage.",
                    retrieval_chunk_id=evidence.retrieval_chunk_id,
                )
            )
    return tuple(kept), tuple(warnings)
