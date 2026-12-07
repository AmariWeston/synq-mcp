"""
Universal Graph Engine (Open-Source Core)
=========================================
Cross-industry co-attendance graph engine for studios, gyms, private clubs,
golf, padel, hospitality, and community venues.

Features:
  - Exponentially decayed co-attendance weights (default 30d half-life)
  - Size-adjusted pair weights (decay / max(1, N_eff - 1)) with explicit guard
    prohibiting summing size-adjusted peer weights into individual scores
  - Analytical timetable-stratum-preserving bipartite null expectation & excess
  - Cadence-aware 4-state edge lifecycle (CONTACT, PROTO_DYAD, ACTIVE_TIE, LATENT_TIE)
  - Population completeness (isolated solo members preserved in denominator)
  - Optional duck-typed `context_policy` hook for calibrated multi-vertical extensions
"""

from __future__ import annotations

import logging
import math
from collections import Counter, defaultdict
from datetime import datetime, timezone
from enum import Enum
from typing import Any, Callable, Dict, Iterable, List, Optional, Sequence, Set, Tuple

from .event_graph import EvidenceClassification, classify_event_evidence, ensure_utc
from .structural_network import compute_structural_network_intelligence

logger = logging.getLogger("synq_mcp.graph_engine")

GRAPH_SCHEMA_VERSION = "2.1.0-oss"
SMALL_GROUP_SIZE_BASELINE = 6.0  # N_ref = 6 -> prior = 3.0 / (6 - 1) = 0.60

DEFAULT_GRAPH_PARAMS: Dict[str, Any] = {
    "min_co_occurrences": 3,
    "half_life_days": 30.0,
    "active_tie_min_strength": 0.25,
    "active_tie_window_days": 45.0,
    "active_tie_max_cadence_multiplier": 3.0,
    "reconnection_hiatus_multiplier": 3.0,
    "reconnection_min_gap_days": 21.0,
}


def _fast_median(vals: Sequence[float]) -> Optional[float]:
    n = len(vals)
    if n == 0:
        return None
    if n == 1:
        return float(vals[0])
    s = sorted(vals)
    mid = n >> 1
    if n & 1:
        return float(s[mid])
    return 0.5 * (s[mid - 1] + s[mid])


def _fast_mean_std(vals: Sequence[float]) -> Tuple[float, float]:
    n = len(vals)
    if n == 0:
        return 0.0, 0.0
    mean = sum(vals) / n
    if n < 2:
        return mean, 0.0
    var = sum((x - mean) * (x - mean) for x in vals) / (n - 1)
    return mean, math.sqrt(var)


class EdgeLifecycleState(str, Enum):
    """Formal 4-state operational lifecycle for member-to-member edges."""
    CONTACT = "CONTACT"
    PROTO_DYAD = "PROTO_DYAD"
    ACTIVE_TIE = "ACTIVE_TIE"
    LATENT_TIE = "LATENT_TIE"


class LifecycleReason(str, Enum):
    """Explicit recurrence-aware lifecycle classification reasons."""
    FIRST_ENCOUNTER = "first_encounter"
    REPEATED_UNESTABLISHED = "repeated_unestablished"
    ACTIVE_RECURRING = "active_recurring"
    MISSED_EXPECTED_RECURRENCE = "missed_expected_recurrence"
    UNOBSERVED_HISTORICAL_FAMILIARITY = "unobserved_historical_familiarity"
    RENEWED_RECURRING_EXPOSURE = "renewed_recurring_exposure"


class UniversalGraphEngine:
    """Pure-Python co-attendance graph builder with zero database dependencies."""

    @staticmethod
    def _utc(dt: Optional[datetime]) -> Optional[datetime]:
        return ensure_utc(dt)

    @staticmethod
    def _decay_weight(now: Optional[datetime], dt: Optional[datetime], half_life_days: float) -> float:
        if now is None or dt is None or half_life_days <= 0:
            return 1.0
        delta_days = max(0.0, (now - dt).total_seconds() / 86400.0)
        return math.exp(-math.log(2.0) * (delta_days / float(half_life_days)))

    @staticmethod
    def _strength(decayed_weight: float) -> float:
        w = max(0.0, float(decayed_weight))
        return min(1.0, round(w / (3.0 + w), 4))

    @staticmethod
    def _size_adjusted_strength(size_adjusted_decayed_weight: float) -> float:
        w = max(0.0, float(size_adjusted_decayed_weight))
        prior = 3.0 / max(1.0, SMALL_GROUP_SIZE_BASELINE - 1.0)
        return min(1.0, round(w / (prior + w), 4))

    @staticmethod
    def _slot_key(ev: Dict[str, Any], dt: Optional[datetime]) -> str:
        if ev.get("slot_key"):
            return str(ev["slot_key"])
        vid = str(ev.get("venue_id") or ev.get("location_id") or "default_venue")
        if dt is None:
            return f"{vid}|unknown"
        return f"{vid}|{dt.weekday()}|{dt.strftime('%H:%M')}"

    @staticmethod
    def _dominant_evidence(ev_values: Iterable[str]) -> str:
        order = {
            EvidenceClassification.VERIFIED_ATTENDED.value: 3,
            EvidenceClassification.RECORDED_BOOKING.value: 2,
            EvidenceClassification.MODELLED_EXPOSURE.value: 1,
            EvidenceClassification.INSUFFICIENT_EVIDENCE.value: 0,
        }
        best = EvidenceClassification.INSUFFICIENT_EVIDENCE.value
        best_score = -1
        for val in ev_values:
            sc = order.get(val, 0)
            if sc > best_score:
                best_score = sc
                best = val
        return best

    @staticmethod
    def _compute_expected_null(
        n1: str,
        n2: str,
        shared_strata: Set[Tuple[str, str, str]],
        shared_venues: Set[str],
        stratum_sessions: Dict[Tuple[str, str, str], Set[str]],
        member_stratum_visits: Dict[Tuple[str, str, str, str], int],
        venue_sessions: Dict[str, Set[str]],
        member_venue_visits: Dict[Tuple[str, str], int],
    ) -> Tuple[float, float]:
        """Exact analytical Chung-Lu / hypergeometric expectation inside timetable strata & venue."""
        e_timetable = 0.0
        for sk in shared_strata:
            m_s = max(1, len(stratum_sessions.get(sk, ())))
            k1 = member_stratum_visits.get((n1, *sk), 0)
            k2 = member_stratum_visits.get((n2, *sk), 0)
            e_timetable += (k1 * k2) / float(m_s)

        e_global = 0.0
        for vid in shared_venues:
            m_v = max(1, len(venue_sessions.get(vid, ())))
            k1 = member_venue_visits.get((n1, vid), 0)
            k2 = member_venue_visits.get((n2, vid), 0)
            e_global += (k1 * k2) / float(m_v)
        return round(e_timetable, 4), round(e_global, 4)

    @staticmethod
    def build_co_occurrence_graph(
        events: List[Dict[str, Any]],
        *,
        entity_col: str = "principal_id",
        container_col: str = "session_id",
        min_co_occurrences: int = DEFAULT_GRAPH_PARAMS["min_co_occurrences"],
        half_life_days: float = DEFAULT_GRAPH_PARAMS["half_life_days"],
        active_tie_min_strength: float = DEFAULT_GRAPH_PARAMS["active_tie_min_strength"],
        active_tie_window_days: float = DEFAULT_GRAPH_PARAMS["active_tie_window_days"],
        active_tie_max_cadence_multiplier: float = DEFAULT_GRAPH_PARAMS["active_tie_max_cadence_multiplier"],
        enforce_cadence_rupture: bool = True,
        use_size_adjusted_weights: bool = False,
        as_of: Optional[datetime] = None,
        include_all_lifecycle_edges: bool = False,
        compute_structural_metrics: bool = True,
        context_policy: Optional[Any] = None,
    ) -> Dict[str, Any]:
        """
        Build a co-attendance graph from canonical event dicts.

        Strict zero-lookahead: when `as_of` is supplied, events with `parsed_dt >= as_of`
        are excluded before container aggregation.
        """
        cutoff = ensure_utc(as_of) if as_of is not None else None
        containers: Dict[str, Dict[str, Any]] = {}
        all_nodes: Set[str] = set()
        node_ctx: Dict[str, Dict[str, Counter]] = defaultdict(
            lambda: {
                "slot_counts": Counter(),
                "instructor_counts": Counter(),
                "discipline_counts": Counter(),
                "venue_counts": Counter(),
            }
        )
        max_seen_dt: Optional[datetime] = None

        for ev in events:
            if ev.get("is_excluded"):
                continue
            ek = str(ev.get("event_kind") or "attendance").lower()
            if ek == "cancellation":
                continue
            st = str(ev.get("status") or "").lower()
            if any(bad in st for bad in ("cancel", "no_show", "noshow", "no-show", "absent")):
                continue

            ent = ev.get(entity_col) or ev.get("member_id")
            cid = ev.get(container_col) or ev.get("container_id")
            if not ent or not cid:
                continue
            ent_s = str(ent)
            cid_s = str(cid)

            dt = ensure_utc(ev.get("parsed_dt") or ev.get("session_start") or ev.get("start_time") or ev.get("timestamp"))
            if cutoff is not None:
                if dt is None or dt >= cutoff:
                    continue
            if dt is not None and (max_seen_dt is None or dt > max_seen_dt):
                max_seen_dt = dt

            all_nodes.add(ent_s)
            vid = str(ev.get("venue_id") or ev.get("location_id") or "default_venue")
            disc = str(ev.get("discipline") or ev.get("class_type") or "default")
            inst = ev.get("instructor_id")
            slot_k = UniversalGraphEngine._slot_key(ev, dt)
            ev_class = classify_event_evidence(
                status=ev.get("status"),
                attended_flag=ev.get("attended_flag"),
                explicit_classification=ev.get("evidence_classification"),
            )

            nc = node_ctx[ent_s]
            nc["slot_counts"][slot_k] += 1
            if inst:
                nc["instructor_counts"][str(inst)] += 1
            nc["discipline_counts"][disc] += 1
            nc["venue_counts"][vid] += 1

            rec = containers.get(cid_s)
            if rec is None:
                rec = {
                    "container_id": cid_s,
                    "members": set(),
                    "dts": [],
                    "venue_id": vid,
                    "discipline": disc,
                    "instructor_id": str(inst) if inst else None,
                    "slot_key": slot_k,
                    "capacity_limit": ev.get("capacity_limit"),
                    "ev_classes": [],
                }
                containers[cid_s] = rec
            rec["members"].add(ent_s)
            if dt is not None:
                rec["dts"].append(dt)
            if not rec["instructor_id"] and inst:
                rec["instructor_id"] = str(inst)
            if rec["capacity_limit"] is None and ev.get("capacity_limit") is not None:
                rec["capacity_limit"] = ev.get("capacity_limit")
            rec["ev_classes"].append(ev_class)

        now = cutoff or max_seen_dt

        # Bipartite null marginals & container preparation
        stratum_sessions: Dict[Tuple[str, str, str], Set[str]] = defaultdict(set)
        member_stratum_visits: Dict[Tuple[str, str, str, str], int] = defaultdict(int)
        venue_sessions: Dict[str, Set[str]] = defaultdict(set)
        member_venue_visits: Dict[Tuple[str, str], int] = defaultdict(int)
        session_rosters: Dict[str, Set[str]] = {}

        pair_acc: Dict[Tuple[str, str], Dict[str, Any]] = {}

        for cid_s, rec in containers.items():
            members_sorted = sorted(rec["members"])
            session_rosters[cid_s] = set(members_sorted)
            c_dt = min(rec["dts"]) if rec["dts"] else None
            eff_size = max(1, len(members_sorted))
            vid = rec["venue_id"]
            disc = rec["discipline"]
            slot_k = rec["slot_key"]
            stratum = (vid, disc, slot_k)
            dom_ev = UniversalGraphEngine._dominant_evidence(rec["ev_classes"])

            stratum_sessions[stratum].add(cid_s)
            venue_sessions[vid].add(cid_s)
            for m in members_sorted:
                member_stratum_visits[(m, *stratum)] += 1
                member_venue_visits[(m, vid)] += 1

            if eff_size < 2:
                continue

            # Optional commercial V3 policy plugin hook (duck-typed; no private import)
            c_hl = half_life_days
            resolved_ctx = None
            if context_policy is not None and hasattr(context_policy, "resolve_container"):
                resolved_ctx = context_policy.resolve_container(rec, eff_size)
                c_hl = getattr(resolved_ctx, "half_life_days", half_life_days)

            w = UniversalGraphEngine._decay_weight(now, c_dt, c_hl)
            denom = max(1.0, float(eff_size - 1))

            for i in range(eff_size):
                n1 = members_sorted[i]
                for j in range(i + 1, eff_size):
                    n2 = members_sorted[j]
                    pk = (n1, n2)
                    pa = pair_acc.get(pk)
                    if pa is None:
                        pa = {
                            "count": 0,
                            "decayed_w": 0.0,
                            "size_adj_w": 0.0,
                            "dts": [],
                            "dt_sizes": [],
                            "session_sizes": [],
                            "shared_sessions": set(),
                            "shared_slots": set(),
                            "shared_instructors": set(),
                            "shared_disciplines": set(),
                            "shared_venues": set(),
                            "shared_strata": set(),
                            "evidence_counts": Counter(),
                            "dominant_half_life": c_hl,
                            "dominant_ctx": resolved_ctx,
                        }
                        pair_acc[pk] = pa

                    pa["count"] += 1
                    pa["decayed_w"] += w
                    pa["size_adj_w"] += w / denom
                    pa["session_sizes"].append(eff_size)
                    pa["shared_sessions"].add(cid_s)
                    pa["shared_slots"].add(slot_k)
                    if rec["instructor_id"]:
                        pa["shared_instructors"].add(rec["instructor_id"])
                    pa["shared_disciplines"].add(disc)
                    pa["shared_venues"].add(vid)
                    pa["shared_strata"].add(stratum)
                    pa["evidence_counts"][dom_ev] += 1
                    if c_dt is not None:
                        pa["dts"].append(c_dt)
                        pa["dt_sizes"].append((c_dt, eff_size))

        adjacency: Dict[str, Dict[str, float]] = defaultdict(dict)
        active_adjacency: Dict[str, Dict[str, float]] = defaultdict(dict)
        valid_edges: List[Dict[str, Any]] = []
        all_edges: List[Dict[str, Any]] = []
        contacts: List[Dict[str, Any]] = []
        proto_dyads: List[Dict[str, Any]] = []
        active_ties: List[Dict[str, Any]] = []
        latent_ties: List[Dict[str, Any]] = []

        for (n1, n2), acc in sorted(pair_acc.items()):
            count = acc["count"]
            decayed_w = acc["decayed_w"]
            size_adj_w = acc["size_adj_w"]
            strength = UniversalGraphEngine._strength(decayed_w)
            size_adj_strength = UniversalGraphEngine._size_adjusted_strength(size_adj_w)

            dt_size_pairs = sorted(acc["dt_sizes"], key=lambda p: p[0])
            dts = [p[0] for p in dt_size_pairs]
            first_co = dts[0] if dts else None
            last_co = dts[-1] if dts else None
            days_since_last = max(0.0, (now - last_co).total_seconds() / 86400.0) if (now and last_co) else None
            distinct_dates = len({d.date() for d in dts}) if dts else 0
            distinct_weeks = len({(d.isocalendar()[0], d.isocalendar()[1]) for d in dts}) if dts else 0

            intervals = [
                max(0.0, (dts[k + 1] - dts[k]).total_seconds() / 86400.0)
                for k in range(len(dts) - 1)
            ]
            median_interval = _fast_median(intervals) if intervals else None
            cadence_rupture_ratio = (
                round(days_since_last / median_interval, 2)
                if (median_interval and median_interval > 0 and days_since_last is not None)
                else None
            )

            recurrence_regularity = None
            if len(intervals) >= 2:
                mean_iv, std_iv = _fast_mean_std(intervals)
                if mean_iv > 0:
                    recurrence_regularity = round(1.0 / (1.0 + (std_iv / mean_iv)), 4)

            # Historical peak strength (evaluated at last_co with properly paired session sizes!)
            peak_hl = acc.get("dominant_half_life") or half_life_days
            historical_peak_strength = 0.0
            if dt_size_pairs and last_co is not None:
                peak_w = 0.0
                for dt_val, sess_size in dt_size_pairs:
                    w_at_last = UniversalGraphEngine._decay_weight(last_co, dt_val, peak_hl)
                    if use_size_adjusted_weights:
                        peak_w += w_at_last / max(1.0, float(sess_size) - 1.0)
                    else:
                        peak_w += w_at_last
                historical_peak_strength = (
                    UniversalGraphEngine._size_adjusted_strength(peak_w)
                    if use_size_adjusted_weights
                    else UniversalGraphEngine._strength(peak_w)
                )
            else:
                historical_peak_strength = size_adj_strength if use_size_adjusted_weights else strength

            # Reconnection check
            hiatus_mult = DEFAULT_GRAPH_PARAMS["reconnection_hiatus_multiplier"]
            hiatus_min = DEFAULT_GRAPH_PARAMS["reconnection_min_gap_days"]
            reconnected = False
            if len(intervals) >= 2 and (days_since_last is None or days_since_last <= active_tie_window_days):
                for k in range(1, len(intervals)):
                    gap_k = intervals[k]
                    if gap_k < hiatus_min:
                        continue
                    prior_med = _fast_median(intervals[:k]) or 0.0
                    if gap_k >= max(hiatus_min, hiatus_mult * prior_med):
                        age_of_resume = (now - dts[k + 1]).total_seconds() / 86400.0 if now else 0.0
                        if age_of_resume <= active_tie_window_days:
                            reconnected = True
                            break

            eff_strength = size_adj_strength if use_size_adjusted_weights else strength
            window_fresh = days_since_last is None or days_since_last <= active_tie_window_days
            cadence_ruptured = bool(
                enforce_cadence_rupture
                and cadence_rupture_ratio is not None
                and median_interval is not None
                and median_interval >= 1.0
                and cadence_rupture_ratio > active_tie_max_cadence_multiplier
            )

            if count == 1 and min_co_occurrences > 1:
                state = EdgeLifecycleState.CONTACT.value
                reason = LifecycleReason.FIRST_ENCOUNTER.value
            elif count < min_co_occurrences:
                state = EdgeLifecycleState.PROTO_DYAD.value
                reason = LifecycleReason.REPEATED_UNESTABLISHED.value
            elif eff_strength < active_tie_min_strength:
                if historical_peak_strength >= active_tie_min_strength:
                    state = EdgeLifecycleState.LATENT_TIE.value
                    reason = LifecycleReason.UNOBSERVED_HISTORICAL_FAMILIARITY.value
                else:
                    state = EdgeLifecycleState.PROTO_DYAD.value
                    reason = LifecycleReason.REPEATED_UNESTABLISHED.value
            elif cadence_ruptured:
                state = EdgeLifecycleState.LATENT_TIE.value
                reason = LifecycleReason.MISSED_EXPECTED_RECURRENCE.value
            elif not window_fresh:
                state = EdgeLifecycleState.LATENT_TIE.value
                reason = LifecycleReason.UNOBSERVED_HISTORICAL_FAMILIARITY.value
            else:
                state = EdgeLifecycleState.ACTIVE_TIE.value
                reason = (
                    LifecycleReason.RENEWED_RECURRING_EXPOSURE.value
                    if reconnected
                    else LifecycleReason.ACTIVE_RECURRING.value
                )

            e_timetable, e_global = UniversalGraphEngine._compute_expected_null(
                n1,
                n2,
                acc["shared_strata"],
                acc["shared_venues"],
                stratum_sessions,
                member_stratum_visits,
                venue_sessions,
                member_venue_visits,
            )

            edge_rec = {
                "source": n1,
                "target": n2,
                "pair_coattendance_count": count,
                "distinct_dates": distinct_dates,
                "distinct_weeks": distinct_weeks,
                "first_coattendance_dt": first_co.isoformat() if first_co else None,
                "last_coattendance_dt": last_co.isoformat() if last_co else None,
                "days_since_last_coattendance": round(days_since_last, 1) if days_since_last is not None else None,
                "median_pair_interval_days": round(median_interval, 1) if median_interval is not None else None,
                "cadence_rupture_ratio": cadence_rupture_ratio,
                "recurrence_regularity": recurrence_regularity,
                "reconnected": reconnected,
                "decayed_weight": round(decayed_w, 4),
                "strength": strength,
                "size_adjusted_decayed_weight": round(size_adj_w, 6),
                "size_adjusted_strength": size_adj_strength,
                "historical_peak_strength": historical_peak_strength,
                "expected_co_attendance": e_timetable,
                "expected_co_attendance_global": e_global,
                "excess_co_attendance": round(count - e_timetable, 4),
                "mean_shared_session_size": round(sum(acc["session_sizes"]) / len(acc["session_sizes"]), 2),
                "shared_session_ids": sorted(acc["shared_sessions"]),
                "shared_slot_keys": sorted(acc["shared_slots"]),
                "shared_instructor_ids": sorted(acc["shared_instructors"]),
                "shared_disciplines": sorted(acc["shared_disciplines"]),
                "shared_venues": sorted(acc["shared_venues"]),
                "evidence_classification": UniversalGraphEngine._dominant_evidence(acc["evidence_counts"].keys()),
                "lifecycle_state": state,
                "lifecycle_reason": reason,
            }

            all_edges.append(edge_rec)
            if state == EdgeLifecycleState.CONTACT.value:
                contacts.append(edge_rec)
            elif state == EdgeLifecycleState.PROTO_DYAD.value:
                proto_dyads.append(edge_rec)
            elif state == EdgeLifecycleState.ACTIVE_TIE.value:
                active_ties.append(edge_rec)
                active_adjacency[n1][n2] = eff_strength
                active_adjacency[n2][n1] = eff_strength
            elif state == EdgeLifecycleState.LATENT_TIE.value:
                latent_ties.append(edge_rec)

            if include_all_lifecycle_edges or count >= min_co_occurrences:
                valid_edges.append(edge_rec)
                adjacency[n1][n2] = eff_strength
                adjacency[n2][n1] = eff_strength

        structural = None
        if compute_structural_metrics:
            structural = compute_structural_network_intelligence(
                active_adjacency,
                all_nodes,
                edges=active_ties,
                node_contexts=node_ctx,
                session_rosters=session_rosters,
                projection_name="established_active_weighted",
            )

        return {
            "schema_version": GRAPH_SCHEMA_VERSION,
            "as_of": now.isoformat() if now else None,
            "population_nodes": sorted(all_nodes),
            "population_size": len(all_nodes),
            "containers_count": len(containers),
            "session_rosters": session_rosters,
            "adjacency": dict(adjacency),
            "active_adjacency": dict(active_adjacency),
            "edges": valid_edges,
            "all_edges": all_edges,
            "contacts": contacts,
            "proto_dyads": proto_dyads,
            "active_ties": active_ties,
            "latent_ties": latent_ties,
            "structural_network": structural,
            "prohibited_aggregates": [
                "sum(size_adjusted_decayed_weight)",
                "sum(size_adjusted_strength)_co>=1",
            ],
        }
