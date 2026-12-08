"""
Case Study 004 Diagnostic & Actionable Solution Layer
=====================================================
Pure-Python read-only analytics & weekly floor execution tools sitting cleanly
on top of `BookingDataset` and Layer-1/Layer-2 member states for all membership
and community-based businesses:
  1. Capacity utilisation, container health & onboarding progression (visits 1-2 / 3-9 / 10+)
  2. Host / instructor dependency ('Artist vs Brand')
  3. Percentage-based 'Growth without expansion' financial sensitivity model
  4. Controlled causal pilot sizing (power / MDE) on actual eligible cohorts
  5. Room Gravity landing-pad & schedule fix detection (Visit-1 leakage + dead capacity + aggregator mix)
  6. Capped weekly operator floor brief (with hard embedded/holiday/aggregator suppression)
  7. Period-over-period snapshot comparison (before vs after progress tracking)
"""

from __future__ import annotations

from collections import Counter, defaultdict
from datetime import datetime, timedelta
from typing import Any, Dict, List, Optional, Set, Tuple

from synq_mcp.core.event_graph import DatasetEvidenceAudit, EventKind, UniversalEventGraph, ensure_utc
from synq_mcp.core.loyalty import (
    DEFAULT_DEPENDENCY_THRESHOLD,
    DEFAULT_EXCLUSIVE_THRESHOLD,
    DEFAULT_MIN_CLIENTS_FOR_STAFF_ANALYSIS,
    DEFAULT_MIN_VISITS_FLOOR,
    StaffImpactAnalyzer,
)
from synq_mcp.core.provenance import (
    AGGREGATOR_ORIGINS,
    DIRECT_ORIGINS,
    classify_booking_origin,
)
from synq_mcp.core.rct_power import RCTPowerCalculator
from synq_mcp.data.dataset import BookingDataset
from synq_mcp.state.member_state import MemberStateEngine, OrthogonalMemberState
from synq_mcp.state.position_projection import (
    CommunityPosition,
    PositionAssessment,
    RosterPositionSummary,
    project_roster_positions,
)


_WEEKDAY_ABBR = ("Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun")


def _format_day_time_label(slot_key: str) -> str:
    """Turn 'venue_id|3|08:00' into 'Thu 08:00' so LLMs never have to guess day numbering."""
    parts = slot_key.split("|")
    if len(parts) >= 3:
        try:
            wd = int(parts[1])
            if 0 <= wd <= 6:
                return f"{_WEEKDAY_ABBR[wd]} {parts[2]}"
        except ValueError:
            pass
    return slot_key


def audit_capacity_and_onboarding(
    dataset: BookingDataset,
    states: Dict[str, OrthogonalMemberState],
    *,
    default_capacity: Optional[int] = None,
) -> Dict[str, Any]:
    """
    Compute baseline capacity utilisation, slot/container density breakdown,
    and visits 1-2 / 3-9 / 10+ progression funnel.
    """
    # 1. Group attended members per session
    sess_members: Dict[str, set] = defaultdict(set)
    sess_meta: Dict[str, Dict[str, Any]] = {}

    for ev in dataset.events:
        ek = str(ev.get("event_kind") or "attendance").lower()
        st = str(ev.get("status") or "").lower()
        if ek == EventKind.CANCELLATION.value or any(
            bad in st for bad in ("cancel", "no_show", "noshow", "no-show", "absent")
        ):
            continue
        sid = ev["session_id"]
        sess_members[sid].add(ev["principal_id"])
        if sid not in sess_meta:
            dt = ensure_utc(ev.get("parsed_dt"))
            sess_meta[sid] = {
                "session_id": sid,
                "dt": dt,
                "slot_key": ev.get("slot_key") or "unknown",
                "discipline": ev.get("discipline") or "default",
                "instructor_id": ev.get("instructor_id"),
                "capacity_limit": ev.get("capacity_limit"),
            }
        elif sess_meta[sid]["capacity_limit"] is None and ev.get("capacity_limit") is not None:
            sess_meta[sid]["capacity_limit"] = ev.get("capacity_limit")

    session_count = len(sess_members)
    occupancies = [len(m) for m in sess_members.values()]
    avg_occupied = round(sum(occupancies) / session_count, 2) if session_count > 0 else 0.0

    # Utilisation (using per-session capacity_limit if available, else default_capacity)
    util_ratios: List[float] = []
    caps_used: List[int] = []
    peak_utils: List[float] = []
    offpeak_utils: List[float] = []
    slot_stats: Dict[str, Dict[str, Any]] = defaultdict(
        lambda: {"sessions": 0, "total_attended": 0, "capacities": [], "discipline": "default"}
    )

    for sid, members in sess_members.items():
        meta = sess_meta[sid]
        occ = len(members)
        cap = meta["capacity_limit"] if (meta["capacity_limit"] and meta["capacity_limit"] > 0) else default_capacity
        sk = meta["slot_key"]
        slot_stats[sk]["sessions"] += 1
        slot_stats[sk]["total_attended"] += occ
        slot_stats[sk]["discipline"] = meta["discipline"]
        if cap and cap > 0:
            ratio = min(1.0, occ / float(cap))
            util_ratios.append(ratio)
            caps_used.append(int(cap))
            slot_stats[sk]["capacities"].append(int(cap))
            dt = meta["dt"]
            if dt is not None:
                is_peak = (dt.weekday() >= 5 and 8 <= dt.hour <= 12) or (
                    dt.weekday() < 5 and (dt.hour in (7, 8, 9, 17, 18, 19))
                )
                if is_peak:
                    peak_utils.append(ratio)
                else:
                    offpeak_utils.append(ratio)

    avg_capacity = round(sum(caps_used) / len(caps_used), 2) if caps_used else None
    avg_utilisation_pct = round(100.0 * (sum(util_ratios) / len(util_ratios)), 1) if util_ratios else None
    peak_util_pct = round(100.0 * (sum(peak_utils) / len(peak_utils)), 1) if peak_utils else None
    offpeak_util_pct = round(100.0 * (sum(offpeak_utils) / len(offpeak_utils)), 1) if offpeak_utils else None

    # Top & bottom recurring time slots (min 3 occurrences)
    recurring_slots: List[Dict[str, Any]] = []
    for sk, st in slot_stats.items():
        if st["sessions"] < 3:
            continue
        mean_occ = round(st["total_attended"] / st["sessions"], 2)
        mean_cap = round(sum(st["capacities"]) / len(st["capacities"]), 1) if st["capacities"] else None
        util_pct = round(100.0 * mean_occ / mean_cap, 1) if (mean_cap and mean_cap > 0) else None
        recurring_slots.append({
            "slot_key": sk,
            "day_time_label": _format_day_time_label(sk),
            "discipline": st["discipline"],
            "sessions_observed": st["sessions"],
            "avg_occupied": mean_occ,
            "avg_capacity": mean_cap,
            "utilisation_pct": util_pct,
        })

    recurring_slots.sort(key=lambda r: (r["utilisation_pct"] if r["utilisation_pct"] is not None else -1.0, r["avg_occupied"]), reverse=True)

    # 2. Onboarding & Lifecycle Progression Funnel (visits 1-2 / 3-9 / 10+)
    total_with_visits = 0
    v1_only = 0
    v1_to_2 = 0
    v3_to_9 = 0
    v10_plus = 0
    reached_2_plus = 0
    reached_4_plus = 0
    reached_10_plus = 0

    for st in states.values():
        v = st.maturity.effective_visits
        if v <= 0:
            continue
        total_with_visits += 1
        if v == 1:
            v1_only += 1
        if v <= 2:
            v1_to_2 += 1
        elif v <= 9:
            v3_to_9 += 1
        else:
            v10_plus += 1
        if v >= 2:
            reached_2_plus += 1
        if v >= 4:
            reached_4_plus += 1
        if v >= 10:
            reached_10_plus += 1

    def _pct(num: int, den: int) -> float:
        return round(100.0 * num / den, 1) if den > 0 else 0.0

    return {
        "capacity": {
            "sessions_observed": session_count,
            "avg_occupied_per_session": avg_occupied,
            "avg_capacity": avg_capacity,
            "avg_utilisation_pct": avg_utilisation_pct,
            "peak_utilisation_pct": peak_util_pct,
            "offpeak_utilisation_pct": offpeak_util_pct,
            "unused_capacity_pct": round(100.0 - avg_utilisation_pct, 1) if avg_utilisation_pct is not None else None,
            "capacity_data_source": (
                "dataset_capacity_column"
                if dataset.audit.capacity_available
                else ("operator_default_capacity" if default_capacity else "unavailable")
            ),
            "strongest_recurring_slots": recurring_slots[:5],
            "underutilised_recurring_slots": list(reversed(recurring_slots[-5:])) if recurring_slots else [],
        },
        "onboarding_and_progression": {
            "members_with_observed_visits": total_with_visits,
            "visit_bands": {
                "early_stage_1_to_2_visits": {"count": v1_to_2, "share_pct": _pct(v1_to_2, total_with_visits)},
                "consolidation_3_to_9_visits": {"count": v3_to_9, "share_pct": _pct(v3_to_9, total_with_visits)},
                "tenured_10_plus_visits": {"count": v10_plus, "share_pct": _pct(v10_plus, total_with_visits)},
            },
            "progression_rates": {
                "single_visit_dropoff_pct": _pct(v1_only, total_with_visits),
                "visit_1_to_2_progression_pct": _pct(reached_2_plus, total_with_visits),
                "visit_2_to_4_progression_pct": _pct(reached_4_plus, reached_2_plus),
                "visit_4_to_10_progression_pct": _pct(reached_10_plus, reached_4_plus),
            },
            "note": "Observed lifetime/window visit distribution; age-adjusted cohort conversion requires signup/purchase dates.",
        },
    }


def analyze_instructor_dependency(
    dataset: BookingDataset,
    states: Dict[str, OrthogonalMemberState],
    summary: RosterPositionSummary,
    *,
    exclusive_threshold: float = DEFAULT_EXCLUSIVE_THRESHOLD,
    dependency_threshold: float = DEFAULT_DEPENDENCY_THRESHOLD,
    min_visits_floor: int = DEFAULT_MIN_VISITS_FLOOR,
    min_clients_for_analysis: int = DEFAULT_MIN_CLIENTS_FOR_STAFF_ANALYSIS,
) -> Dict[str, Any]:
    """Run Artist-vs-Brand instructor dependency and churn variance analysis."""
    if not dataset.audit.instructor_ids_available:
        return {
            "status": "unavailable",
            "reason": "Dataset does not include an instructor/coach column.",
            "dependency_risks": [],
            "flagged_churn_variance": [],
        }

    pos_by_member = {a.member_id: a.position for a in summary.assessments}
    interactions_by_member: Dict[str, List[str]] = defaultdict(list)

    for ev in dataset.events:
        ek = str(ev.get("event_kind") or "attendance").lower()
        st = str(ev.get("status") or "").lower()
        if ek == EventKind.CANCELLATION.value or any(
            bad in st for bad in ("cancel", "no_show", "noshow", "no-show", "absent")
        ):
            continue
        inst = ev.get("instructor_id")
        if inst:
            interactions_by_member[ev["principal_id"]].append(str(inst))

    member_records: List[Dict[str, Any]] = []
    for mid, st_obj in states.items():
        if st_obj.maturity.effective_visits <= 0:
            continue
        pos = pos_by_member.get(mid)
        status = (
            "churned"
            if pos in {CommunityPosition.DORMANT, CommunityPosition.ATTENDANCE_DRIFT, CommunityPosition.AT_RISK_ANCHOR}
            else "active"
        )
        member_records.append({
            "member_id": mid,
            "status": status,
            "interactions": interactions_by_member.get(mid, []),
        })

    analyzer = StaffImpactAnalyzer()
    res = analyzer.analyze_impact(
        member_records,
        exclusive_threshold=exclusive_threshold,
        dependency_threshold=dependency_threshold,
        min_visits_floor=min_visits_floor,
        min_clients_for_analysis=min_clients_for_analysis,
    )
    res["metric_definition"] = (
        "churn_rate measures the share of an instructor's clients currently classified as "
        "Dormant, Attendance drift, or At-risk anchor (lapsed/drifting retention risk)—"
        "NOT class booking cancellations."
    )
    return res


def model_growth_without_expansion(
    baseline_annual_revenue: float,
    *,
    currency: str = "GBP",
    current_utilisation_pct: Optional[float] = None,
    avg_capacity: Optional[float] = None,
    human_onboarding_lift_pct: float = 10.88,
    automated_new_dev_lift_pct: float = 7.27,
    automated_retention_lift_pct: float = 5.45,
    year_one_cash_realisation_ratio: float = 0.548,
    incremental_contribution_margin: float = 0.818,
) -> Dict[str, Any]:
    """
    Case Study 004 percentage-based economic sensitivity scenario on an operator's
    own baseline revenue—preserving full separation of human-led vs automated layers,
    Year-1 cash vs annualised revenue, and explicit non-causal disclosure.
    """
    if baseline_annual_revenue <= 0:
        raise ValueError("baseline_annual_revenue must be > 0")

    def _scenario(scale: float, label: str) -> Dict[str, Any]:
        h_raw = human_onboarding_lift_pct * scale
        a_new_raw = automated_new_dev_lift_pct * scale
        a_ret_raw = automated_retention_lift_pct * scale
        auto_sub_raw = a_new_raw + a_ret_raw
        comb_raw = h_raw + auto_sub_raw

        h_pct = round(h_raw, 1)
        a_new_pct = round(a_new_raw, 1)
        a_ret_pct = round(a_ret_raw, 1)
        auto_sub_pct = round(auto_sub_raw, 1)
        comb_pct = round(comb_raw, 1)

        ann_rev = round(baseline_annual_revenue * (comb_raw / 100.0), 2)
        auto_ann_rev = round(baseline_annual_revenue * (auto_sub_raw / 100.0), 2)
        y1_cash = round(ann_rev * year_one_cash_realisation_ratio, 2)
        y1_contrib = round(y1_cash * incremental_contribution_margin, 2)
        y1_cash_pct = round(100.0 * y1_cash / baseline_annual_revenue, 1)
        y1_contrib_pct = round(100.0 * y1_contrib / baseline_annual_revenue, 1)

        implied_util = (
            round(min(100.0, current_utilisation_pct * (1.0 + comb_pct / 100.0)), 1)
            if current_utilisation_pct is not None
            else None
        )
        implied_occ = (
            round(avg_capacity * (implied_util / 100.0), 2)
            if (avg_capacity is not None and implied_util is not None)
            else None
        )

        return {
            "scenario": label,
            "human_led_onboarding_lift_pct": h_pct,
            "automated_new_customer_dev_lift_pct": a_new_pct,
            "automated_established_retention_lift_pct": a_ret_pct,
            "incremental_automation_subtotal_pct": auto_sub_pct,
            "combined_annualised_lift_pct": comb_pct,
            "annualised_incremental_revenue": ann_rev,
            "automation_only_annualised_revenue": auto_ann_rev,
            "year_one_incremental_collected_cash": y1_cash,
            "year_one_cash_pct_of_baseline": y1_cash_pct,
            "year_one_operating_contribution": y1_contrib,
            "year_one_contribution_pct_of_baseline": y1_contrib_pct,
            "revenue_equivalent_utilisation_pct": implied_util,
            "revenue_equivalent_occupied_spots": implied_occ,
        }

    return {
        "currency": currency,
        "baseline_annual_revenue": round(baseline_annual_revenue, 2),
        "current_utilisation_pct": current_utilisation_pct,
        "avg_capacity": avg_capacity,
        "assumptions": {
            "year_one_cash_realisation_ratio": year_one_cash_realisation_ratio,
            "incremental_contribution_margin_after_friction": incremental_contribution_margin,
            "reference_benchmark": "SYNQ Case Study 004 (boutique studio central model)",
        },
        "scenarios": {
            "conservative_50pct_of_reference": _scenario(0.5, "conservative"),
            "central_case_study_004_reference": _scenario(1.0, "central"),
            "upside_125pct_of_reference": _scenario(1.25, "upside"),
        },
        "commercial_discipline_guard": (
            "Illustrative modelling scenario only—not realised cash or verified causal attribution. "
            "Technology licence ROI should be assessed against the incremental automation subtotal alone, "
            "and realised lift requires member-level or matched-site controlled validation."
        ),
    }


def size_causal_pilot_from_roster(
    summary: RosterPositionSummary,
    *,
    baseline_outcome_rate: float = 0.20,
    expected_relative_lift: float = 0.50,
    alpha: float = 0.05,
    target_power: float = 0.80,
) -> Dict[str, Any]:
    """
    Size controlled two-arm pilots directly against the operator's actual
    eligible cohorts discovered in `map_community_positions`.
    """
    counts = summary.position_counts
    routing_eligible = (
        counts.get(CommunityPosition.SOCIALLY_ISOLATED.value, 0)
        + counts.get(CommunityPosition.EMERGING_CONNECTIONS.value, 0)
        + counts.get(CommunityPosition.NEW_ENTRANT.value, 0)
    )
    retention_eligible = (
        counts.get(CommunityPosition.ATTENDANCE_DRIFT.value, 0)
        + counts.get(CommunityPosition.AT_RISK_ANCHOR.value, 0)
    )

    routing_power = RCTPowerCalculator.calculate_statistical_power(
        cohort_size=routing_eligible,
        baseline_rate=baseline_outcome_rate,
        expected_relative_lift=expected_relative_lift,
        alpha=alpha,
        target_power=target_power,
        outcome_name="familiarity_routing_conversion_or_tie_formation",
    )
    retention_power = RCTPowerCalculator.calculate_statistical_power(
        cohort_size=retention_eligible,
        baseline_rate=baseline_outcome_rate,
        expected_relative_lift=expected_relative_lift,
        alpha=alpha,
        target_power=target_power,
        outcome_name="retention_re_attendance_recovery",
    )

    return {
        "eligible_cohorts_detected": {
            "familiarity_routing_pool": routing_eligible,
            "retention_reembedding_pool": retention_eligible,
        },
        "familiarity_routing_pilot_power": routing_power,
        "retention_pilot_power": retention_power,
        "commercial_bridge": {
            "free_oss_scope": (
                "Full local retention operating system: 6-position diagnosis, universal third-party "
                "aggregator & channel-disruption guard, Room Gravity schedule fixes, capped weekly "
                "operator floor brief, period-over-period progress tracking, and RCT power sizing."
            ),
            "consultancy_and_booking_url": "https://synq-ei.com/mcp",
            "commercial_next_steps": [
                "Fixed-Fee FDE Sprint (2-4 weeks): hands-on onboarding redesign, floor SOPs, staff-led anchor recovery, and multi-site baseline (50% credited toward Year-1 Pro within 30 days).",
                "SYNQ Pro Commercial Licence: live bidirectional PMS sync, real-time forward-roster familiarity routing, 7-gate automated brand-safe dispatch, V3 vertical calibration, and pre-registered causal attribution.",
            ],
        },
    }


def _is_attended_event(ev: Dict[str, Any]) -> bool:
    ek = str(ev.get("event_kind") or "attendance").lower()
    st = str(ev.get("status") or "").lower()
    if ek == EventKind.CANCELLATION.value:
        return False
    if any(bad in st for bad in ("cancel", "no_show", "noshow", "no-show", "absent")):
        return False
    return True


def _time_band_label(dt: Optional[datetime]) -> str:
    if dt is None:
        return "unknown"
    day_group = "weekend" if dt.weekday() >= 5 else "weekday"
    hr = dt.hour
    if hr < 9:
        slot = "early"
    elif hr < 12:
        slot = "morning"
    elif hr < 17:
        slot = "midday"
    else:
        slot = "evening"
    return f"{day_group}_{slot}"


def identify_room_gravity_and_schedule_fixes(
    dataset: BookingDataset,
    states: Dict[str, OrthogonalMemberState],
    summary: RosterPositionSummary,
    *,
    default_capacity: Optional[int] = None,
    min_sessions: int = 3,
) -> Dict[str, Any]:
    """
    Identify high-gravity 'Landing Pad' recurring slots for newcomers and isolated
    regulars, Visit-1 onboarding leakage slots, chronic dead-capacity slots, and
    aggregator-heavy conversion opportunities.
    """
    # Track earliest attended event per member to map Visit-1 entry slot
    first_visit_by_member: Dict[str, Tuple[datetime, str]] = {}
    sess_meta: Dict[str, Dict[str, Any]] = {}
    sess_members: Dict[str, Set[str]] = defaultdict(set)
    slot_channel_counts: Dict[str, Counter] = defaultdict(Counter)
    slot_hosts: Dict[str, Counter] = defaultdict(Counter)

    for ev in dataset.events:
        if not _is_attended_event(ev):
            continue
        pid = ev["principal_id"]
        sid = ev["session_id"]
        dt = ensure_utc(ev.get("parsed_dt"))
        sk = ev.get("slot_key") or "unknown"

        sess_members[sid].add(pid)
        if sid not in sess_meta:
            sess_meta[sid] = {
                "slot_key": sk,
                "dt": dt,
                "discipline": ev.get("discipline") or "default",
                "capacity_limit": ev.get("capacity_limit"),
                "instructor_id": ev.get("instructor_id"),
            }
        elif sess_meta[sid]["capacity_limit"] is None and ev.get("capacity_limit") is not None:
            sess_meta[sid]["capacity_limit"] = ev.get("capacity_limit")

        if ev.get("instructor_id"):
            slot_hosts[sk][str(ev["instructor_id"])] += 1

        origin = classify_booking_origin(
            pass_name=ev.get("pass_name"),
            booking_source=ev.get("booking_source"),
            amount_paid=ev.get("amount_paid"),
        )
        if origin in DIRECT_ORIGINS:
            slot_channel_counts[sk]["direct"] += 1
        elif origin in AGGREGATOR_ORIGINS:
            slot_channel_counts[sk]["third_party"] += 1
        else:
            slot_channel_counts[sk]["other"] += 1

        if dt is not None:
            prev = first_visit_by_member.get(pid)
            if prev is None or dt < prev[0]:
                first_visit_by_member[pid] = (dt, sk)

    # First-visit entrants & Visit-1->2 return rate per slot
    slot_v1_entrants: Counter = Counter()
    slot_v1_returned: Counter = Counter()
    total_v1 = 0
    total_v1_ret = 0
    for mid, (_, sk) in first_visit_by_member.items():
        st = states.get(mid)
        if st is None or st.maturity.effective_visits <= 0:
            continue
        slot_v1_entrants[sk] += 1
        total_v1 += 1
        if st.maturity.effective_visits >= 2:
            slot_v1_returned[sk] += 1
            total_v1_ret += 1

    overall_v1_return_pct = round(100.0 * total_v1_ret / total_v1, 1) if total_v1 > 0 else 0.0

    # Aggregate slot-level social density & capacity metrics
    pos_by_member = {a.member_id: a.position for a in summary.assessments}
    slot_acc: Dict[str, Dict[str, Any]] = defaultdict(
        lambda: {
            "sessions": 0,
            "total_att": 0,
            "capacities": [],
            "repeat_reg_att": 0,
            "embedded_att": 0,
            "tie_sum": 0,
            "discipline_counts": Counter(),
            "time_band": "unknown",
        }
    )

    for sid, members in sess_members.items():
        meta = sess_meta[sid]
        sk = meta["slot_key"]
        occ = len(members)
        cap = meta["capacity_limit"] if (meta["capacity_limit"] and meta["capacity_limit"] > 0) else default_capacity
        acc = slot_acc[sk]
        acc["sessions"] += 1
        acc["total_att"] += occ
        acc["discipline_counts"][meta["discipline"]] += 1
        if acc["time_band"] == "unknown":
            acc["time_band"] = _time_band_label(meta["dt"])
        if cap and cap > 0:
            acc["capacities"].append(int(cap))
        for mid in members:
            st = states.get(mid)
            if st is None:
                continue
            if st.maturity.effective_visits >= 4:
                acc["repeat_reg_att"] += 1
            pos = pos_by_member.get(mid)
            if pos in {CommunityPosition.SOCIALLY_EMBEDDED, CommunityPosition.EMERGING_CONNECTIONS} or st.social.active_ties >= 1:
                acc["embedded_att"] += 1
            acc["tie_sum"] += st.social.active_ties

    slot_rows: List[Dict[str, Any]] = []
    provenance_any = any(
        (c["direct"] + c["third_party"]) > 0 for c in slot_channel_counts.values()
    )

    for sk, acc in slot_acc.items():
        if acc["sessions"] < min_sessions:
            continue
        tot = acc["total_att"]
        mean_occ = round(tot / acc["sessions"], 2)
        mean_cap = round(sum(acc["capacities"]) / len(acc["capacities"]), 1) if acc["capacities"] else None
        util_pct = round(min(100.0, 100.0 * mean_occ / mean_cap), 1) if (mean_cap and mean_cap > 0) else None
        open_spots = round(max(0.0, mean_cap - mean_occ), 2) if mean_cap is not None else None

        repeat_share = round(100.0 * acc["repeat_reg_att"] / tot, 1) if tot > 0 else 0.0
        embedded_share = round(100.0 * acc["embedded_att"] / tot, 1) if tot > 0 else 0.0
        avg_ties = round(acc["tie_sum"] / tot, 2) if tot > 0 else 0.0

        # Headroom multiplier: rooms that are >=95% packed cannot absorb newcomers
        if open_spots is None:
            headroom_score = 0.8
        elif open_spots >= 1.5 and (util_pct is None or util_pct <= 88.0):
            headroom_score = 1.0
        elif open_spots >= 0.75:
            headroom_score = 0.65
        else:
            headroom_score = 0.15

        gravity_score = round(
            100.0
            * (
                0.45 * (embedded_share / 100.0)
                + 0.35 * min(1.0, avg_ties / 4.0)
                + 0.20 * headroom_score
            ),
            1,
        )

        v1_n = int(slot_v1_entrants.get(sk, 0))
        v1_ret = int(slot_v1_returned.get(sk, 0))
        v1_ret_pct = round(100.0 * v1_ret / v1_n, 1) if v1_n > 0 else None

        ch = slot_channel_counts[sk]
        ch_tot = ch["direct"] + ch["third_party"] + ch["other"]
        direct_pct = round(100.0 * ch["direct"] / ch_tot, 1) if (provenance_any and ch_tot > 0) else None
        agg_pct = round(100.0 * ch["third_party"] / ch_tot, 1) if (provenance_any and ch_tot > 0) else None

        primary_disc = acc["discipline_counts"].most_common(1)[0][0] if acc["discipline_counts"] else "default"
        primary_host = slot_hosts[sk].most_common(1)[0][0] if slot_hosts[sk] else None

        slot_rows.append({
            "slot_key": sk,
            "day_time_label": _format_day_time_label(sk),
            "time_band": acc["time_band"],
            "discipline": primary_disc,
            "primary_host": primary_host,
            "sessions_observed": acc["sessions"],
            "avg_occupied": mean_occ,
            "avg_capacity": mean_cap,
            "utilisation_pct": util_pct,
            "open_spots_avg": open_spots,
            "repeat_regular_share_pct": repeat_share,
            "embedded_regular_share_pct": embedded_share,
            "avg_active_ties_in_room": avg_ties,
            "room_gravity_score": gravity_score,
            "first_visit_entrants": v1_n,
            "first_visit_return_rate_pct": v1_ret_pct,
            "direct_share_pct": direct_pct,
            "third_party_share_pct": agg_pct,
        })

    # 1. Top Landing Pad slots (high gravity + real open headroom)
    landing_candidates = [
        r for r in slot_rows
        if r["open_spots_avg"] is None or r["open_spots_avg"] >= 0.75
    ]
    landing_candidates.sort(key=lambda r: (r["room_gravity_score"], r["embedded_regular_share_pct"]), reverse=True)
    top_landing_pads = landing_candidates[:5]

    # 2. Visit-1 Leakage slots (>=3 first-time visitors with below-benchmark return rate)
    leakage_cutoff = max(55.0, overall_v1_return_pct - 8.0) if overall_v1_return_pct > 0 else 55.0
    leakage_slots = [
        r for r in slot_rows
        if r["first_visit_entrants"] >= 3
        and r["first_visit_return_rate_pct"] is not None
        and r["first_visit_return_rate_pct"] < leakage_cutoff
    ]
    leakage_slots.sort(key=lambda r: (r["first_visit_return_rate_pct"], -r["first_visit_entrants"]))

    # 3. Chronic underutilised / dead-capacity slots
    overall_avg_occ = (
        sum(r["avg_occupied"] for r in slot_rows) / len(slot_rows) if slot_rows else 0.0
    )
    dead_slots: List[Dict[str, Any]] = []
    for r in slot_rows:
        if r["sessions_observed"] < max(4, min_sessions):
            continue
        is_dead = (
            (r["utilisation_pct"] is not None and r["utilisation_pct"] < 35.0)
            or (r["utilisation_pct"] is None and overall_avg_occ > 0 and r["avg_occupied"] <= 0.55 * overall_avg_occ)
        )
        if is_dead:
            dead_slots.append(r)
    dead_slots.sort(key=lambda r: (r["utilisation_pct"] if r["utilisation_pct"] is not None else r["avg_occupied"]))

    # 4. Aggregator-heavy slots (prime on-site direct-conversion opportunities)
    agg_heavy_slots = [
        r for r in slot_rows
        if r["third_party_share_pct"] is not None and r["third_party_share_pct"] >= 25.0
    ]
    agg_heavy_slots.sort(key=lambda r: r["third_party_share_pct"], reverse=True)

    return {
        "recurring_slots_analysed": len(slot_rows),
        "venue_first_visit_return_rate_pct": overall_v1_return_pct,
        "top_landing_pad_slots": top_landing_pads,
        "visit_1_leakage_slots": leakage_slots[:5],
        "chronic_underutilised_slots": dead_slots[:5],
        "aggregator_heavy_slots": agg_heavy_slots[:5] if provenance_any else [],
        "recommended_actions": [
            "Route New Entrants and Socially Isolated regulars into `top_landing_pad_slots` where established regulars create welcoming room gravity and open spots exist.",
            "Audit host welcome routine and pacing in `visit_1_leakage_slots` (highest drop-off after Visit 1).",
            "Consolidate, re-time, or refresh hosts on `chronic_underutilised_slots` before adding new timetable capacity.",
        ],
    }


def generate_weekly_operator_brief(
    dataset: BookingDataset,
    states: Dict[str, OrthogonalMemberState],
    summary: RosterPositionSummary,
    graph: Dict[str, Any],
    *,
    max_actions: int = 15,
    default_capacity: Optional[int] = None,
) -> Dict[str, Any]:
    """
    Generate a capped, brand-safe weekly floor execution brief for operators.
    Automatically enforces hard suppressions (Socially embedded regulars,
    future-booked holidays, third-party aggregator outreach blocks, and
    channel-disruption guards) and attaches concrete Room Gravity landing-pad
    slots or compatible secondary hosts to every recommended action.
    """
    cap_n = max(1, min(int(max_actions), 50))
    gravity = identify_room_gravity_and_schedule_fixes(
        dataset, states, summary, default_capacity=default_capacity
    )
    landing_pads = gravity.get("top_landing_pad_slots", [])

    # Build member favorite slot/time_band/host & host-schedule lookup from attended events
    member_slots: Dict[str, Counter] = defaultdict(Counter)
    member_bands: Dict[str, Counter] = defaultdict(Counter)
    member_disciplines: Dict[str, Counter] = defaultdict(Counter)
    host_slots: Dict[str, Dict[str, Any]] = {}
    band_hosts: Dict[str, Counter] = defaultdict(Counter)
    disc_hosts: Dict[str, Counter] = defaultdict(Counter)

    for ev in dataset.events:
        if not _is_attended_event(ev):
            continue
        pid = ev["principal_id"]
        sk = ev.get("slot_key") or "unknown"
        dt = ensure_utc(ev.get("parsed_dt"))
        band = _time_band_label(dt)
        disc = str(ev.get("discipline") or "default")
        host = ev.get("instructor_id")

        member_slots[pid][sk] += 1
        member_bands[pid][band] += 1
        member_disciplines[pid][disc] += 1

        if host:
            h_str = str(host)
            band_hosts[band][h_str] += 1
            disc_hosts[disc][h_str] += 1
            if h_str not in host_slots:
                host_slots[h_str] = {"slots": Counter(), "disciplines": Counter()}
            host_slots[h_str]["slots"][sk] += 1
            host_slots[h_str]["disciplines"][disc] += 1

    def _pick_landing_pad(mid: str) -> Optional[Dict[str, Any]]:
        if not landing_pads:
            return None
        pref_band = member_bands[mid].most_common(1)[0][0] if member_bands[mid] else None
        pref_disc = member_disciplines[mid].most_common(1)[0][0] if member_disciplines[mid] else None
        for lp in landing_pads:
            if pref_band and lp["time_band"] == pref_band:
                return lp
        for lp in landing_pads:
            if pref_disc and lp["discipline"] == pref_disc:
                return lp
        return landing_pads[0]

    def _pick_secondary_host(mid: str, primary_host: Optional[str]) -> Optional[Dict[str, Any]]:
        if not primary_host:
            return None
        pref_band = member_bands[mid].most_common(1)[0][0] if member_bands[mid] else None
        pref_disc = member_disciplines[mid].most_common(1)[0][0] if member_disciplines[mid] else None
        candidates: List[str] = []
        if pref_band:
            candidates.extend([h for h, _ in band_hosts[pref_band].most_common(5) if h != primary_host])
        if pref_disc:
            candidates.extend([h for h, _ in disc_hosts[pref_disc].most_common(5) if h != primary_host and h not in candidates])
        if not candidates:
            candidates = [h for h in sorted(host_slots.keys()) if h != primary_host]
        if not candidates:
            return None
        sec = candidates[0]
        top_sk = host_slots[sec]["slots"].most_common(1)[0][0] if host_slots[sec]["slots"] else None
        return {
            "recommended_secondary_host": sec,
            "example_slot": _format_day_time_label(top_sk) if top_sk else None,
        }

    # Suppression audit & candidate buckets
    suppressed = {
        "socially_embedded_protected": 0,
        "holiday_future_booking_protected": 0,
        "third_party_aggregator_or_non_direct_blocked": 0,
        "channel_disruption_suppressed": 0,
        "dormant_or_insufficient_excluded": 0,
    }

    anchors: List[PositionAssessment] = []
    new_entrants: List[PositionAssessment] = []
    drifters: List[PositionAssessment] = []
    isolated: List[PositionAssessment] = []
    host_dep_active: List[PositionAssessment] = []

    for a in summary.assessments:
        st = a.orthogonal_state
        if st is None:
            continue
        if "channel_disruption_suppressed" in a.secondary_flags and a.position == CommunityPosition.INSUFFICIENT_DATA:
            suppressed["channel_disruption_suppressed"] += 1
            continue
        if a.direct_outreach_blocked:
            suppressed["third_party_aggregator_or_non_direct_blocked"] += 1
            continue
        if a.position in {
            CommunityPosition.DORMANT,
            CommunityPosition.NO_VERIFIED_ATTENDANCE,
            CommunityPosition.INSUFFICIENT_DATA,
        }:
            suppressed["dormant_or_insufficient_excluded"] += 1
            continue
        if "holiday_future_booking_protected" in a.secondary_flags:
            suppressed["holiday_future_booking_protected"] += 1
            continue
        if a.position == CommunityPosition.SOCIALLY_EMBEDDED:
            suppressed["socially_embedded_protected"] += 1
            continue

        if a.position == CommunityPosition.AT_RISK_ANCHOR:
            anchors.append(a)
        elif a.position == CommunityPosition.NEW_ENTRANT:
            new_entrants.append(a)
        elif a.position == CommunityPosition.ATTENDANCE_DRIFT:
            drifters.append(a)
        elif a.position == CommunityPosition.SOCIALLY_ISOLATED:
            isolated.append(a)
        elif "instructor_dependent" in a.secondary_flags:
            host_dep_active.append(a)

    # Sort each bucket by impact priority
    anchors.sort(key=lambda a: (-(a.orthogonal_state.social.established_ties if a.orthogonal_state else 0), a.member_id))
    new_entrants.sort(
        key=lambda a: (
            a.orthogonal_state.maturity.effective_visits if a.orthogonal_state else 99,
            -(a.orthogonal_state.maturity.days_since_last_visit or 0.0) if a.orthogonal_state else 0.0,
        )
    )
    drifters.sort(
        key=lambda a: (
            -(a.orthogonal_state.maturity.effective_visits if a.orthogonal_state else 0),
            a.orthogonal_state.maturity.days_since_last_visit or 999.0 if a.orthogonal_state else 999.0,
        )
    )
    isolated.sort(
        key=lambda a: (
            0 if "unanchored_regular_priority" in a.secondary_flags else 1,
            -(a.orthogonal_state.maturity.recent_60d_visits if a.orthogonal_state else 0),
        )
    )

    actions: List[Dict[str, Any]] = []
    used_ids: Set[str] = set()

    def _usual_slot_label(mid: str) -> Optional[str]:
        if not member_slots[mid]:
            return None
        return _format_day_time_label(member_slots[mid].most_common(1)[0][0])

    # Quota allocation across the 4 high-impact levers (guarantees balanced Monday brief)
    anchor_quota = min(len(anchors), max(2, cap_n // 3))
    new_quota = min(len(new_entrants), max(2, cap_n // 4))
    drift_quota = min(len(drifters), max(2, cap_n // 3))
    iso_quota = max(1, cap_n - anchor_quota - new_quota - drift_quota)

    def _append_anchor(a: PositionAssessment) -> None:
        st = a.orthogonal_state
        assert st is not None
        usual = _usual_slot_label(a.member_id)
        actions.append({
            "priority": 1,
            "lever": "anchor_hub_protection",
            "member_id": a.member_id,
            "position": a.position.value,
            "days_since_last_visit": st.maturity.days_since_last_visit,
            "visits": st.maturity.effective_visits,
            "usual_slot": usual,
            "usual_host": st.staff.primary_instructor,
            "suggested_action": (
                f"Personal founder/lead-host check-in referencing their usual {usual or 'session'} routine "
                f"(keep warm and human; never mention retention metrics or other members)."
            ),
        })
        used_ids.add(a.member_id)

    def _append_new_entrant(a: PositionAssessment) -> None:
        st = a.orthogonal_state
        assert st is not None
        lp = _pick_landing_pad(a.member_id)
        lp_desc = f"{lp['day_time_label']} ({lp['discipline']})" if lp else "an established welcoming session"
        actions.append({
            "priority": 2,
            "lever": "new_entrant_landing_pad",
            "member_id": a.member_id,
            "position": a.position.value,
            "days_since_last_visit": st.maturity.days_since_last_visit,
            "visits": st.maturity.effective_visits,
            "recommended_landing_pad_slot": lp["day_time_label"] if lp else None,
            "recommended_landing_pad_discipline": lp["discipline"] if lp else None,
            "suggested_action": (
                f"Welcome follow-up after Visit {st.maturity.effective_visits}: invite them to try {lp_desc}, "
                f"which has strong regular community atmosphere and open space."
            ),
        })
        used_ids.add(a.member_id)

    def _append_drifter(a: PositionAssessment) -> None:
        st = a.orthogonal_state
        assert st is not None
        usual = _usual_slot_label(a.member_id)
        actions.append({
            "priority": 3,
            "lever": "attendance_drift_reembedding",
            "member_id": a.member_id,
            "position": a.position.value,
            "days_since_last_visit": st.maturity.days_since_last_visit,
            "visits": st.maturity.effective_visits,
            "usual_slot": usual,
            "usual_host": st.staff.primary_instructor,
            "suggested_action": (
                f"Warm human check-in before routine breaks: invite them back to {usual or 'their regular slot'} "
                f"with zero discount pressure or analytical jargon."
            ),
        })
        used_ids.add(a.member_id)

    def _append_isolated(a: PositionAssessment) -> None:
        st = a.orthogonal_state
        assert st is not None
        lp = _pick_landing_pad(a.member_id)
        lp_desc = f"{lp['day_time_label']} ({lp['discipline']})" if lp else "a recurring high-gravity slot"
        actions.append({
            "priority": 4,
            "lever": "isolated_regular_familiarity",
            "member_id": a.member_id,
            "position": a.position.value,
            "days_since_last_visit": st.maturity.days_since_last_visit,
            "visits": st.maturity.effective_visits,
            "recommended_landing_pad_slot": lp["day_time_label"] if lp else None,
            "is_unanchored_regular_priority": "unanchored_regular_priority" in a.secondary_flags,
            "suggested_action": (
                f"On-floor host introduction or gentle invite to a consistent recurring slot like {lp_desc} "
                f"so familiar faces build naturally."
            ),
        })
        used_ids.add(a.member_id)

    def _append_host_cross_pollination(a: PositionAssessment) -> None:
        st = a.orthogonal_state
        assert st is not None
        sec = _pick_secondary_host(a.member_id, st.staff.primary_instructor)
        sec_txt = (
            f"{sec['recommended_secondary_host']} ({sec['example_slot']})"
            if sec and sec.get("example_slot")
            else (sec["recommended_secondary_host"] if sec else "a complementary host")
        )
        actions.append({
            "priority": 4,
            "lever": "key_person_cross_pollination",
            "member_id": a.member_id,
            "position": a.position.value,
            "visits": st.maturity.effective_visits,
            "primary_host": st.staff.primary_instructor,
            "host_exclusivity_ratio": st.staff.exclusivity_ratio,
            "recommended_secondary_host": sec["recommended_secondary_host"] if sec else None,
            "suggested_action": (
                f"Warm cross-introduction from {st.staff.primary_instructor} to {sec_txt} "
                f"to reduce single-host dependency risk while respecting the member's routine."
            ),
        })
        used_ids.add(a.member_id)

    for a in anchors[:anchor_quota]:
        if len(actions) < cap_n:
            _append_anchor(a)
    for a in new_entrants[:new_quota]:
        if len(actions) < cap_n and a.member_id not in used_ids:
            _append_new_entrant(a)
    for a in drifters[:drift_quota]:
        if len(actions) < cap_n and a.member_id not in used_ids:
            _append_drifter(a)
    for a in isolated[:iso_quota]:
        if len(actions) < cap_n and a.member_id not in used_ids:
            _append_isolated(a)

    # Top up remaining capacity cleanly in priority order (anchors -> drifters -> new entrants -> isolated -> host dep)
    for bucket, fn in (
        (anchors, _append_anchor),
        (drifters, _append_drifter),
        (new_entrants, _append_new_entrant),
        (isolated, _append_isolated),
        (host_dep_active, _append_host_cross_pollination),
    ):
        for a in bucket:
            if len(actions) >= cap_n:
                break
            if a.member_id not in used_ids:
                fn(a)

    channel_health = graph.get("channel_health") or {}
    channel_alert: Optional[str] = None
    if channel_health.get("channel_disruption_active"):
        channel_alert = (
            "AGGREGATOR_CHANNEL_DISRUPTION active: third-party aggregator volume dropped sharply "
            "relative to direct members. Third-party-only drift alerts have been suppressed and "
            "all third-party visitors remain blocked from direct outreach."
        )
    elif channel_health.get("third_party_visits_share_pct", 0.0) >= 20.0:
        channel_alert = (
            f"Third-party aggregators represent {channel_health['third_party_visits_share_pct']}% of attended visits. "
            f"Use compliant on-site welcome offers in aggregator-heavy slots rather than direct off-platform messaging."
        )

    return {
        "as_of": dataset.as_of.isoformat(),
        "max_actions_cap": cap_n,
        "actions_returned": len(actions),
        "channel_health_alert": channel_alert,
        "channel_health_summary": channel_health,
        "suppression_audit": suppressed,
        "top_landing_pad_slots": landing_pads[:3],
        "weekly_actions": actions,
        "floor_execution_rules": [
            "Translate pseudonymised `M_<10hex>` tokens locally using the lookup CSV written by `write_local_lookup_path`—never paste real member names into external prompts.",
            "Use ordinary human hospitality language: never mention churn scores, community graphs, or other members by name.",
            "Respect every suppression: never message Socially Embedded regulars, holiday-booked members, or third-party aggregator visitors without direct contractual consent.",
        ],
    }


def _snapshot_metrics(
    ds: BookingDataset,
    states: Dict[str, OrthogonalMemberState],
    summary: RosterPositionSummary,
    graph: Dict[str, Any],
    *,
    default_capacity: Optional[int] = None,
) -> Dict[str, Any]:
    cap_res = audit_capacity_and_onboarding(ds, states, default_capacity=default_capacity)
    cap = cap_res["capacity"]
    onb = cap_res["onboarding_and_progression"]
    prog = onb["progression_rates"]
    shares = summary.position_shares_pct
    counts = summary.position_counts
    ch = graph.get("channel_health") or {}

    inst_res = analyze_instructor_dependency(ds, states, summary)
    top_host_dep_pct: Optional[float] = None
    if inst_res.get("status") != "unavailable":
        risks = inst_res.get("dependency_risks") or []
        if risks:
            top_host_dep_pct = round(100.0 * max(float(r.get("dependency_rate", 0.0)) for r in risks), 1)
        else:
            top_host_dep_pct = 0.0

    embedded_share = float(shares.get(CommunityPosition.SOCIALLY_EMBEDDED.value, 0.0))
    emerging_share = float(shares.get(CommunityPosition.EMERGING_CONNECTIONS.value, 0.0))

    return {
        "as_of": ds.as_of.isoformat(),
        "sessions_observed": cap["sessions_observed"],
        "unique_members": len(ds.member_tokens),
        "avg_occupied_per_session": cap["avg_occupied_per_session"],
        "avg_utilisation_pct": cap["avg_utilisation_pct"],
        "visit_1_to_2_progression_pct": prog["visit_1_to_2_progression_pct"],
        "single_visit_dropoff_pct": prog["single_visit_dropoff_pct"],
        "socially_embedded_share_pct": embedded_share,
        "emerging_plus_embedded_share_pct": round(embedded_share + emerging_share, 1),
        "at_risk_anchor_count": counts.get(CommunityPosition.AT_RISK_ANCHOR.value, 0),
        "attendance_drift_count": counts.get(CommunityPosition.ATTENDANCE_DRIFT.value, 0),
        "third_party_visits_share_pct": ch.get("third_party_visits_share_pct") if ch.get("provenance_available") else None,
        "third_party_to_direct_conversion_pct": ch.get("third_party_to_direct_conversion_pct") if ch.get("provenance_available") else None,
        "top_host_exclusive_dependency_pct": top_host_dep_pct,
    }


def compare_period_snapshots(
    current_dataset: BookingDataset,
    current_states: Dict[str, OrthogonalMemberState],
    current_summary: RosterPositionSummary,
    current_graph: Dict[str, Any],
    *,
    baseline_dataset: Optional[BookingDataset] = None,
    baseline_states: Optional[Dict[str, OrthogonalMemberState]] = None,
    baseline_summary: Optional[RosterPositionSummary] = None,
    baseline_graph: Optional[Dict[str, Any]] = None,
    split_date_iso: Optional[str] = None,
    default_capacity: Optional[int] = None,
) -> Dict[str, Any]:
    """
    Compare Period A (baseline) vs Period B (current) either across two loaded
    datasets or by chronologically splitting the active dataset at `split_date_iso`
    (defaulting to the observed window midpoint).
    """
    if baseline_dataset is not None and baseline_states is not None and baseline_summary is not None and baseline_graph is not None:
        mode = "two_loaded_datasets"
        period_a_label = baseline_dataset.source_name
        period_b_label = current_dataset.source_name
        snap_a = _snapshot_metrics(
            baseline_dataset, baseline_states, baseline_summary, baseline_graph, default_capacity=default_capacity
        )
        snap_b = _snapshot_metrics(
            current_dataset, current_states, current_summary, current_graph, default_capacity=default_capacity
        )
    else:
        mode = "chronological_split"
        dts = [ensure_utc(ev.get("parsed_dt")) for ev in current_dataset.events]
        valid_dts = [d for d in dts if d is not None]
        if len(valid_dts) < 4:
            raise ValueError("Not enough timestamped events in dataset to perform a chronological split.")
        min_dt = min(valid_dts)
        max_dt = max(valid_dts)
        if split_date_iso:
            split_dt = ensure_utc(split_date_iso)
            if split_dt is None:
                raise ValueError(f"Invalid split_date_iso: {split_date_iso!r}")
        else:
            split_dt = min_dt + (max_dt - min_dt) / 2

        evs_a = [ev for ev in current_dataset.events if (ensure_utc(ev.get("parsed_dt")) or max_dt) <= split_dt]
        evs_b = [ev for ev in current_dataset.events if (ensure_utc(ev.get("parsed_dt")) or min_dt) > split_dt]
        if not evs_a or not evs_b:
            raise ValueError(
                f"Split timestamp {split_dt.isoformat()} left one period empty "
                f"(period_a={len(evs_a)}, period_b={len(evs_b)}). Choose a split date inside "
                f"[{min_dt.date().isoformat()}, {max_dt.date().isoformat()}]."
            )

        def _build_sub(evs: List[Dict[str, Any]], label: str, sub_as_of: datetime) -> Tuple[BookingDataset, Dict[str, OrthogonalMemberState], RosterPositionSummary, Dict[str, Any]]:
            # Preserve canonical already-pseudonymised events directly
            sub_ds = BookingDataset(
                source_name=label,
                as_of=sub_as_of,
                events=evs,
                audit=DatasetEvidenceAudit(
                    source_dataset=label,
                    total_raw_rows=len(evs),
                    retained_rows=len(evs),
                    excluded_rows=0,
                    excluded_reasons={},
                    coattendance_evidence=current_dataset.audit.coattendance_evidence,
                    intent_evidence=current_dataset.audit.intent_evidence,
                    booking_timestamps_reliable=current_dataset.audit.booking_timestamps_reliable,
                    cancellation_status_reliable=current_dataset.audit.cancellation_status_reliable,
                    attendance_verified=current_dataset.audit.attendance_verified,
                    instructor_ids_available=current_dataset.audit.instructor_ids_available,
                    capacity_available=current_dataset.audit.capacity_available,
                    financial_ledger_available=current_dataset.audit.financial_ledger_available,
                    provenance_available=current_dataset.audit.provenance_available,
                ),
                future_booked_members=current_dataset.future_booked_members if sub_as_of == current_dataset.as_of else set(),
                future_booking_counts=current_dataset.future_booking_counts if sub_as_of == current_dataset.as_of else {},
            )
            st_map, g = MemberStateEngine.compute(sub_ds)
            summ = project_roster_positions(st_map)
            return sub_ds, st_map, summ, g

        period_a_label = f"{min_dt.date().isoformat()}..{split_dt.date().isoformat()}"
        period_b_label = f"{(split_dt + timedelta(days=1)).date().isoformat()}..{max_dt.date().isoformat()}"
        ds_a, st_a, sum_a, g_a = _build_sub(evs_a, period_a_label, split_dt)
        ds_b, st_b, sum_b, g_b = _build_sub(evs_b, period_b_label, current_dataset.as_of)

        snap_a = _snapshot_metrics(ds_a, st_a, sum_a, g_a, default_capacity=default_capacity)
        snap_b = _snapshot_metrics(ds_b, st_b, sum_b, g_b, default_capacity=default_capacity)

    metric_keys = [
        "avg_occupied_per_session",
        "avg_utilisation_pct",
        "visit_1_to_2_progression_pct",
        "single_visit_dropoff_pct",
        "socially_embedded_share_pct",
        "emerging_plus_embedded_share_pct",
        "at_risk_anchor_count",
        "attendance_drift_count",
        "third_party_visits_share_pct",
        "third_party_to_direct_conversion_pct",
        "top_host_exclusive_dependency_pct",
    ]
    deltas: Dict[str, Any] = {}
    for k in metric_keys:
        va = snap_a.get(k)
        vb = snap_b.get(k)
        if isinstance(va, (int, float)) and isinstance(vb, (int, float)):
            diff = round(vb - va, 2)
            deltas[k] = {
                "period_a": va,
                "period_b": vb,
                "delta": diff,
                "direction": "up" if diff > 0 else ("down" if diff < 0 else "flat"),
            }

    return {
        "comparison_mode": mode,
        "period_a_label": period_a_label,
        "period_b_label": period_b_label,
        "period_a": snap_a,
        "period_b": snap_b,
        "deltas": deltas,
        "epistemic_guard": (
            "Descriptive before-vs-after progress comparison only—NOT verified causal attribution. "
            "Seasonality, promotions, or timetable changes can move period deltas; use `size_causal_pilot` "
            "and a controlled holdout arm to verify causal lift."
        ),
    }
