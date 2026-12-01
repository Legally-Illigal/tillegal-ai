"""Recognize only hosted Supabase identities whose endpoint encodes a project ref."""

import re
from urllib.parse import parse_qs, urlsplit


def check_exact_database_identity(rest_url, database_url):
    """Reject known cross-project wiring without revealing configuration values."""
    if rest_url is None or database_url is None:
        return
    try:
        rest = urlsplit(str(rest_url))
        db = urlsplit(database_url.get_secret_value())
        if db.scheme not in {"postgres", "postgresql"} or set(parse_qs(db.query, keep_blank_values=True)) - {
            "sslmode",
            "connect_timeout",
        }:
            # Additional libpq URI options can override endpoint identity.
            return
        rest_ref = re.fullmatch(r"([a-z0-9]{20})\.supabase\.co", rest.hostname or "")
        direct = re.fullmatch(r"db\.([a-z0-9]{20})\.supabase\.co", db.hostname or "")
        pooler = re.fullmatch(r"[^.]+\.pooler\.supabase\.com", db.hostname or "") and re.fullmatch(
            r"[^.]+\.([a-z0-9]{20})", db.username or ""
        )
    except ValueError:
        return
    pg_ref = direct or pooler
    if rest_ref and pg_ref and rest_ref[1] != pg_ref[1]:
        raise ValueError("EXACT_LOOKUP_SUPABASE_PROJECT_MISMATCH")
