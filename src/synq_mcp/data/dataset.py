"""
In-Memory BookingDataset & Zero-Friction Operator Ingestion
===========================================================
Loads attendance, booking, or check-in exports from CSV, SQLite, or in-memory
dicts for ANY membership or community-based business (fitness studios, gyms,
private clubs, racquet/golf clubs, coworking, wellness, cohorts, hospitality):
  - Minimum 3 required columns: member_id, session_id, session_start
  - Automatic alias mapping for bsport, Mindbody, Glofox, Mariana Tek, Momence,
    plus generic club, coworking, event, and community exports
  - Pre-strip duplicate-identity detection + default-on PII pseudonymisation
  - Clean separation of past events (<= as_of) vs future bookings (> as_of)
    for holiday-immunity without lookahead leakage into graph analytics
"""

from __future__ import annotations

import csv
import sqlite3
from collections import defaultdict
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Sequence, Set, Tuple

from synq_mcp.core.event_graph import (
    DatasetEvidenceAudit,
    EventKind,
    EvidenceClassification,
    UniversalEventGraph,
    ensure_utc,
    is_pseudo_or_staff_member,
)
from .privacy import DuplicateCandidate, PIIPseudonymiser, detect_duplicate_identities

COLUMN_ALIASES: Dict[str, Tuple[str, ...]] = {
    "member_id": (
        "member_id",
        "principal_id",
        "participant_id",
        "client_id",
        "customer_id",
        "user_id",
        "attendee_id",
        "guest_id",
        "subscriber_id",
        "account_id",
        "patron_id",
        "contact_id",
        "member",
        "client_uid",
    ),
    "session_id": (
        "session_id",
        "class_id",
        "event_id",
        "gathering_id",
        "offering_id",
        "booking_session_id",
        "tee_time_id",
        "court_session_id",
        "meeting_id",
        "container_id",
        "occurrence_id",
        "schedule_id",
        "activity_id",
    ),
    "session_start": (
        "session_start",
        "start_time",
        "session_datetime",
        "event_start",
        "event_datetime",
        "class_start",
        "class_datetime",
        "start_datetime",
        "date_start",
        "checkin_time",
        "check_in_time",
        "visit_datetime",
        "timestamp",
        "date",
    ),
    "instructor_id": (
        "instructor_id",
        "instructor",
        "instructor_name",
        "host_id",
        "host",
        "host_name",
        "facilitator_id",
        "facilitator",
        "teacher_id",
        "teacher",
        "coach_id",
        "coach",
        "lead_id",
        "lead_name",
        "pro_id",
        "pro_name",
        "therapist_id",
        "therapist_name",
        "staff_id",
        "trainer",
    ),
    "class_type": (
        "class_type",
        "discipline",
        "class_name",
        "event_type",
        "event_name",
        "format",
        "category",
        "program",
        "program_name",
        "court_type",
        "experience_type",
        "activity",
        "activity_name",
        "service_name",
        "session_type",
    ),
    "status": (
        "status",
        "booking_status",
        "attendance_status",
        "checkin_status",
        "state",
    ),
    "attended_flag": (
        "attended",
        "attended_flag",
        "checked_in",
        "is_attended",
    ),
    "capacity_limit": (
        "capacity",
        "capacity_limit",
        "max_capacity",
        "max_attendees",
        "max_participants",
        "spots",
        "seats",
        "beds",
        "slots",
        "tables",
        "room_capacity",
    ),
    "amount_paid": (
        "amount_paid",
        "revenue",
        "price",
        "amount",
        "net_revenue",
        "gross_amount",
    ),
    "venue_id": (
        "venue_id",
        "location_id",
        "location",
        "studio_id",
        "club_id",
        "club_name",
        "space_id",
        "space_name",
        "chapter_id",
        "community_id",
        "site_id",
        "branch_id",
    ),
    "booked_at": (
        "booked_at",
        "booked_dt",
        "booking_date",
        "created_at",
    ),
    "cancelled_at": (
        "cancelled_at",
        "cancelled_dt",
        "canceled_at",
    ),
    "pass_name": (
        "pass_name",
        "membership_name",
        "membership_type",
        "pass",
        "plan_name",
        "tier",
        "pricing_option",
        "product_name",
        "ticket_type",
        "rate_plan",
        "package_name",
    ),
    "booking_source": (
        "booking_source",
        "source",
        "channel",
        "booking_channel",
        "origin",
        "acquisition_channel",
        "marketplace",
        "provider",
        "aggregator",
        "sales_channel",
    ),
    "member_name": (
        "full_name",
        "member_name",
        "client_name",
        "customer_name",
        "name",
    ),
    "first_name": ("first_name", "firstname", "given_name"),
    "last_name": ("last_name", "lastname", "surname"),
    "member_email": ("email", "member_email", "client_email", "customer_email"),
    "phone": ("phone", "mobile", "phone_number", "telephone"),
}

PRESET_COLUMN_MAPS: Dict[str, Dict[str, str]] = {
    "bsport": {
        "member_id": "member_id",
        "session_id": "offer_id",
        "session_start": "date_start",
        "instructor_id": "coach_name",
        "class_type": "meta_activity_name",
        "status": "booking_status",
        "capacity_limit": "max_capacity",
        "venue_id": "establishment_name",
    },
    "mindbody": {
        "member_id": "Client ID",
        "session_id": "Class ID",
        "session_start": "Start Date/Time",
        "instructor_id": "Instructor",
        "class_type": "Class Name",
        "status": "Signed In",
        "capacity_limit": "Capacity",
        "venue_id": "Location",
    },
    "glofox": {
        "member_id": "member_id",
        "session_id": "class_id",
        "session_start": "start_time",
        "instructor_id": "trainer_name",
        "class_type": "class_name",
        "status": "status",
        "capacity_limit": "capacity",
        "venue_id": "branch_id",
    },
    "mariana_tek": {
        "member_id": "user_id",
        "session_id": "class_session_id",
        "session_start": "start_datetime",
        "instructor_id": "instructor_name",
        "class_type": "class_type_name",
        "status": "reservation_status",
        "capacity_limit": "spot_count",
        "venue_id": "location_name",
    },
    "momence": {
        "member_id": "Customer ID",
        "session_id": "Session ID",
        "session_start": "Starts At",
        "instructor_id": "Teacher",
        "class_type": "Session Name",
        "status": "Checked In",
        "capacity_limit": "Capacity",
        "venue_id": "Location",
    },
}


def _resolve_column_mapping(
    headers: Sequence[str],
    *,
    preset: Optional[str] = None,
    column_map: Optional[Dict[str, str]] = None,
) -> Dict[str, str]:
    """Map canonical field names -> actual header names in the source file."""
    lower_to_actual = {str(h).strip().lower(): str(h) for h in headers}
    resolved: Dict[str, str] = {}

    if preset and preset.strip().lower() in PRESET_COLUMN_MAPS:
        for canon, src in PRESET_COLUMN_MAPS[preset.strip().lower()].items():
            if src.strip().lower() in lower_to_actual:
                resolved[canon] = lower_to_actual[src.strip().lower()]

    for canon, aliases in COLUMN_ALIASES.items():
        if canon in resolved:
            continue
        for alias in aliases:
            if alias.lower() in lower_to_actual:
                resolved[canon] = lower_to_actual[alias.lower()]
                break

    if column_map:
        for canon, src in column_map.items():
            if src in headers:
                resolved[canon] = src
            elif str(src).strip().lower() in lower_to_actual:
                resolved[canon] = lower_to_actual[str(src).strip().lower()]

    return resolved


def inspect_csv_schema(csv_path: str | Path, *, sample_rows: int = 20) -> Dict[str, Any]:
    """
    Inspect CSV headers and inferred data types WITHOUT exposing raw PII cell values.
    Safe to call from Claude or ChatGPT to verify or override column mapping.
    """
    path = Path(csv_path)
    if not path.exists():
        raise FileNotFoundError(f"CSV file not found: {path}")

    with path.open("r", encoding="utf-8-sig", newline="") as f:
        reader = csv.DictReader(f)
        headers = list(reader.fieldnames or [])
        rows = []
        for idx, row in enumerate(reader):
            if idx >= sample_rows:
                break
            rows.append(row)

    inferred_map = _resolve_column_mapping(headers)
    pii_detected = [
        h for h in headers
        if h.strip().lower() in {a.lower() for k in ("member_name", "first_name", "last_name", "member_email", "phone") for a in COLUMN_ALIASES[k]}
    ]

    col_profiles: List[Dict[str, Any]] = []
    for h in headers:
        non_empty = [str(r.get(h) or "").strip() for r in rows if str(r.get(h) or "").strip()]
        dt_hits = sum(1 for v in non_empty if ensure_utc(v) is not None)
        num_hits = 0
        for v in non_empty:
            try:
                float(v)
                num_hits += 1
            except ValueError:
                pass
        if not non_empty:
            inferred_type = "empty_in_sample"
        elif dt_hits >= max(1, int(0.8 * len(non_empty))):
            inferred_type = "datetime"
        elif num_hits >= max(1, int(0.8 * len(non_empty))):
            inferred_type = "numeric"
        else:
            inferred_type = "string"
        col_profiles.append({
            "column": h,
            "inferred_type": inferred_type,
            "non_empty_in_sample": len(non_empty),
            "flagged_as_pii_stripped": h in pii_detected,
        })

    missing_required = [req for req in ("member_id", "session_id", "session_start") if req not in inferred_map]
    return {
        "file_name": path.name,
        "columns": col_profiles,
        "auto_mapped": {k: v for k, v in inferred_map.items() if k not in {"member_name", "first_name", "last_name", "member_email", "phone"}},
        "missing_required": missing_required,
        "pii_columns_detected_and_will_be_stripped": pii_detected,
        "available_presets": sorted(PRESET_COLUMN_MAPS.keys()),
    }


@dataclass
class BookingDataset:
    """
    Clean, in-memory, PII-stripped operator booking dataset ready for
    UniversalGraphEngine, MemberStateEngine, and all MCP diagnostic tools.
    """
    source_name: str
    as_of: datetime
    events: List[Dict[str, Any]]
    audit: DatasetEvidenceAudit
    future_booked_members: Set[str] = field(default_factory=set)
    future_booking_counts: Dict[str, int] = field(default_factory=dict)
    duplicate_candidates: List[DuplicateCandidate] = field(default_factory=list)
    pseudonymiser: PIIPseudonymiser = field(default_factory=PIIPseudonymiser)
    column_mapping_used: Dict[str, str] = field(default_factory=dict)

    @property
    def member_tokens(self) -> List[str]:
        return sorted({ev["principal_id"] for ev in self.events})

    @property
    def session_ids(self) -> List[str]:
        return sorted({ev["session_id"] for ev in self.events})

    def audit_summary(self) -> Dict[str, Any]:
        return {
            "source_name": self.source_name,
            "as_of": self.as_of.isoformat(),
            "unique_members": len(self.member_tokens),
            "unique_sessions": len(self.session_ids),
            "future_booked_members_count": len(self.future_booked_members),
            "duplicate_identity_candidates_count": len(self.duplicate_candidates),
            "duplicate_identity_candidates": [d.to_dict() for d in self.duplicate_candidates[:25]],
            "evidence_audit": self.audit.to_dict(),
            "pii_pseudonymised": True,
        }

    @classmethod
    def from_rows(
        cls,
        raw_rows: Iterable[Dict[str, Any]],
        *,
        source_name: str = "in_memory",
        preset: Optional[str] = None,
        column_map: Optional[Dict[str, str]] = None,
        as_of: Optional[datetime] = None,
        excluded_domains: Sequence[str] = (),
        salt: Optional[str] = None,
        pseudonymise_instructors: bool = False,
    ) -> "BookingDataset":
        raw_list = list(raw_rows)
        if not raw_list:
            now = ensure_utc(as_of) or datetime.now(timezone.utc)
            _, empty_audit = UniversalEventGraph.build_canonical_events([], source_dataset=source_name)
            return cls(source_name=source_name, as_of=now, events=[], audit=empty_audit)

        headers = list(raw_list[0].keys())
        mapping = _resolve_column_mapping(headers, preset=preset, column_map=column_map)
        missing = [req for req in ("member_id", "session_id", "session_start") if req not in mapping]
        if missing:
            raise ValueError(
                f"Missing required columns {missing}. Detected headers: {headers}. "
                f"Supply `column_map` or choose a preset from {sorted(PRESET_COLUMN_MAPS.keys())}."
            )

        pseudonymiser = PIIPseudonymiser(salt=salt, pseudonymise_instructors=pseudonymise_instructors)

        # Normalize raw rows onto canonical keys BEFORE PII stripping (strictly in memory)
        normalised_raw: List[Dict[str, Any]] = []
        parsed_dts_all: List[datetime] = []
        for row in raw_list:
            nr: Dict[str, Any] = {}
            for canon, src_col in mapping.items():
                nr[canon] = row.get(src_col)
            # Combine first_name + last_name if member_name absent
            if not nr.get("member_name") and (nr.get("first_name") or nr.get("last_name")):
                nr["member_name"] = f"{nr.get('first_name') or ''} {nr.get('last_name') or ''}".strip()
            dt_val = ensure_utc(nr.get("session_start"))
            if dt_val is not None:
                parsed_dts_all.append(dt_val)
            normalised_raw.append(nr)

        # Determine effective as_of: explicit > max past/observed session date
        if as_of is not None:
            effective_as_of = ensure_utc(as_of)
            assert effective_as_of is not None
        elif parsed_dts_all:
            # Default as_of is 1 second after max timestamp in the historical export
            # so all historical sessions are included without cutting off the latest day
            effective_as_of = max(parsed_dts_all)
        else:
            effective_as_of = datetime.now(timezone.utc)

        # 1. Detect duplicates in memory before stripping PII (outputs tokens only!)
        duplicates = detect_duplicate_identities(normalised_raw, pseudonymiser, member_id_key="member_id")

        # 2. Separate future bookings (> effective_as_of) & pseudonymise / strip PII
        past_sanitised: List[Dict[str, Any]] = []
        future_counts: Dict[str, int] = defaultdict(int)

        for nr in normalised_raw:
            raw_mid = nr.get("member_id")
            raw_sid = nr.get("session_id")
            if not raw_mid or not raw_sid:
                continue

            # Evaluate staff/pseudo exclusion on raw name/email BEFORE stripping them
            excl_reason = is_pseudo_or_staff_member(
                name=nr.get("member_name"),
                email=nr.get("member_email"),
                excluded_domains=excluded_domains,
            )

            tok_member = pseudonymiser.tokenise_member(
                str(raw_mid),
                local_label=str(nr["member_name"]) if nr.get("member_name") else None,
            )
            tok_inst = pseudonymiser.tokenise_instructor(nr.get("instructor_id"))

            dt_val = ensure_utc(nr.get("session_start"))
            st_lower = str(nr.get("status") or "").strip().lower()
            is_cancelled = any(bad in st_lower for bad in ("cancel", "no_show", "noshow", "no-show", "absent"))

            # Future booking detection (only when explicit as_of precedes some rows)
            if as_of is not None and dt_val is not None and dt_val > effective_as_of:
                if not is_cancelled and not excl_reason:
                    future_counts[tok_member] += 1
                continue

            sanitised = pseudonymiser.strip_pii_fields(nr)
            sanitised["member_id"] = tok_member
            sanitised["principal_id"] = tok_member
            sanitised["session_id"] = str(raw_sid).strip()
            if tok_inst is not None:
                sanitised["instructor_id"] = tok_inst
            else:
                sanitised.pop("instructor_id", None)
            if excl_reason:
                sanitised["exclusion_reason"] = excl_reason

            past_sanitised.append(sanitised)

        # Build canonical events via UniversalEventGraph (without re-cutting off events at exact max_dt)
        canonical_events, audit = UniversalEventGraph.build_canonical_events(
            past_sanitised,
            source_dataset=source_name,
            as_of=None,  # Future rows already cleanly separated above
            filter_excluded=True,
            excluded_domains=excluded_domains,
        )

        # Strip any leftover mapping reference to PII columns before storing summary
        safe_mapping = {
            k: v for k, v in mapping.items()
            if k not in {"member_name", "first_name", "last_name", "member_email", "phone"}
        }
        return cls(
            source_name=source_name,
            as_of=effective_as_of,
            events=canonical_events,
            audit=audit,
            future_booked_members=set(future_counts.keys()),
            future_booking_counts=dict(future_counts),
            duplicate_candidates=duplicates,
            pseudonymiser=pseudonymiser,
            column_mapping_used=safe_mapping,
        )

    @classmethod
    def from_csv(
        cls,
        csv_path: str | Path,
        *,
        preset: Optional[str] = None,
        column_map: Optional[Dict[str, str]] = None,
        as_of: Optional[datetime] = None,
        excluded_domains: Sequence[str] = (),
        salt: Optional[str] = None,
        pseudonymise_instructors: bool = False,
    ) -> "BookingDataset":
        path = Path(csv_path)
        if not path.exists():
            raise FileNotFoundError(f"CSV file not found: {path}")
        with path.open("r", encoding="utf-8-sig", newline="") as f:
            rows = list(csv.DictReader(f))
        return cls.from_rows(
            rows,
            source_name=path.name,
            preset=preset,
            column_map=column_map,
            as_of=as_of,
            excluded_domains=excluded_domains,
            salt=salt,
            pseudonymise_instructors=pseudonymise_instructors,
        )

    @classmethod
    def from_sqlite(
        cls,
        db_path: str | Path,
        *,
        table_or_query: str = "bookings",
        preset: Optional[str] = None,
        column_map: Optional[Dict[str, str]] = None,
        as_of: Optional[datetime] = None,
        excluded_domains: Sequence[str] = (),
        salt: Optional[str] = None,
        pseudonymise_instructors: bool = False,
    ) -> "BookingDataset":
        path = Path(db_path)
        if not path.exists():
            raise FileNotFoundError(f"SQLite database not found: {path}")
        q_clean = table_or_query.strip()
        if q_clean.lower().startswith("select "):
            query = q_clean
        else:
            # Strict identifier guard against SQL injection
            if not q_clean.replace("_", "").isalnum():
                raise ValueError(f"Invalid SQLite table name: {table_or_query!r}")
            query = f'SELECT * FROM "{q_clean}"'

        conn = sqlite3.connect(f"file:{path}?mode=ro", uri=True)
        conn.row_factory = sqlite3.Row
        try:
            cur = conn.execute(query)
            rows = [dict(r) for r in cur.fetchall()]
        finally:
            conn.close()

        return cls.from_rows(
            rows,
            source_name=f"{path.name}:{q_clean[:40]}",
            preset=preset,
            column_map=column_map,
            as_of=as_of,
            excluded_domains=excluded_domains,
            salt=salt,
            pseudonymise_instructors=pseudonymise_instructors,
        )
