"""
Instructor Loyalty Primitives & Staff Dependency Analysis
=========================================================
Separates two distinct statistical concerns:
  1. CLASSIFICATION (raw exclusivity ratio + minimum visit floor, NEVER shrunk)
     — used for key-person dependency risk so thin-sample concentration isn't hidden.
  2. STRENGTH (Beta-Binomial posterior mean)
     — used for edge weighting and ranking so 1/1 bonds don't read as rock-solid.

All thresholds are configurable policy defaults, not immutable universal truths.
"""

from __future__ import annotations

from typing import Any, Dict, List

DEFAULT_EXCLUSIVE_THRESHOLD: float = 0.75
DEFAULT_DEPENDENCY_THRESHOLD: float = 0.20
DEFAULT_DEVOTEE_THRESHOLD: float = 0.60
DEFAULT_MIN_VISITS_FLOOR: int = 3
DEFAULT_MIN_CLIENTS_FOR_STAFF_ANALYSIS: int = 5
DEFAULT_BOND_PRIOR_MEAN: float = 0.30
DEFAULT_BOND_PRIOR_WEIGHT: float = 3.0
_STRENGTH_PRECISION: int = 4


def exclusivity_ratio(target_visits: int, total_visits: int) -> float:
    """Raw exclusivity ratio in [0, 1]. Returns 0.0 for zero visits."""
    if total_visits <= 0:
        return 0.0
    return min(target_visits, total_visits) / float(total_visits)


def calculate_bond_score(
    interactions_with_staff: int,
    total_interactions: int,
    prior_mean: float = DEFAULT_BOND_PRIOR_MEAN,
    prior_weight: float = DEFAULT_BOND_PRIOR_WEIGHT,
) -> float:
    """Beta-Binomial posterior mean for bond strength (ranking/weighting only)."""
    if interactions_with_staff < 0 or total_interactions < 0:
        raise ValueError("visit counts must be non-negative")
    if not (0.0 <= prior_mean <= 1.0) or prior_weight <= 0.0:
        raise ValueError("prior_mean must be in [0, 1] and prior_weight > 0")
    target = min(interactions_with_staff, total_interactions)
    alpha = prior_mean * prior_weight
    return round((target + alpha) / (total_interactions + prior_weight), _STRENGTH_PRECISION)


def is_exclusive_loyalist(
    target_visits: int,
    total_visits: int,
    min_visits: int = DEFAULT_MIN_VISITS_FLOOR,
    threshold: float = DEFAULT_EXCLUSIVE_THRESHOLD,
) -> bool:
    """Raw ratio + minimum visit floor (never shrunk)."""
    if total_visits < min_visits:
        return False
    return exclusivity_ratio(target_visits, total_visits) >= threshold


def is_devotee_link(
    target_visits: int,
    total_visits: int,
    min_visits: int = DEFAULT_MIN_VISITS_FLOOR,
    threshold: float = DEFAULT_DEVOTEE_THRESHOLD,
) -> bool:
    """Softer raw-ratio + visit-floor gate for member->instructor links."""
    if total_visits < min_visits:
        return False
    return exclusivity_ratio(target_visits, total_visits) >= threshold


def is_dependency_risk(
    loyalist_count: int,
    total_clients: int,
    threshold: float = DEFAULT_DEPENDENCY_THRESHOLD,
) -> bool:
    """True when an instructor's share of exclusive loyalists meets or exceeds threshold."""
    if total_clients <= 0:
        return False
    return (loyalist_count / float(total_clients)) >= threshold


def evaluate_redundancy_risk(
    has_instructor_bond: bool,
    has_community_bond: bool,
    has_brand_bond: bool,
) -> str:
    """Classify member attachment redundancy across instructor, community, and brand layers."""
    layers = sum([has_instructor_bond, has_community_bond, has_brand_bond])
    if layers >= 2:
        return "resilient"
    if layers == 1:
        return "fragile_instructor_only" if has_instructor_bond else "single_layer_stable"
    return "unanchored"


class StaffImpactAnalyzer:
    """Analyzes instructor-level key-person dependency ('Artist vs Brand') and churn variance."""

    def analyze_impact(
        self,
        members: List[Dict[str, Any]],
        *,
        exclusive_threshold: float = DEFAULT_EXCLUSIVE_THRESHOLD,
        dependency_threshold: float = DEFAULT_DEPENDENCY_THRESHOLD,
        min_visits_floor: int = DEFAULT_MIN_VISITS_FLOOR,
        min_clients_for_analysis: int = DEFAULT_MIN_CLIENTS_FOR_STAFF_ANALYSIS,
        churn_deviation_threshold: float = 0.15,
    ) -> Dict[str, Any]:
        """
        Input: List of member dicts with:
          - status: 'active' | 'churned' (or 'dormant')
          - interactions: List[str] of instructor_ids attended
        """
        total_members = len(members)
        if total_members == 0:
            return {"status": "insufficient_data", "total_analyzed": 0, "flagged_staff": [], "dependency_risks": []}

        total_churned = sum(1 for m in members if str(m.get("status", "")).lower() in {"churned", "dormant"})
        baseline_churn_rate = total_churned / float(total_members)

        staff_stats: Dict[str, Dict[str, int]] = {}
        for m in members:
            interactions = [str(s) for s in (m.get("interactions") or []) if s]
            if not interactions:
                continue

            counts: Dict[str, int] = {}
            for s in interactions:
                counts[s] = counts.get(s, 0) + 1
            main_staff = max(counts, key=lambda k: (counts[k], k))
            total_ints = len(interactions)
            main_count = counts[main_staff]

            loyalist = is_exclusive_loyalist(
                main_count, total_ints, min_visits=min_visits_floor, threshold=exclusive_threshold
            )
            is_churned = str(m.get("status", "")).lower() in {"churned", "dormant"}

            for staff_id in set(interactions):
                st = staff_stats.setdefault(staff_id, {"total": 0, "churned": 0, "loyalists": 0})
                st["total"] += 1
                if is_churned:
                    st["churned"] += 1
                if staff_id == main_staff and loyalist:
                    st["loyalists"] += 1

        flagged_churn: List[Dict[str, Any]] = []
        flagged_dependency: List[Dict[str, Any]] = []
        all_staff_summary: List[Dict[str, Any]] = []

        for staff_id, stats in sorted(staff_stats.items()):
            if stats["total"] < min_clients_for_analysis:
                continue
            churn_rate = stats["churned"] / float(stats["total"])
            deviation = churn_rate - baseline_churn_rate
            dependency_rate = stats["loyalists"] / float(stats["total"])

            row = {
                "staff_id": staff_id,
                "unique_clients": stats["total"],
                "exclusive_loyalists": stats["loyalists"],
                "dependency_rate": round(dependency_rate, 4),
                "churn_rate": round(churn_rate, 4),
                "churn_deviation": round(deviation, 4),
            }
            all_staff_summary.append(row)

            if deviation >= churn_deviation_threshold:
                flagged_churn.append({**row, "risk_type": "churn_variance_risk"})
            if is_dependency_risk(stats["loyalists"], stats["total"], threshold=dependency_threshold):
                flagged_dependency.append({**row, "risk_type": "key_person_dependency_risk"})

        flagged_dependency.sort(key=lambda r: (-r["dependency_rate"], -r["exclusive_loyalists"], r["staff_id"]))
        flagged_churn.sort(key=lambda r: (-r["churn_deviation"], r["staff_id"]))

        return {
            "status": "ok",
            "baseline_churn_rate": round(baseline_churn_rate, 4),
            "total_analyzed": total_members,
            "parameters": {
                "exclusive_threshold": exclusive_threshold,
                "dependency_threshold": dependency_threshold,
                "min_visits_floor": min_visits_floor,
                "min_clients_for_analysis": min_clients_for_analysis,
            },
            "dependency_risks": flagged_dependency,
            "flagged_churn_variance": flagged_churn,
            "all_eligible_staff": all_staff_summary,
        }
