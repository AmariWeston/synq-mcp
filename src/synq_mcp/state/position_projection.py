"""
Layer 2: Case Study 004 Community Position Projection + Honesty Guards
======================================================================
A transparent, deterministic projection over Layer 1 (`OrthogonalMemberState`)
that partitions 100% of a venue's roster into:

  - The 6 Case Study 004 Community Positions:
      1. New entrant
      2. Socially isolated
      3. Emerging connections
      4. Socially embedded
      5. Attendance drift
      6. At-risk anchor  (true node-level hub centrality + drift / tie rupture)

  - Explicit SYNQ-ELIG-001 Honesty Guard States (never hidden or coerced):
      - No verified attendance
      - Dormant
      - Insufficient data

  - Secondary Operational Flags (orthogonal signals preserved without loss):
      - unanchored_regular_priority
      - dyad_tie_rupture
      - instructor_dependent
      - benign_expansion_suppressed
      - holiday_future_booking_protected
      - third_party_aggregator_only
      - direct_outreach_blocked
      - converted_from_third_party
      - channel_disruption_suppressed

Hard Prohibition Preserved:
  `may_claim_relationship_loss` is strictly False unless verified attendance
  meets >=6 visits, >=3 active weeks, and >=2 established recurring ties.
"""

from __future__ import annotations

from collections import Counter
from dataclasses import asdict, dataclass, field
from enum import Enum
from typing import Any, Dict, List, Optional

from synq_mcp.core.event_graph import EvidenceClassification
from .member_state import OrthogonalMemberState


class CommunityPosition(str, Enum):
    # Case Study 004 6 Community Positions
    NEW_ENTRANT = "New entrant"
    SOCIALLY_ISOLATED = "Socially isolated"
    EMERGING_CONNECTIONS = "Emerging connections"
    SOCIALLY_EMBEDDED = "Socially embedded"
    ATTENDANCE_DRIFT = "Attendance drift"
    AT_RISK_ANCHOR = "At-risk anchor"
    # SYNQ-ELIG-001 Honesty Guard States
    DORMANT = "Dormant"
    NO_VERIFIED_ATTENDANCE = "No verified attendance"
    INSUFFICIENT_DATA = "Insufficient data"


RECOMMENDED_STANCE: Dict[CommunityPosition, str] = {
    CommunityPosition.NEW_ENTRANT: "Room gravity: guide toward suitable established recurring sessions or groups.",
    CommunityPosition.SOCIALLY_ISOLATED: "Familiarity routing: create recurring peer encounter opportunities.",
    CommunityPosition.EMERGING_CONNECTIONS: "Consolidate familiar-peer exposure into durable recurring ties.",
    CommunityPosition.SOCIALLY_EMBEDDED: "Preserve established routines; suppress unnecessary intervention.",
    CommunityPosition.ATTENDANCE_DRIFT: "Re-embedding: reconnect with familiar people, slots, and routines.",
    CommunityPosition.AT_RISK_ANCHOR: "Targeted host/staff-led retention outreach to protect central community hub.",
    CommunityPosition.DORMANT: "Dormant historical member; reactivation only (do not claim active tie loss).",
    CommunityPosition.NO_VERIFIED_ATTENDANCE: "No verified physical attendance; behavioural claims suppressed.",
    CommunityPosition.INSUFFICIENT_DATA: "Insufficient, unverified, or channel-disrupted source data; automated claims suppressed.",
}


@dataclass(frozen=True)
class PositionProjectionConfig:
    active_recency_days: float = 45.0
    dormant_recency_days: float = 90.0
    new_entrant_max_visits: int = 2
    min_established_visits: int = 3
    min_established_active_weeks: int = 2
    min_isolated_peer_opps: int = 3
    min_embedded_visits: int = 6
    min_embedded_active_weeks: int = 3
    min_embedded_active_ties: int = 2
    # High-cadence unanchored regular priority sub-flag
    unanchored_priority_min_60d_visits: int = 8
    unanchored_priority_max_cv: float = 0.45
    unanchored_priority_min_peer_opps: int = 5


@dataclass
class PositionAssessment:
    member_id: str
    position: CommunityPosition
    recommended_stance: str
    may_claim_relationship_loss: bool
    direct_outreach_blocked: bool = False
    secondary_flags: List[str] = field(default_factory=list)
    reason: str = ""
    orthogonal_state: Optional[OrthogonalMemberState] = None

    def to_dict(self, *, include_orthogonal: bool = True) -> Dict[str, Any]:
        out: Dict[str, Any] = {
            "member_id": self.member_id,
            "position": self.position.value,
            "recommended_stance": self.recommended_stance,
            "may_claim_relationship_loss": self.may_claim_relationship_loss,
            "direct_outreach_blocked": self.direct_outreach_blocked,
            "secondary_flags": list(self.secondary_flags),
            "reason": self.reason,
        }
        if include_orthogonal and self.orthogonal_state is not None:
            out["orthogonal_state"] = self.orthogonal_state.to_dict()
        return out


@dataclass
class RosterPositionSummary:
    as_of: str
    total_members: int
    position_counts: Dict[str, int]
    position_shares_pct: Dict[str, float]
    secondary_flag_counts: Dict[str, int]
    assessments: List[PositionAssessment]

    def to_dict(self, *, include_members: bool = True, max_members: int = 200) -> Dict[str, Any]:
        out: Dict[str, Any] = {
            "as_of": self.as_of,
            "total_members": self.total_members,
            "position_counts": self.position_counts,
            "position_shares_pct": self.position_shares_pct,
            "secondary_flag_counts": self.secondary_flag_counts,
            "conceptual_guard": (
                "Positions represent observable co-attendance and cadence patterns, "
                "not proof of friendship or guaranteed causation."
            ),
        }
        if include_members:
            out["members"] = [a.to_dict(include_orthogonal=True) for a in self.assessments[:max_members]]
            out["members_truncated"] = len(self.assessments) > max_members
        return out


def project_member_position(
    state: OrthogonalMemberState,
    *,
    config: Optional[PositionProjectionConfig] = None,
) -> PositionAssessment:
    """Deterministically project a Layer-1 OrthogonalMemberState into a Case Study 004 Position."""
    cfg = config or PositionProjectionConfig()
    m = state.maturity
    s = state.social
    t = state.trajectory
    st = state.staff
    p = state.provenance

    # Secondary flags preserved orthogonally regardless of primary bucket
    flags: List[str] = []
    if st.available and st.is_instructor_dependent:
        flags.append("instructor_dependent")
    if s.has_dyad_tie_rupture:
        flags.append("dyad_tie_rupture")
    if t.benign_expansion_suppressed:
        flags.append("benign_expansion_suppressed")
    if t.has_future_booking:
        flags.append("holiday_future_booking_protected")
    if p.available:
        if p.source_classification == "Third-party":
            flags.append("third_party_aggregator_only")
        if p.direct_outreach_blocked:
            flags.append("direct_outreach_blocked")
        if p.converted_from_third_party:
            flags.append("converted_from_third_party")
        if p.channel_disruption_exposed:
            flags.append("channel_disruption_suppressed")
    if (
        m.recent_60d_visits >= cfg.unanchored_priority_min_60d_visits
        and (t.interval_cv is not None and t.interval_cv <= cfg.unanchored_priority_max_cv)
        and s.active_ties == 0
        and s.peer_opportunity_sessions >= cfg.unanchored_priority_min_peer_opps
    ):
        flags.append("unanchored_regular_priority")

    # Hard SYNQ-ELIG-001 relationship-loss prohibition
    may_claim_rel_loss = bool(
        m.evidence_tier == EvidenceClassification.VERIFIED_ATTENDED.value
        and m.verified_attended_visits >= cfg.min_embedded_visits
        and m.distinct_active_weeks >= cfg.min_embedded_active_weeks
        and s.established_ties >= cfg.min_embedded_active_ties
        and not (p.available and p.channel_disruption_exposed)
    )
    outreach_blocked = bool(p.available and p.direct_outreach_blocked)

    def _make(pos: CommunityPosition, reason: str) -> PositionAssessment:
        stance = RECOMMENDED_STANCE[pos]
        if outreach_blocked and pos not in {
            CommunityPosition.INSUFFICIENT_DATA,
            CommunityPosition.NO_VERIFIED_ATTENDANCE,
            CommunityPosition.DORMANT,
        }:
            stance = (
                f"{stance} [Direct outreach blocked: {p.outreach_block_reason or 'third-party/non-direct provenance'}; "
                f"in-person welcome or compliant on-site direct offer only.]"
            )
        return PositionAssessment(
            member_id=state.member_id,
            position=pos,
            recommended_stance=stance,
            may_claim_relationship_loss=may_claim_rel_loss,
            direct_outreach_blocked=outreach_blocked,
            secondary_flags=flags,
            reason=reason,
            orthogonal_state=state,
        )

    # 1. Honesty Guards first
    if not m.data_reliable:
        return _make(
            CommunityPosition.INSUFFICIENT_DATA,
            f"Source evidence tier is '{m.evidence_tier}'; behavioural positioning suppressed.",
        )
    if m.effective_visits <= 0 or m.days_since_last_visit is None:
        return _make(
            CommunityPosition.NO_VERIFIED_ATTENDANCE,
            "Zero attended sessions observed in window.",
        )

    days_away = m.days_since_last_visit
    if days_away > cfg.dormant_recency_days and not t.has_future_booking:
        return _make(
            CommunityPosition.DORMANT,
            f"Inactive for {days_away:.0f} days (>{cfg.dormant_recency_days:.0f}d dormancy cutoff); reactivation only.",
        )

    # 2. New entrant (visits 1-2, active or future-booked)
    if m.effective_visits <= cfg.new_entrant_max_visits:
        if days_away > cfg.active_recency_days and not t.has_future_booking:
            return _make(
                CommunityPosition.DORMANT,
                f"Early trialist ({m.effective_visits} visit(s)) inactive for {days_away:.0f} days.",
            )
        return _make(
            CommunityPosition.NEW_ENTRANT,
            f"Early-stage entrant ({m.effective_visits} visit(s), {days_away:.0f}d since last visit).",
        )

    # 3. At-risk anchor (central hub whose OWN attendance is drifting/absent,
    #    or whose active network has collapsed via multi-dyad rupture)
    #    Note: a healthy embedded peer who still has active ties after 1 friend leaves
    #    stays Socially embedded with secondary flag `dyad_tie_rupture` instead of false-alarming the whole cluster.
    is_extended_absence = days_away > cfg.active_recency_days and not t.has_future_booking
    hub_network_collapsed = s.has_dyad_tie_rupture and s.active_ties <= 1 and s.ruptured_dyad_count >= 2
    would_flag_drift_or_anchor = bool(
        (s.is_hub and (t.is_cadence_drifting or is_extended_absence or hub_network_collapsed))
        or (
            m.effective_visits >= cfg.min_established_visits
            and m.distinct_active_weeks >= cfg.min_established_active_weeks
            and (t.is_cadence_drifting or is_extended_absence)
        )
    )
    if p.available and p.channel_disruption_exposed and would_flag_drift_or_anchor:
        return _make(
            CommunityPosition.INSUFFICIENT_DATA,
            (
                f"Third-party aggregator attendance pause ({days_away:.0f}d) coincides with a verified "
                f"aggregator channel disruption; individual drift/churn claim suppressed under channel-health guard."
            ),
        )

    if s.is_hub and (t.is_cadence_drifting or is_extended_absence or hub_network_collapsed):
        triggers = []
        if t.is_cadence_drifting:
            triggers.append("cadence drift")
        if is_extended_absence:
            triggers.append(f"{days_away:.0f}d absence")
        if hub_network_collapsed:
            triggers.append(f"network collapse ({s.ruptured_dyad_count} ruptured dyads)")
        return _make(
            CommunityPosition.AT_RISK_ANCHOR,
            f"Central hub ({s.established_ties} established ties, Burt C={s.burt_constraint:.2f}) showing {', '.join(triggers)}.",
        )

    # 4. Attendance drift (established member with cadence rupture / velocity collapse / >45d away)
    if (
        m.effective_visits >= cfg.min_established_visits
        and m.distinct_active_weeks >= cfg.min_established_active_weeks
        and (t.is_cadence_drifting or is_extended_absence)
    ):
        detail = ", ".join(t.drift_reasons) if t.drift_reasons else f"{days_away:.0f}d since last visit"
        return _make(
            CommunityPosition.ATTENDANCE_DRIFT,
            f"Established member ({m.effective_visits} visits / {m.distinct_active_weeks}w) drifting ({detail}).",
        )

    # 5. Socially embedded (active, mature, >=2 active recurring ties)
    if (
        m.effective_visits >= cfg.min_embedded_visits
        and m.distinct_active_weeks >= cfg.min_embedded_active_weeks
        and s.active_ties >= cfg.min_embedded_active_ties
    ):
        return _make(
            CommunityPosition.SOCIALLY_EMBEDDED,
            f"Active embedded regular ({m.effective_visits} visits, {s.active_ties} active ties); avoid unnecessary outreach.",
        )

    # 6. Emerging connections (active member with 1 active tie or >=1 proto-dyad)
    if s.active_ties >= 1 or s.proto_dyads >= 1:
        return _make(
            CommunityPosition.EMERGING_CONNECTIONS,
            f"Active member building ties ({s.active_ties} active tie(s), {s.proto_dyads} proto-dyad(s)).",
        )

    # 7. Socially isolated (active established member with 0 active/proto ties)
    if (
        m.effective_visits >= cfg.min_established_visits
        and m.distinct_active_weeks >= cfg.min_established_active_weeks
    ):
        if s.peer_opportunity_sessions < cfg.min_isolated_peer_opps:
            flags.append("low_peer_opportunity_evidence")
        return _make(
            CommunityPosition.SOCIALLY_ISOLATED,
            f"Active member ({m.effective_visits} visits / {m.distinct_active_weeks}w, {s.peer_opportunity_sessions} group sessions) with 0 recurring ties.",
        )

    # Edge fallback: 3+ visits compressed into 1 single week -> still New entrant (developing)
    return _make(
        CommunityPosition.NEW_ENTRANT,
        f"Early high-frequency entrant ({m.effective_visits} visits in {m.distinct_active_weeks} week); insufficient multi-week tenure for isolation classification.",
    )


def project_roster_positions(
    states: Dict[str, OrthogonalMemberState],
    *,
    config: Optional[PositionProjectionConfig] = None,
) -> RosterPositionSummary:
    """Project all Layer-1 member states into a full Case Study 004 roster summary."""
    assessments = [project_member_position(st, config=config) for _, st in sorted(states.items())]
    total = len(assessments)
    counts: Dict[str, int] = {pos.value: 0 for pos in CommunityPosition}
    flag_counts: Counter = Counter()
    as_of = ""

    for a in assessments:
        counts[a.position.value] += 1
        for fl in a.secondary_flags:
            flag_counts[fl] += 1
        if not as_of and a.orthogonal_state is not None:
            as_of = a.orthogonal_state.as_of

    shares = {
        k: round((100.0 * v / total), 1) if total > 0 else 0.0
        for k, v in counts.items()
    }

    # Sort members by operational priority (At-risk anchor -> Attendance drift -> Socially isolated -> Emerging -> New -> Embedded -> Guards)
    priority_order = {
        CommunityPosition.AT_RISK_ANCHOR: 0,
        CommunityPosition.ATTENDANCE_DRIFT: 1,
        CommunityPosition.SOCIALLY_ISOLATED: 2,
        CommunityPosition.EMERGING_CONNECTIONS: 3,
        CommunityPosition.NEW_ENTRANT: 4,
        CommunityPosition.SOCIALLY_EMBEDDED: 5,
        CommunityPosition.DORMANT: 6,
        CommunityPosition.NO_VERIFIED_ATTENDANCE: 7,
        CommunityPosition.INSUFFICIENT_DATA: 8,
    }
    assessments.sort(key=lambda a: (priority_order[a.position], a.member_id))

    return RosterPositionSummary(
        as_of=as_of,
        total_members=total,
        position_counts=counts,
        position_shares_pct=shares,
        secondary_flag_counts=dict(sorted(flag_counts.items())),
        assessments=assessments,
    )
