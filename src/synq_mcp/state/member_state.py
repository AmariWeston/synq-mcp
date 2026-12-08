"""
Layer 1: Canonical Orthogonal Member State Engine
=================================================
Computes one single, auditable orthogonal state vector per member from a
`BookingDataset` + `UniversalGraphEngine`, eliminating conflicting per-agent
definitions of "persistent tie", "isolated", and "cadence drift":

  1. MaturityState       — verified visits, active weeks, tenure, recency, evidence tier
  2. SocialState         — UGE active/proto/latent ties, peer opportunities, Burt constraint, hub status
  3. TrajectoryState     — true median interval, sample CV, gap ratio, velocity delta, holiday immunity
  4. StaffAttachmentState — primary instructor/host & raw exclusivity ratio (optional)
  5. ProvenanceState     — direct vs third-party aggregator channel, outreach rights, disruption exposure
"""

from __future__ import annotations

import math
from collections import Counter, defaultdict
from dataclasses import asdict, dataclass, field
from datetime import datetime, timedelta
from typing import Any, Dict, List, Optional, Set, Tuple

from synq_mcp.core.event_graph import EventKind, EvidenceClassification, ensure_utc
from synq_mcp.core.graph_engine import (
    DEFAULT_GRAPH_PARAMS,
    EdgeLifecycleState,
    LifecycleReason,
    UniversalGraphEngine,
    _fast_mean_std,
    _fast_median,
)
from synq_mcp.core.loyalty import DEFAULT_EXCLUSIVE_THRESHOLD, DEFAULT_MIN_VISITS_FLOOR, exclusivity_ratio, is_exclusive_loyalist
from synq_mcp.core.provenance import analyze_dataset_provenance
from synq_mcp.core.structural_network import compute_structural_network_intelligence
from synq_mcp.data.dataset import BookingDataset


@dataclass(frozen=True)
class MemberStateConfig:
    """Configurable, auditable thresholds for Layer-1 orthogonal state computation."""
    # Graph parameters (passed straight to UniversalGraphEngine)
    min_co_occurrences: int = DEFAULT_GRAPH_PARAMS["min_co_occurrences"]
    half_life_days: float = DEFAULT_GRAPH_PARAMS["half_life_days"]
    active_tie_min_strength: float = DEFAULT_GRAPH_PARAMS["active_tie_min_strength"]
    active_tie_window_days: float = DEFAULT_GRAPH_PARAMS["active_tie_window_days"]
    active_tie_max_cadence_multiplier: float = DEFAULT_GRAPH_PARAMS["active_tie_max_cadence_multiplier"]
    # Cadence drift thresholds
    min_drift_visits: int = 4
    min_drift_gap_days: float = 21.0
    drift_gap_multiplier: float = 2.5
    drift_velocity_drop_threshold: float = -0.35
    drift_velocity_min_gap_days: float = 14.0
    benign_expansion_velocity_threshold: float = 0.25
    # Hub / Anchor centrality thresholds
    hub_min_established_ties: int = 3
    hub_bridge_min_ties: int = 2
    hub_bridge_max_burt_constraint: float = 0.65
    hub_bridge_min_effective_size: float = 2.0
    # Dyad tie rupture threshold (edge-level)
    dyad_rupture_max_median_interval_days: float = 14.0
    dyad_rupture_max_individual_absence_days: float = 30.0
    # Instructor dependency thresholds
    exclusive_threshold: float = DEFAULT_EXCLUSIVE_THRESHOLD
    min_visits_floor: int = DEFAULT_MIN_VISITS_FLOOR


@dataclass
class MaturityState:
    verified_attended_visits: int
    recorded_booking_visits: int
    effective_visits: int
    distinct_active_weeks: int
    observed_tenure_days: int
    days_since_last_visit: Optional[float]
    recent_60d_visits: int
    evidence_tier: str
    data_reliable: bool

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


@dataclass
class SocialState:
    active_ties: int
    proto_dyads: int
    latent_ties: int
    established_ties: int  # active_ties + latent_ties (preserves hub memory during drift)
    contact_peers: int
    peer_opportunity_sessions: int
    burt_constraint: float
    effective_size: float
    communities_spanned: int
    is_hub: bool
    has_dyad_tie_rupture: bool
    ruptured_dyad_count: int

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


@dataclass
class TrajectoryState:
    median_interval_days: Optional[float]
    interval_cv: Optional[float]
    gap_ratio: Optional[float]
    velocity_delta: Optional[float]
    active_time_bands: int
    has_future_booking: bool
    is_cadence_drifting: bool
    benign_expansion_suppressed: bool
    drift_reasons: List[str] = field(default_factory=list)

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


@dataclass
class StaffAttachmentState:
    available: bool
    primary_instructor: Optional[str] = None
    primary_instructor_visits: int = 0
    exclusivity_ratio: float = 0.0
    is_instructor_dependent: bool = False

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


@dataclass
class ProvenanceState:
    available: bool = False
    source_classification: str = "Unknown"  # Direct | Third-party | Mixed | Complimentary | Unknown
    latest_origin: str = "UNKNOWN"
    dominant_origin: str = "UNKNOWN"
    direct_visits: int = 0
    third_party_visits: int = 0
    converted_from_third_party: bool = False
    direct_outreach_blocked: bool = False
    outreach_block_reason: Optional[str] = None
    channel_disruption_exposed: bool = False

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


@dataclass
class OrthogonalMemberState:
    """Single canonical Layer-1 state record per pseudonymised member token."""
    member_id: str
    as_of: str
    maturity: MaturityState
    social: SocialState
    trajectory: TrajectoryState
    staff: StaffAttachmentState
    provenance: ProvenanceState = field(default_factory=ProvenanceState)

    def to_dict(self) -> Dict[str, Any]:
        return {
            "member_id": self.member_id,
            "as_of": self.as_of,
            "maturity": self.maturity.to_dict(),
            "social": self.social.to_dict(),
            "trajectory": self.trajectory.to_dict(),
            "staff": self.staff.to_dict(),
            "provenance": self.provenance.to_dict(),
        }


def _time_band(dt: datetime) -> str:
    day_group = "wknd" if dt.weekday() >= 5 else "wkdy"
    hour = dt.hour
    if hour < 9:
        slot = "early"
    elif hour < 12:
        slot = "morning"
    elif hour < 17:
        slot = "midday"
    else:
        slot = "evening"
    return f"{day_group}_{slot}"


class MemberStateEngine:
    """Builds canonical Layer-1 OrthogonalMemberState records + graph summary."""

    @staticmethod
    def compute(
        dataset: BookingDataset,
        *,
        config: Optional[MemberStateConfig] = None,
        context_policy: Optional[Any] = None,
    ) -> Tuple[Dict[str, OrthogonalMemberState], Dict[str, Any]]:
        cfg = config or MemberStateConfig()
        as_of = dataset.as_of

        # 1. Build co-attendance graph once (single source of truth for all tie counts)
        graph = UniversalGraphEngine.build_co_occurrence_graph(
            dataset.events,
            min_co_occurrences=cfg.min_co_occurrences,
            half_life_days=cfg.half_life_days,
            active_tie_min_strength=cfg.active_tie_min_strength,
            active_tie_window_days=cfg.active_tie_window_days,
            active_tie_max_cadence_multiplier=cfg.active_tie_max_cadence_multiplier,
            enforce_cadence_rupture=True,
            as_of=None,  # BookingDataset already separated future bookings > as_of
            include_all_lifecycle_edges=True,
            compute_structural_metrics=True,
            context_policy=context_policy,
        )

        # 1b. Compute universal booking-source provenance & channel-disruption health
        prov_map, channel_health = analyze_dataset_provenance(dataset.events, as_of=as_of)
        graph["channel_health"] = channel_health.to_dict()

        # Also build established-ties adjacency (active + latent) so hub centrality
        # doesn't vanish the moment a central member starts drifting away!
        established_adj: Dict[str, Dict[str, float]] = defaultdict(dict)
        established_edges = list(graph["active_ties"]) + list(graph["latent_ties"])
        for ed in established_edges:
            u, v = ed["source"], ed["target"]
            w = float(ed.get("historical_peak_strength") or ed.get("strength") or 0.25)
            established_adj[u][v] = w
            established_adj[v][u] = w
        established_struct = compute_structural_network_intelligence(
            established_adj,
            graph["population_nodes"],
            edges=established_edges,
            session_rosters=graph["session_rosters"],
            projection_name="established_active_plus_latent",
        )

        # 2. Index edge counts and dyad ruptures per member
        active_deg: Counter = Counter()
        proto_deg: Counter = Counter()
        latent_deg: Counter = Counter()
        contact_deg: Counter = Counter()
        ruptured_dyads: Counter = Counter()

        for ed in graph["active_ties"]:
            active_deg[ed["source"]] += 1
            active_deg[ed["target"]] += 1
        for ed in graph["proto_dyads"]:
            proto_deg[ed["source"]] += 1
            proto_deg[ed["target"]] += 1
        for ed in graph["latent_ties"]:
            latent_deg[ed["source"]] += 1
            latent_deg[ed["target"]] += 1
            if (
                ed.get("lifecycle_reason") == LifecycleReason.MISSED_EXPECTED_RECURRENCE.value
                and ed.get("median_pair_interval_days") is not None
                and float(ed["median_pair_interval_days"]) <= cfg.dyad_rupture_max_median_interval_days
            ):
                ruptured_dyads[ed["source"]] += 1
                ruptured_dyads[ed["target"]] += 1
        for ed in graph["contacts"]:
            contact_deg[ed["source"]] += 1
            contact_deg[ed["target"]] += 1

        # 3. Group non-cancelled attendance events per member
        member_events: Dict[str, List[Dict[str, Any]]] = defaultdict(list)
        all_members: Set[str] = set(graph["population_nodes"])
        for ev in dataset.events:
            pid = ev["principal_id"]
            all_members.add(pid)
            ek = str(ev.get("event_kind") or "attendance").lower()
            st = str(ev.get("status") or "").lower()
            if ek == EventKind.CANCELLATION.value or any(
                bad in st for bad in ("cancel", "no_show", "noshow", "no-show", "absent")
            ):
                continue
            member_events[pid].append(ev)

        session_rosters = graph["session_rosters"]
        struct_active_map = (graph.get("structural_network") or {}).get("per_member", {})
        struct_est_map = established_struct.get("per_member", {})

        # Compute top-decile established-tie threshold for hub qualification (when population >= 10)
        est_counts = sorted(
            [active_deg[m] + latent_deg[m] for m in all_members if (active_deg[m] + latent_deg[m]) > 0]
        )
        top_decile_cutoff = (
            est_counts[int(0.9 * (len(est_counts) - 1))] if len(est_counts) >= 10 else cfg.hub_min_established_ties
        )
        effective_hub_tie_cutoff = max(cfg.hub_min_established_ties, top_decile_cutoff)

        cutoff_30d = as_of - timedelta(days=30)
        cutoff_60d = as_of - timedelta(days=60)
        cutoff_90d = as_of - timedelta(days=90)

        states: Dict[str, OrthogonalMemberState] = {}

        for mid in sorted(all_members):
            evs = member_events.get(mid, [])
            # Deduplicate by session_id keeping earliest timestamp
            by_sess: Dict[str, Dict[str, Any]] = {}
            for ev in evs:
                sid = ev["session_id"]
                dt = ensure_utc(ev.get("parsed_dt"))
                if dt is None:
                    continue
                if sid not in by_sess or dt < ensure_utc(by_sess[sid]["parsed_dt"]):
                    by_sess[sid] = ev

            ordered_evs = sorted(by_sess.values(), key=lambda e: ensure_utc(e["parsed_dt"]))
            dts = [ensure_utc(e["parsed_dt"]) for e in ordered_evs]
            dts = [d for d in dts if d is not None]

            verified_count = sum(
                1 for e in ordered_evs if e.get("evidence_classification") == EvidenceClassification.VERIFIED_ATTENDED.value
            )
            recorded_count = sum(
                1 for e in ordered_evs if e.get("evidence_classification") == EvidenceClassification.RECORDED_BOOKING.value
            )

            if dataset.audit.attendance_verified:
                effective_evs = [
                    e for e in ordered_evs
                    if e.get("evidence_classification") == EvidenceClassification.VERIFIED_ATTENDED.value
                ]
                ev_tier = EvidenceClassification.VERIFIED_ATTENDED.value
            elif recorded_count > 0:
                effective_evs = [
                    e for e in ordered_evs
                    if e.get("evidence_classification") == EvidenceClassification.RECORDED_BOOKING.value
                ]
                ev_tier = EvidenceClassification.RECORDED_BOOKING.value
            else:
                effective_evs = []
                ev_tier = EvidenceClassification.INSUFFICIENT_EVIDENCE.value

            eff_dts = [ensure_utc(e["parsed_dt"]) for e in effective_evs]
            eff_dts = [d for d in eff_dts if d is not None]
            effective_visits = len(eff_dts)
            distinct_weeks = len({(d.isocalendar()[0], d.isocalendar()[1]) for d in eff_dts})
            tenure_days = max(0, (as_of - eff_dts[0]).days) if eff_dts else 0
            days_since_last = (
                round(max(0.0, (as_of - eff_dts[-1]).total_seconds() / 86400.0), 1) if eff_dts else None
            )
            recent_60d = sum(1 for d in eff_dts if d >= cutoff_60d)

            maturity = MaturityState(
                verified_attended_visits=verified_count,
                recorded_booking_visits=recorded_count,
                effective_visits=effective_visits,
                distinct_active_weeks=distinct_weeks,
                observed_tenure_days=tenure_days,
                days_since_last_visit=days_since_last,
                recent_60d_visits=recent_60d,
                evidence_tier=ev_tier,
                data_reliable=(ev_tier != EvidenceClassification.INSUFFICIENT_EVIDENCE.value),
            )

            # Peer opportunity sessions: room had at least 2 other members (roster size >= 3)
            peer_opps = sum(
                1 for e in effective_evs if len(session_rosters.get(e["session_id"], ())) >= 3
            )
            a_ties = int(active_deg[mid])
            p_dyads = int(proto_deg[mid])
            l_ties = int(latent_deg[mid])
            est_ties = a_ties + l_ties
            c_peers = int(contact_deg[mid])

            # Prefer active structural metrics when active_ties > 0, else established (active+latent)
            sm = struct_active_map.get(mid, {}) if a_ties > 0 else struct_est_map.get(mid, {})
            sm_est = struct_est_map.get(mid, {})
            burt_c = float(sm.get("burt_constraint", 1.0))
            eff_sz = float(sm.get("effective_size", 0.0))
            comm_span = int(sm.get("communities_spanned", 0))
            est_burt_c = float(sm_est.get("burt_constraint", 1.0))
            est_eff_sz = float(sm_est.get("effective_size", 0.0))

            is_hub = bool(
                est_ties >= effective_hub_tie_cutoff
                or (
                    est_ties >= cfg.hub_bridge_min_ties
                    and est_burt_c <= cfg.hub_bridge_max_burt_constraint
                    and est_eff_sz >= cfg.hub_bridge_min_effective_size
                )
            )
            r_dyads = int(ruptured_dyads[mid])
            has_dyad_rupture = bool(
                r_dyads > 0
                and days_since_last is not None
                and days_since_last <= cfg.dyad_rupture_max_individual_absence_days
            )

            social = SocialState(
                active_ties=a_ties,
                proto_dyads=p_dyads,
                latent_ties=l_ties,
                established_ties=est_ties,
                contact_peers=c_peers,
                peer_opportunity_sessions=peer_opps,
                burt_constraint=round(burt_c, 4),
                effective_size=round(eff_sz, 4),
                communities_spanned=comm_span,
                is_hub=is_hub,
                has_dyad_tie_rupture=has_dyad_rupture,
                ruptured_dyad_count=r_dyads,
            )

            # Trajectory & Cadence Math (true median + sample std)
            intervals = [
                max(0.0, (eff_dts[k + 1] - eff_dts[k]).total_seconds() / 86400.0)
                for k in range(len(eff_dts) - 1)
            ]
            median_iv = _fast_median(intervals) if intervals else None
            interval_cv: Optional[float] = None
            if len(intervals) >= 3:
                mean_iv, std_iv = _fast_mean_std(intervals)
                if mean_iv > 0:
                    interval_cv = round(std_iv / mean_iv, 4)

            gap_ratio: Optional[float] = None
            if days_since_last is not None and median_iv is not None and median_iv >= 1.0:
                gap_ratio = round(days_since_last / median_iv, 2)

            recent_30 = sum(1 for d in eff_dts if d >= cutoff_30d)
            prior_60 = sum(1 for d in eff_dts if cutoff_90d <= d < cutoff_30d)
            rate_recent = recent_30 / 30.0
            rate_prior = prior_60 / 60.0
            velocity_delta: Optional[float] = None
            if prior_60 > 0:
                velocity_delta = round((rate_recent - rate_prior) / rate_prior, 3)

            band_counts = Counter(_time_band(d) for d in eff_dts)
            active_bands = sum(1 for c in band_counts.values() if c >= 2)
            has_future = mid in dataset.future_booked_members

            drift_reasons: List[str] = []
            benign_suppressed = False
            is_drifting = False
            if effective_visits >= cfg.min_drift_visits and days_since_last is not None:
                if has_future:
                    drift_reasons.append("suppressed_future_booking_holiday_immunity")
                elif (
                    velocity_delta is not None
                    and velocity_delta >= cfg.benign_expansion_velocity_threshold
                    and active_bands >= 2
                ):
                    benign_suppressed = True
                    drift_reasons.append("suppressed_benign_schedule_expansion")
                else:
                    cadence_floor = max(
                        cfg.min_drift_gap_days,
                        (cfg.drift_gap_multiplier * median_iv) if median_iv is not None else cfg.min_drift_gap_days,
                    )
                    if days_since_last >= cadence_floor:
                        is_drifting = True
                        drift_reasons.append(
                            f"cadence_gap_stretch:{days_since_last:.1f}d_vs_{cadence_floor:.1f}d_threshold"
                        )
                    if (
                        velocity_delta is not None
                        and velocity_delta <= cfg.drift_velocity_drop_threshold
                        and days_since_last >= max(cfg.drift_velocity_min_gap_days, 1.8 * (median_iv or 7.0))
                    ):
                        is_drifting = True
                        drift_reasons.append(f"velocity_drop:{velocity_delta:.0%}")

            trajectory = TrajectoryState(
                median_interval_days=round(median_iv, 2) if median_iv is not None else None,
                interval_cv=interval_cv,
                gap_ratio=gap_ratio,
                velocity_delta=velocity_delta,
                active_time_bands=active_bands,
                has_future_booking=has_future,
                is_cadence_drifting=is_drifting,
                benign_expansion_suppressed=benign_suppressed,
                drift_reasons=drift_reasons,
            )

            # Staff attachment (only when instructor IDs exist in dataset)
            inst_list = [str(e["instructor_id"]) for e in effective_evs if e.get("instructor_id")]
            if dataset.audit.instructor_ids_available and inst_list:
                inst_counts = Counter(inst_list)
                prim_inst, prim_cnt = max(inst_counts.items(), key=lambda kv: (kv[1], kv[0]))
                ex_ratio = round(exclusivity_ratio(prim_cnt, len(inst_list)), 4)
                dep = is_exclusive_loyalist(
                    prim_cnt,
                    len(inst_list),
                    min_visits=cfg.min_visits_floor,
                    threshold=cfg.exclusive_threshold,
                )
                staff_state = StaffAttachmentState(
                    available=True,
                    primary_instructor=prim_inst,
                    primary_instructor_visits=prim_cnt,
                    exclusivity_ratio=ex_ratio,
                    is_instructor_dependent=dep,
                )
            else:
                staff_state = StaffAttachmentState(available=False)

            mp = prov_map.get(mid)
            if channel_health.provenance_available and mp is not None:
                prov_state = ProvenanceState(
                    available=True,
                    source_classification=mp.source_classification,
                    latest_origin=mp.latest_origin,
                    dominant_origin=mp.dominant_origin,
                    direct_visits=mp.direct_visits,
                    third_party_visits=mp.third_party_visits,
                    converted_from_third_party=mp.converted_from_third_party,
                    direct_outreach_blocked=mp.direct_outreach_blocked,
                    outreach_block_reason=mp.outreach_block_reason,
                    channel_disruption_exposed=mp.channel_disruption_exposed,
                )
            else:
                prov_state = ProvenanceState(available=False)

            states[mid] = OrthogonalMemberState(
                member_id=mid,
                as_of=as_of.isoformat(),
                maturity=maturity,
                social=social,
                trajectory=trajectory,
                staff=staff_state,
                provenance=prov_state,
            )

        return states, graph
