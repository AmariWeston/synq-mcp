"""
Default-On PII Pseudonymisation & Pre-Strip Duplicate Identity Detection
========================================================================
Ensures raw member names, emails, and phone numbers NEVER leave the local
boundary into Claude or ChatGPT tool outputs.

Workflow:
  1. Run `detect_duplicate_identities` in memory on raw rows (catching duplicate
     accounts by normalised email, phone, or exact normalised full name).
  2. Immediately map every raw `member_id` to a salted SHA-256 token `M_<10hex>`
     and strip all PII fields before constructing canonical events.
  3. Optionally write a local-only lookup CSV on disk (never returned over MCP)
     so operators can resolve flagged member tokens internally.
"""

from __future__ import annotations

import csv
import hashlib
import re
import secrets
import unicodedata
from collections import defaultdict
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Set, Tuple

PII_FIELD_NAMES: Set[str] = {
    "name",
    "member_name",
    "full_name",
    "first_name",
    "last_name",
    "client_name",
    "customer_name",
    "email",
    "member_email",
    "client_email",
    "customer_email",
    "phone",
    "mobile",
    "telephone",
    "phone_number",
    "address",
    "dob",
    "date_of_birth",
}


def _norm_email(val: Optional[str]) -> str:
    return (val or "").strip().lower()


def _norm_phone(val: Optional[str]) -> str:
    digits = re.sub(r"\D+", "", str(val or ""))
    return digits[-10:] if len(digits) >= 7 else ""


def _norm_name(val: Optional[str]) -> str:
    if not val:
        return ""
    text = unicodedata.normalize("NFKD", str(val)).encode("ascii", "ignore").decode("ascii")
    text = re.sub(r"[^a-zA-Z\s]", " ", text).lower()
    return " ".join(text.split())


@dataclass
class DuplicateCandidate:
    """Pseudonymised duplicate-identity pair safe to expose in audit output."""
    member_token_a: str
    member_token_b: str
    match_reason: str  # "exact_email" | "exact_phone" | "exact_normalised_name"
    confidence: str    # "high" | "medium"

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


class PIIPseudonymiser:
    """Deterministic within a session; random cryptographic salt by default."""

    def __init__(
        self,
        *,
        salt: Optional[str] = None,
        pseudonymise_instructors: bool = False,
    ) -> None:
        self._salt = salt if salt is not None else secrets.token_hex(16)
        self._pseudonymise_instructors = pseudonymise_instructors
        self._member_raw_to_token: Dict[str, str] = {}
        self._member_token_to_raw: Dict[str, str] = {}
        self._member_token_to_label: Dict[str, str] = {}
        self._instructor_raw_to_token: Dict[str, str] = {}

    def _hash_token(self, prefix: str, raw_id: str) -> str:
        digest = hashlib.sha256(f"{self._salt}:{prefix}:{raw_id}".encode("utf-8")).hexdigest()[:10]
        return f"{prefix}_{digest}"

    def tokenise_member(self, raw_member_id: str, *, local_label: Optional[str] = None) -> str:
        raw_clean = str(raw_member_id).strip()
        tok = self._member_raw_to_token.get(raw_clean)
        if tok is None:
            tok = self._hash_token("M", raw_clean)
            self._member_raw_to_token[raw_clean] = tok
            self._member_token_to_raw[tok] = raw_clean
        if local_label and tok not in self._member_token_to_label:
            self._member_token_to_label[tok] = str(local_label).strip()
        return tok

    def tokenise_instructor(self, raw_instructor_id: Optional[str]) -> Optional[str]:
        if raw_instructor_id is None:
            return None
        raw_clean = str(raw_instructor_id).strip()
        if not raw_clean:
            return None
        if not self._pseudonymise_instructors:
            return raw_clean
        tok = self._instructor_raw_to_token.get(raw_clean)
        if tok is None:
            tok = self._hash_token("I", raw_clean)
            self._instructor_raw_to_token[raw_clean] = tok
        return tok

    def strip_pii_fields(self, row: Dict[str, Any]) -> Dict[str, Any]:
        """Return a shallow copy with all known PII columns removed."""
        return {k: v for k, v in row.items() if str(k).strip().lower() not in PII_FIELD_NAMES}

    def write_local_lookup_csv(self, output_path: str | Path) -> int:
        """Write local-only token -> raw ID / display label CSV (never transmitted over MCP)."""
        path = Path(output_path)
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("w", newline="", encoding="utf-8") as f:
            writer = csv.writer(f)
            writer.writerow(["member_token", "raw_member_id", "local_label"])
            for tok in sorted(self._member_token_to_raw.keys()):
                writer.writerow([
                    tok,
                    self._member_token_to_raw[tok],
                    self._member_token_to_label.get(tok, ""),
                ])
        return len(self._member_token_to_raw)

    @property
    def member_count(self) -> int:
        return len(self._member_raw_to_token)


def detect_duplicate_identities(
    raw_rows: Iterable[Dict[str, Any]],
    pseudonymiser: PIIPseudonymiser,
    *,
    member_id_key: str = "member_id",
) -> List[DuplicateCandidate]:
    """
    Inspect raw rows in memory for duplicate member IDs sharing email, phone, or
    normalised full name, returning ONLY pseudonymised token pairs.
    """
    by_email: Dict[str, Set[str]] = defaultdict(set)
    by_phone: Dict[str, Set[str]] = defaultdict(set)
    by_name: Dict[str, Set[str]] = defaultdict(set)

    for row in raw_rows:
        raw_id = row.get(member_id_key) or row.get("principal_id")
        if not raw_id:
            continue
        raw_id_s = str(raw_id).strip()
        if not raw_id_s:
            continue

        name = row.get("full_name") or row.get("member_name") or row.get("name") or row.get("client_name")
        if not name and (row.get("first_name") or row.get("last_name")):
            name = f"{row.get('first_name') or ''} {row.get('last_name') or ''}".strip()
        email = row.get("email") or row.get("member_email") or row.get("client_email")
        phone = row.get("phone") or row.get("mobile") or row.get("phone_number")

        tok = pseudonymiser.tokenise_member(raw_id_s, local_label=str(name) if name else None)
        em = _norm_email(email)
        ph = _norm_phone(phone)
        nm = _norm_name(name)
        if em and "@" in em:
            by_email[em].add(tok)
        if ph:
            by_phone[ph].add(tok)
        if nm and " " in nm:
            by_name[nm].add(tok)

    seen_pairs: Dict[Tuple[str, str], DuplicateCandidate] = {}

    def _record(bucket: Dict[str, Set[str]], reason: str, confidence: str) -> None:
        for tokens in bucket.values():
            if len(tokens) < 2:
                continue
            ordered = sorted(tokens)
            for i in range(len(ordered)):
                for j in range(i + 1, len(ordered)):
                    pk = (ordered[i], ordered[j])
                    if pk not in seen_pairs:
                        seen_pairs[pk] = DuplicateCandidate(
                            member_token_a=pk[0],
                            member_token_b=pk[1],
                            match_reason=reason,
                            confidence=confidence,
                        )

    _record(by_email, "exact_email", "high")
    _record(by_phone, "exact_phone", "high")
    _record(by_name, "exact_normalised_name", "medium")
    return sorted(seen_pairs.values(), key=lambda c: (c.confidence != "high", c.member_token_a, c.member_token_b))
