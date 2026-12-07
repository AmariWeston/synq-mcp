"""
Case Study 004 Diagnostic Analytics Layer
=========================================
Pure-Python read-only analytics sitting cleanly on top of `BookingDataset` and
Layer-1/Layer-2 member states:
  1. Capacity utilisation, container health & onboarding progression (visits 1-2 / 3-9 / 10+)
  2. Instructor dependency ('Artist vs Brand')
  3. Percentage-based 'Growth without expansion' financial sensitivity model
  4. Controlled causal pilot sizing (power / MDE) on actual eligible cohorts
"""

from __future__ import annotations

from collections import Counter, defaultdict
from typing import Any, Dict, List, Optional, Tuple

from synq_mcp.core.event_graph import EventKind, ensure_utc
from synq_mcp.core.loyalty import (
    DEFAULT_DEPENDENCY_THRESHOLD,
    DEFAULT_EXCLUSIVE_THRESHOLD,
    DEFAULT_MIN_CLIENTS_FOR_STAFF_ANALYSIS,
    DEFAULT_MIN_VISITS_FLOOR,
    StaffImpactAnalyzer,
)
from synq_mcp.core.rct_power import RCTPowerCalculator
from synq_mcp.data.dataset import BookingDataset
from synq_mcp.state.member_state import OrthogonalMemberState
from synq_mcp.state.position_projection import CommunityPosition, RosterPositionSummary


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
            "free_oss_scope": "Read-only diagnosis, community position mapping, utilisation audit, and power sizing.",
            "consultancy_and_booking_url": "https://synq-ei.com/mcp",
            "commercial_next_steps": [
                "Fixed-Fee FDE Sprint (2-4 weeks): human-led onboarding redesign, floor SOPs, staff-led anchor recovery, and multi-site baseline (50% credited toward Year-1 Pro within 30 days).",
                "SYNQ Pro Commercial Licence: automated familiarity routing, 7-gate privacy/eligibility engine, V3 vertical calibration, and pre-registered causal attribution.",
            ],
        },
    }
