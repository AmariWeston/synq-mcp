"""
Universal Event Graph (Layer 1 — Canonical Event & Evidence Provenance)
=======================================================================
Canonical entity, session, venue, discipline, booking, attendance, and
cancellation ledger with explicit evidence-source classifications.

Architectural Rule:
  Events from heterogeneous datasets (e.g., verified check-in timestamps vs.
  collapsed 'booked' rosters with backfilled booked_at) must NEVER be treated
  as having identical evidential reliability.

  Every normalized event carries explicit evidence provenance:
    - verified_attended     : Confirmed physical attendance / verified check-in
    - recorded_booking      : Reservation exists, physical attendance unverified
    - modelled_exposure     : Exposure inferred from timetable / forward roster
    - insufficient_evidence : Missing, backfilled, or collapsed source fields
"""

from __future__ import annotations

import logging
from collections import Counter, defaultdict
from dataclasses import asdict, dataclass, field
from datetime import date, datetime, timezone
from enum import Enum
from typing import Any, Dict, Iterable, List, Optional, Sequence, Set, Tuple

logger = logging.getLogger("synq_mcp.event_graph")

DEFAULT_PSEUDO_SUBSTRINGS: Tuple[str, ...] = (
    "classpass guest",
    "classpass user",
    "classpass member",
    "walk-in",
    "walk in",
    "testfirstname",
    "test account",
    "kiosk",
    "anonymous guest",
)
DEFAULT_EXCLUDED_EMAIL_DOMAINS: Tuple[str, ...] = ()
DEFAULT_EXCLUDED_EMAIL_EXACT: Tuple[str, ...] = (
    "classpass@classpass.com",
    "wellhub@wellhub.com",
    "gympass@gympass.com",
)


class EvidenceClassification(str, Enum):
    """Source reliability tier for co-attendance and intent events."""
    VERIFIED_ATTENDED = "verified_attended"
    RECORDED_BOOKING = "recorded_booking"
    MODELLED_EXPOSURE = "modelled_exposure"
    INSUFFICIENT_EVIDENCE = "insufficient_evidence"


class EventKind(str, Enum):
    """First-class Layer 1 event types stored without premature discarding."""
    ATTENDANCE = "attendance"
    BOOKING = "booking"
    CANCELLATION = "cancellation"
    PASS_EVENT = "pass_event"
    FORWARD_ROSTER = "forward_roster"


def ensure_utc(dt: Any) -> Optional[datetime]:
    """Parse ISO string or normalize naive datetime to UTC."""
    if dt is None:
        return None
    if isinstance(dt, date) and not isinstance(dt, datetime):
        return datetime(dt.year, dt.month, dt.day, tzinfo=timezone.utc)
    if isinstance(dt, str):
        text = dt.strip()
        if not text:
            return None
        if len(text) == 10 and text[4] == "-" and text[7] == "-":
            text = f"{text}T00:00:00+00:00"
        text = text.replace("Z", "+00:00")
        try:
            parsed = datetime.fromisoformat(text)
        except ValueError:
            return None
        return parsed if parsed.tzinfo else parsed.replace(tzinfo=timezone.utc)
    if isinstance(dt, datetime):
        return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)
    return None


@dataclass
class CanonicalEvent:
    """Layer 1 canonical representation shared across fitness, clubs, golf, padel, and hospitality."""
    principal_id: str
    session_id: str
    parsed_dt: datetime
    venue_id: str = "default_venue"
    venue_type: str = "studio"
    discipline: str = "default"
    event_format: Optional[str] = None
    instructor_id: Optional[str] = None
    observed_group_size: Optional[int] = None
    capacity_limit: Optional[int] = None
    duration_minutes: Optional[int] = None
    participant_role: str = "participant"
    participant_team: Optional[str] = None
    event_kind: str = EventKind.ATTENDANCE.value
    status: Optional[str] = None
    booked_dt: Optional[datetime] = None
    cancelled_dt: Optional[datetime] = None
    evidence_classification: str = EvidenceClassification.VERIFIED_ATTENDED.value
    intent_evidence_classification: str = EvidenceClassification.INSUFFICIENT_EVIDENCE.value
    source_dataset: str = "generic"
    pass_id: Optional[str] = None
    pass_name: Optional[str] = None
    booking_source: Optional[str] = None
    amount_paid: Optional[float] = None
    is_excluded: bool = False
    exclusion_reason: Optional[str] = None
    extra: Dict[str, Any] = field(default_factory=dict)

    def to_event_dict(self) -> Dict[str, Any]:
        """Convert to dict compatible with UniversalGraphEngine."""
        d = asdict(self)
        d["slot_key"] = (
            f"{self.venue_id}|{self.parsed_dt.weekday()}|{self.parsed_dt.strftime('%H:%M')}"
        )
        return d


@dataclass
class DatasetEvidenceAudit:
    """Explicit data-quality & availability contract attached to an event batch."""
    source_dataset: str
    total_raw_rows: int
    retained_rows: int
    excluded_rows: int
    excluded_reasons: Dict[str, int]
    coattendance_evidence: str
    intent_evidence: str
    booking_timestamps_reliable: bool
    cancellation_status_reliable: bool
    attendance_verified: bool
    instructor_ids_available: bool
    capacity_available: bool
    financial_ledger_available: bool
    provenance_available: bool = False
    notes: List[str] = field(default_factory=list)

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


def is_pseudo_or_staff_member(
    name: Optional[str] = None,
    email: Optional[str] = None,
    mean_guest_spots: Optional[float] = None,
    max_mean_guest_spots: float = 1.2,
    extra_excluded_names: Sequence[str] = DEFAULT_PSEUDO_SUBSTRINGS,
    excluded_domains: Sequence[str] = DEFAULT_EXCLUDED_EMAIL_DOMAINS,
    excluded_emails: Sequence[str] = DEFAULT_EXCLUDED_EMAIL_EXACT,
) -> Optional[str]:
    """Documented, reproducible rule for excluding pseudo-accounts, staff, and proxy bots."""
    em = (email or "").strip().lower()
    nm = (name or "").strip().lower()
    if em and em in excluded_emails:
        return "pseudo_aggregator_email"
    if nm in {"classpass", "wellhub", "gympass", "guest", "walkin", "walk-in"}:
        return f"pseudo_name:{nm}"
    for dom in excluded_domains:
        dom_clean = dom.strip().lower().lstrip("@")
        if dom_clean and (em.endswith(f"@{dom_clean}") or f"@{dom_clean}" in em):
            return f"staff_domain:{dom_clean}"
    for sub in extra_excluded_names:
        if sub and (sub in nm or sub in em):
            return f"pseudo_name:{sub}"
    if mean_guest_spots is not None and mean_guest_spots > max_mean_guest_spots:
        return "bulk_guest_proxy"
    return None


def classify_event_evidence(
    status: Optional[str] = None,
    attended_flag: Optional[bool] = None,
    explicit_classification: Optional[str] = None,
    default_classification: str = EvidenceClassification.VERIFIED_ATTENDED.value,
) -> str:
    """Resolve EvidenceClassification without silently upgrading unverified bookings."""
    if explicit_classification in {e.value for e in EvidenceClassification}:
        return explicit_classification
    if attended_flag is True:
        return EvidenceClassification.VERIFIED_ATTENDED.value
    st = (status or "").strip().lower()
    if st in {"attended", "checked_in", "checked-in", "completed", "ok", "verified", "present"}:
        return EvidenceClassification.VERIFIED_ATTENDED.value
    if st in {"booked", "reserved", "registered", "waitlisted", "confirmed"}:
        return EvidenceClassification.RECORDED_BOOKING.value
    if st in {"modelled", "scheduled", "projected", "future_roster"}:
        return EvidenceClassification.MODELLED_EXPOSURE.value
    if (
        attended_flag is False
        or "cancel" in st
        or "no_show" in st
        or "noshow" in st
        or "no-show" in st
        or "absent" in st
        or st in {"missing", "unknown"}
    ):
        return EvidenceClassification.INSUFFICIENT_EVIDENCE.value
    return default_classification


def detect_backfilled_timestamps(dts: Sequence[Optional[datetime]], share_threshold: float = 0.80) -> bool:
    """Detect synthetic bulk-sync backfill when >=80% of booking timestamps share the same calendar day."""
    valid = [dt.date() for dt in dts if dt is not None]
    if len(valid) < 5:
        return len(valid) == 0
    top_count = Counter(valid).most_common(1)[0][1]
    return (top_count / float(len(valid))) >= share_threshold


class UniversalEventGraph:
    """
    Layer 1 canonical event store and dataset normalization / audit interface.
    Retains attendance, bookings, cancellations, and pass transitions with
    explicit evidence-source provenance and zero-lookahead cutoffs.
    """

    @staticmethod
    def build_canonical_events(
        raw_events: Iterable[Dict[str, Any]],
        *,
        source_dataset: str = "generic",
        default_venue_type: str = "studio",
        default_evidence: str = EvidenceClassification.VERIFIED_ATTENDED.value,
        as_of: Optional[datetime] = None,
        filter_excluded: bool = True,
        excluded_domains: Sequence[str] = DEFAULT_EXCLUDED_EMAIL_DOMAINS,
        financial_ledger_available: Optional[bool] = None,
    ) -> Tuple[List[Dict[str, Any]], DatasetEvidenceAudit]:
        """
        Normalize heterogeneous event dicts into Layer 1 canonical dicts + DatasetEvidenceAudit.
        Preserves intent events (booking / cancellation) on rich streams while marking
        bulk-synced / collapsed status feeds as insufficient_evidence.
        """
        cutoff = ensure_utc(as_of) if as_of is not None else None
        raw_list = list(raw_events)
        excluded_reasons: Dict[str, int] = defaultdict(int)
        prelim: List[CanonicalEvent] = []
        booking_dts: List[Optional[datetime]] = []
        statuses: Set[str] = set()
        has_instructor = False
        has_capacity = False
        has_amount = False
        has_verified_att = False
        has_provenance = False

        # Compute member guest spots average if present (bulk guest proxy detection)
        guest_acc: Dict[str, List[float]] = defaultdict(list)
        for ev in raw_list:
            pid = str(ev.get("principal_id") or ev.get("member_id") or "")
            if pid and ev.get("guest_spots") is not None:
                try:
                    guest_acc[pid].append(float(ev["guest_spots"]))
                except (TypeError, ValueError):
                    pass
        mean_guests = {
            pid: (sum(vals) / len(vals)) for pid, vals in guest_acc.items() if vals
        }

        for ev in raw_list:
            pid = ev.get("principal_id") or ev.get("member_id")
            sid = ev.get("session_id") or ev.get("container_id")
            if not pid or not sid:
                excluded_reasons["missing_entity_or_container"] += 1
                continue
            pid_str = str(pid).strip()
            sid_str = str(sid).strip()
            if not pid_str or not sid_str:
                excluded_reasons["missing_entity_or_container"] += 1
                continue

            dt = ensure_utc(
                ev.get("parsed_dt")
                or ev.get("session_start")
                or ev.get("start_time")
                or ev.get("session_datetime")
                or ev.get("timestamp")
            )
            if dt is None:
                excluded_reasons["missing_or_invalid_timestamp"] += 1
                continue
            if cutoff is not None and dt >= cutoff:
                continue

            excl = ev.get("exclusion_reason") or is_pseudo_or_staff_member(
                name=ev.get("member_name") or ev.get("full_name"),
                email=ev.get("member_email") or ev.get("email"),
                mean_guest_spots=mean_guests.get(pid_str),
                excluded_domains=excluded_domains,
            )

            booked_dt = ensure_utc(ev.get("booked_at") or ev.get("booked_dt"))
            canc_dt = ensure_utc(ev.get("cancelled_at") or ev.get("cancelled_dt"))
            if booked_dt is not None:
                booking_dts.append(booked_dt)
            raw_status = ev.get("status") if ev.get("status") is not None else ev.get("booking_status")
            if raw_status is not None and str(raw_status).strip():
                statuses.add(str(raw_status).strip().lower())

            raw_att = ev.get("attended_flag") if ev.get("attended_flag") is not None else ev.get("attended")
            if isinstance(raw_att, str):
                att_bool: Optional[bool] = (
                    True
                    if raw_att.strip().lower() in {"true", "1", "yes"}
                    else (False if raw_att.strip().lower() in {"false", "0", "no"} else None)
                )
            else:
                att_bool = raw_att

            ev_class = classify_event_evidence(
                status=raw_status,
                attended_flag=att_bool,
                explicit_classification=ev.get("evidence_classification"),
                default_classification=default_evidence,
            )
            if ev_class == EvidenceClassification.VERIFIED_ATTENDED.value:
                has_verified_att = True

            inst_id = (
                ev.get("instructor_id")
                or ev.get("host_id")
                or ev.get("facilitator_id")
                or ev.get("teacher_id")
                or ev.get("staff_id")
            )
            if inst_id and str(inst_id).strip().upper() not in {"", "UNKNOWN", "NONE", "NULL"}:
                has_instructor = True
                inst_clean: Optional[str] = str(inst_id).strip()
            else:
                inst_clean = None

            raw_cap = ev.get("capacity_limit") if ev.get("capacity_limit") is not None else ev.get("capacity")
            cap_int: Optional[int] = None
            if raw_cap is not None and str(raw_cap).strip() != "":
                try:
                    cap_int = int(float(raw_cap))
                    if cap_int > 0:
                        has_capacity = True
                except (TypeError, ValueError):
                    cap_int = None

            raw_amt = ev.get("amount_paid") if ev.get("amount_paid") is not None else ev.get("revenue")
            amt_val: Optional[float] = None
            if raw_amt is not None and str(raw_amt).strip() != "":
                try:
                    amt_val = float(raw_amt)
                    has_amount = True
                except (TypeError, ValueError):
                    amt_val = None

            raw_dur = ev.get("duration_minutes") if ev.get("duration_minutes") is not None else ev.get("duration_min")
            dur_int: Optional[int] = None
            if raw_dur is not None and str(raw_dur).strip() != "":
                try:
                    dur_int = int(float(raw_dur))
                except (TypeError, ValueError):
                    dur_int = None

            st_l = str(raw_status).strip().lower() if raw_status is not None else ""
            if ev.get("event_kind"):
                derived_kind = str(ev["event_kind"])
            elif "cancel" in st_l or canc_dt is not None:
                derived_kind = EventKind.CANCELLATION.value
            elif att_bool is False or any(bad in st_l for bad in ("no_show", "noshow", "no-show", "absent")):
                derived_kind = EventKind.BOOKING.value
            else:
                derived_kind = EventKind.ATTENDANCE.value

            raw_pass = ev.get("pass_name") or ev.get("pass")
            pass_clean = str(raw_pass).strip() if raw_pass is not None and str(raw_pass).strip() else None
            raw_source = ev.get("booking_source") or ev.get("channel") or ev.get("source")
            source_clean = str(raw_source).strip() if raw_source is not None and str(raw_source).strip() else None
            if pass_clean or source_clean:
                has_provenance = True

            ce = CanonicalEvent(
                principal_id=pid_str,
                session_id=sid_str,
                parsed_dt=dt,
                venue_id=str(ev.get("venue_id") or ev.get("location_id") or "default_venue"),
                venue_type=str(ev.get("venue_type") or default_venue_type),
                discipline=str(ev.get("discipline") or ev.get("class_type") or ev.get("activity") or "default"),
                event_format=ev.get("event_format"),
                instructor_id=inst_clean,
                observed_group_size=int(ev["observed_group_size"]) if ev.get("observed_group_size") is not None else None,
                capacity_limit=cap_int,
                duration_minutes=dur_int,
                participant_role=str(ev.get("participant_role") or "participant"),
                participant_team=str(ev["participant_team"]) if ev.get("participant_team") is not None else None,
                event_kind=derived_kind,
                status=str(raw_status).strip() if raw_status is not None and str(raw_status).strip() else None,
                booked_dt=booked_dt,
                cancelled_dt=canc_dt,
                evidence_classification=ev_class,
                source_dataset=str(ev.get("source_dataset") or source_dataset),
                pass_id=str(ev["pass_id"]) if ev.get("pass_id") is not None else None,
                pass_name=pass_clean,
                booking_source=source_clean,
                amount_paid=amt_val,
                is_excluded=bool(excl),
                exclusion_reason=excl,
            )
            if excl:
                excluded_reasons[excl] += 1
                if filter_excluded:
                    continue
            prelim.append(ce)

        backfilled_booking = detect_backfilled_timestamps(booking_dts)
        collapsed_status = len(statuses) <= 1 and ("booked" in statuses or len(statuses) == 0)
        intent_reliable = (not backfilled_booking) and (len(booking_dts) > 0)

        intent_ev = (
            EvidenceClassification.VERIFIED_ATTENDED.value
            if (intent_reliable and has_verified_att)
            else (
                EvidenceClassification.RECORDED_BOOKING.value
                if intent_reliable
                else EvidenceClassification.INSUFFICIENT_EVIDENCE.value
            )
        )

        # Infer observed group size per canonical session from clean attendance rows
        sess_members: Dict[str, Set[str]] = defaultdict(set)
        for ce in prelim:
            if not ce.is_excluded and ce.event_kind == EventKind.ATTENDANCE.value:
                sess_members[ce.session_id].add(ce.principal_id)

        out_dicts: List[Dict[str, Any]] = []
        for ce in prelim:
            if ce.observed_group_size is None:
                ce.observed_group_size = max(1, len(sess_members[ce.session_id]))
            ce.intent_evidence_classification = intent_ev
            out_dicts.append(ce.to_event_dict())

        has_ledger = bool(financial_ledger_available) if financial_ledger_available is not None else has_amount
        dominant_co_ev = (
            EvidenceClassification.VERIFIED_ATTENDED.value
            if has_verified_att
            else (
                EvidenceClassification.RECORDED_BOOKING.value
                if "booked" in statuses
                else default_evidence
            )
        )
        notes: List[str] = []
        if backfilled_booking and len(booking_dts) > 0:
            notes.append("Booking timestamps appear backfilled/bulk-synced; booking-order features gated off.")
        if collapsed_status:
            notes.append("Statuses collapsed to booked/missing; cancellation and verified physical attendance claims are conservatively gated.")
        if not has_ledger:
            notes.append("No per-visit revenue column provided; commercial figures require operator baseline revenue input.")

        audit = DatasetEvidenceAudit(
            source_dataset=source_dataset,
            total_raw_rows=len(raw_list),
            retained_rows=len(out_dicts),
            excluded_rows=sum(excluded_reasons.values()),
            excluded_reasons=dict(excluded_reasons),
            coattendance_evidence=dominant_co_ev,
            intent_evidence=intent_ev,
            booking_timestamps_reliable=intent_reliable,
            cancellation_status_reliable=not collapsed_status,
            attendance_verified=has_verified_att,
            instructor_ids_available=has_instructor,
            capacity_available=has_capacity,
            financial_ledger_available=has_ledger,
            provenance_available=has_provenance,
            notes=notes,
        )
        return out_dicts, audit
