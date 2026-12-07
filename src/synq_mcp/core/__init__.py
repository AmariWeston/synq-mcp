"""Pure-Python diagnostic core for synq-mcp (zero cloud or database dependencies)."""

from .event_graph import (
    CanonicalEvent,
    DatasetEvidenceAudit,
    EventKind,
    EvidenceClassification,
    UniversalEventGraph,
    classify_event_evidence,
    detect_backfilled_timestamps,
    ensure_utc,
    is_pseudo_or_staff_member,
)
from .structural_network import (
    compute_burt_constraint_map,
    compute_hhi,
    compute_structural_network_intelligence,
    detect_communities_label_propagation,
)
from .loyalty import (
    DEFAULT_DEPENDENCY_THRESHOLD,
    DEFAULT_DEVOTEE_THRESHOLD,
    DEFAULT_EXCLUSIVE_THRESHOLD,
    DEFAULT_MIN_CLIENTS_FOR_STAFF_ANALYSIS,
    DEFAULT_MIN_VISITS_FLOOR,
    StaffImpactAnalyzer,
    calculate_bond_score,
    evaluate_redundancy_risk,
    exclusivity_ratio,
    is_dependency_risk,
    is_devotee_link,
    is_exclusive_loyalist,
)
from .rct_power import RCTPowerCalculator
from .graph_engine import (
    DEFAULT_GRAPH_PARAMS,
    EdgeLifecycleState,
    LifecycleReason,
    UniversalGraphEngine,
)

__all__ = [
    "CanonicalEvent",
    "DatasetEvidenceAudit",
    "EventKind",
    "EvidenceClassification",
    "UniversalEventGraph",
    "classify_event_evidence",
    "detect_backfilled_timestamps",
    "ensure_utc",
    "is_pseudo_or_staff_member",
    "compute_burt_constraint_map",
    "compute_hhi",
    "compute_structural_network_intelligence",
    "detect_communities_label_propagation",
    "DEFAULT_DEPENDENCY_THRESHOLD",
    "DEFAULT_DEVOTEE_THRESHOLD",
    "DEFAULT_EXCLUSIVE_THRESHOLD",
    "DEFAULT_MIN_CLIENTS_FOR_STAFF_ANALYSIS",
    "DEFAULT_MIN_VISITS_FLOOR",
    "StaffImpactAnalyzer",
    "calculate_bond_score",
    "evaluate_redundancy_risk",
    "exclusivity_ratio",
    "is_dependency_risk",
    "is_devotee_link",
    "is_exclusive_loyalist",
    "RCTPowerCalculator",
]
