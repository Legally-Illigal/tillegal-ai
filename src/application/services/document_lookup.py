"""Identity resolution over stored document fields; expiry is metadata, not exclusion."""

import asyncio

from src.applications.tillegal.agents.query.document import number_key, text_key


class DocumentLookupError(ValueError):
    pass


def select_document(sources, target, allowed_policies):
    requested = number_key(target.number)
    if requested is None:
        raise DocumentLookupError("DOCUMENT_LOOKUP_TARGET_UNRESOLVED")
    matches = [
        s
        for s in sources
        if number_key(s["document_number"]) == requested
        and text_key(s["document_type"]) == text_key(target.document_type)
        and (target.authority is None or text_key(s["issuing_authority"]) == target.authority)
    ]
    if not matches:
        return None
    permitted = [s for s in matches if s["usage_policy"] in allowed_policies]
    if not permitted:
        raise DocumentLookupError("DOCUMENT_LOOKUP_POLICY_EXCLUDED")
    if len(permitted) != 1:
        raise DocumentLookupError("DOCUMENT_LOOKUP_SOURCE_AMBIGUOUS")
    source = permitted[0]
    reported_number = (source.get("raw_metadata") or {}).get("document_attributes", {}).get("docNum")
    if reported_number and number_key(reported_number) != number_key(source["document_number"]):
        raise DocumentLookupError("DOCUMENT_LOOKUP_IDENTITY_CONFLICT")
    return source


class DocumentLookup:
    def __init__(self, repository):
        self.repository = repository

    async def resolve(self, target, request):
        return await asyncio.to_thread(self.repository.resolve, target, request)
