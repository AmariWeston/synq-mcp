"""
Structural Network Intelligence
===============================
Validated, falsifiable structural measures over explicitly specified graph projections:
  - Relationship concentration (dyad weight, instructor, slot, community HHI)
  - Validated Ronald Burt structural constraint C_i
  - Cross-community bridging (structural component & community spanning)
  - Local closure adjusted for single-session class-roster artifacts
  - Rolling group composition stability (Jaccard peer persistence)

Interpretation Guard:
  These metrics describe observable co-attendance topology only. They must not be
  interpreted as psychological belonging, clique fragility, or social value.
"""

from __future__ import annotations

from collections import Counter, defaultdict
from typing import Any, Dict, Iterable, List, Optional, Sequence, Set, Tuple


def compute_hhi(counts_or_weights: Iterable[float]) -> float:
    """Herfindahl-Hirschman Index in [0, 1]; returns 1.0 when empty or concentrated in 1 bin."""
    vals = [float(v) for v in counts_or_weights if v and v > 0]
    total = sum(vals)
    if total <= 0:
        return 1.0
    return round(sum((v / total) ** 2 for v in vals), 4)


def compute_burt_constraint_map(
    adjacency: Dict[str, Dict[str, float]],
    nodes: Optional[Iterable[str]] = None,
) -> Dict[str, float]:
    """
    Ronald Burt structural constraint:
      C_i = sum_j (p_ij + sum_{q != i,j} p_iq * p_qj)^2
    over normalized dyadic proportions p_uv = w_uv / sum_k w_uk.
    Isolated and degree-1 nodes receive C_i = 1.0 (fully constrained / zero bridge span).
    """
    all_nodes = sorted(set(nodes or []) | set(adjacency.keys()))
    if not all_nodes:
        return {}

    p_map: Dict[str, Dict[str, float]] = {}
    for u in all_nodes:
        nbrs = adjacency.get(u, {})
        tot = sum(max(0.0, float(w)) for w in nbrs.values())
        if tot > 0:
            p_map[u] = {v: float(w) / tot for v, w in nbrs.items() if float(w) > 0}
        else:
            p_map[u] = {}

    p_sets: Dict[str, Set[str]] = {u: set(d.keys()) for u, d in p_map.items()}
    out: Dict[str, float] = {}
    for i in all_nodes:
        p_i = p_map.get(i, {})
        if len(p_i) <= 1:
            out[i] = 1.0
            continue
        nbr_set = p_sets[i]
        indirect_map: Dict[str, float] = defaultdict(float)
        for q, p_iq in p_i.items():
            p_q = p_map.get(q)
            if not p_q:
                continue
            for j in nbr_set & p_sets[q]:
                if j != q:
                    indirect_map[j] += p_iq * p_q[j]
        c_val = sum((p_ij + indirect_map.get(j, 0.0)) ** 2 for j, p_ij in p_i.items())
        out[i] = round(float(c_val), 4)
    return out


def detect_communities_label_propagation(
    adjacency: Dict[str, Dict[str, float]],
    nodes: Optional[Iterable[str]] = None,
    max_iter: int = 25,
) -> Dict[str, int]:
    """
    Deterministic weighted asynchronous-order label propagation for community IDs.
    Fully self-contained with zero external graph library dependency.
    """
    all_nodes = sorted(set(nodes or []) | set(adjacency.keys()))
    labels = {u: idx for idx, u in enumerate(all_nodes)}
    for _ in range(max_iter):
        changed = False
        for u in all_nodes:
            nbrs = adjacency.get(u, {})
            if not nbrs:
                continue
            score_by_lbl: Dict[int, float] = defaultdict(float)
            for v, w in nbrs.items():
                score_by_lbl[labels[v]] += float(w)
            best_lbl = min(
                score_by_lbl.items(),
                key=lambda kv: (-round(kv[1], 12), kv[0]),
            )[0]
            if best_lbl != labels[u]:
                labels[u] = best_lbl
                changed = True
        if not changed:
            break
    unique_lbls = sorted(set(labels.values()))
    remap = {old: new for new, old in enumerate(unique_lbls)}
    return {u: remap[lbl] for u, lbl in labels.items()}


def _ego_subnetwork_components(
    ego: str,
    neighbors: Sequence[str],
    adjacency: Dict[str, Dict[str, float]],
) -> int:
    """Count distinct peer pockets (connected components in alter-alter subgraph N(i))."""
    nbr_set = set(neighbors)
    if not nbr_set:
        return 0
    seen: Set[str] = set()
    comps = 0
    for start in neighbors:
        if start in seen:
            continue
        comps += 1
        stack = [start]
        seen.add(start)
        while stack:
            cur = stack.pop()
            for nxt in adjacency.get(cur, {}):
                if nxt != ego and nxt in nbr_set and nxt not in seen:
                    seen.add(nxt)
                    stack.append(nxt)
    return comps


def compute_structural_network_intelligence(
    adjacency: Dict[str, Dict[str, float]],
    all_nodes: Iterable[str],
    *,
    edges: Optional[Sequence[Dict[str, Any]]] = None,
    node_contexts: Optional[Dict[str, Dict[str, Any]]] = None,
    session_rosters: Optional[Dict[str, Set[str]]] = None,
    prev_adjacency: Optional[Dict[str, Dict[str, float]]] = None,
    projection_name: str = "established_active_weighted",
) -> Dict[str, Any]:
    """Compute population and per-member structural network topology summary."""
    pop = sorted(set(all_nodes) | set(adjacency.keys()))
    if not pop:
        return {
            "projection": projection_name,
            "interpretation_guard": "Descriptive topology only; do not infer psychological belonging or social value.",
            "population_nodes": 0,
            "mean_burt_constraint": 1.0,
            "mean_effective_size": 0.0,
            "communities_detected": 0,
            "cross_community_bridge_share": 0.0,
            "raw_clustering": 0.0,
            "roster_adjusted_closure": 0.0,
            "group_stability_jaccard": None,
            "per_member": {},
        }

    burt = compute_burt_constraint_map(adjacency, pop)
    communities = detect_communities_label_propagation(adjacency, pop)

    edges_by_member: Dict[str, List[Dict[str, Any]]] = defaultdict(list)
    pair_sessions_map: Dict[Tuple[str, str], Set[str]] = {}
    for e in (edges or []):
        s, t = e.get("source"), e.get("target")
        if not s or not t:
            continue
        edges_by_member[s].append(e)
        edges_by_member[t].append(e)
        pk = (s, t) if s < t else (t, s)
        sids = e.get("shared_session_ids")
        if sids is not None:
            pair_sessions_map[pk] = set(sids)

    if not pair_sessions_map and session_rosters:
        tmp: Dict[Tuple[str, str], Set[str]] = defaultdict(set)
        for sid, roster in session_rosters.items():
            rs = sorted(roster)
            for idx in range(len(rs)):
                for jdx in range(idx + 1, len(rs)):
                    tmp[(rs[idx], rs[jdx])].add(sid)
        pair_sessions_map = dict(tmp)

    per_member: Dict[str, Dict[str, Any]] = {}
    raw_cc_sum = 0.0
    adj_cc_sum = 0.0
    eff_size_sum = 0.0
    cross_comm_total_edges = 0
    total_edges_twice = 0

    for u in pop:
        nbrs = adjacency.get(u, {})
        deg = len(nbrs)
        nbr_list = sorted(nbrs.keys())
        alter_pockets = _ego_subnetwork_components(u, nbr_list, adjacency)

        u_comm = communities.get(u, -1)
        comm_spanned = {communities.get(v, -1) for v in nbr_list if v in adjacency.get(u, {})}
        external_edges = sum(1 for v in nbr_list if communities.get(v) != u_comm)
        ei_index = round((external_edges - (deg - external_edges)) / deg, 4) if deg > 0 else 0.0
        cross_comm_total_edges += external_edges
        total_edges_twice += deg

        possible = deg * (deg - 1) // 2
        closed = 0
        single_session_closed = 0
        independent_closed = 0
        redundancy = 0.0
        if deg > 0:
            nbr_set = set(nbr_list)
            tot_w_u = sum(float(x) for x in nbrs.values()) or 1.0
            for v in nbr_list:
                v_nbrs = adjacency.get(v, {})
                v_keys = set(v_nbrs.keys())
                common_q = nbr_set & v_keys
                max_v_w = max((float(x) for x in v_nbrs.values()), default=1.0) or 1.0
                red_v = 0.0
                for q in common_q:
                    if q != v:
                        red_v += (float(nbrs[q]) / tot_w_u) * (float(v_nbrs[q]) / max_v_w)
                        if v < q:
                            closed += 1
                            uv_s = pair_sessions_map.get((u, v) if u < v else (v, u), set())
                            uw_s = pair_sessions_map.get((u, q) if u < q else (q, u), set())
                            vw_s = pair_sessions_map.get((v, q), set())
                            all_three = uv_s & uw_s & vw_s
                            union_all = uv_s | uw_s | vw_s
                            if union_all and union_all == all_three and len(all_three) <= 1:
                                single_session_closed += 1
                            else:
                                independent_closed += 1
                redundancy += min(1.0, red_v)

        raw_cc = round(closed / possible, 4) if possible > 0 else 0.0
        adj_cc = round(independent_closed / possible, 4) if possible > 0 else 0.0
        raw_cc_sum += raw_cc
        adj_cc_sum += adj_cc

        eff_size = round(max(0.0, deg - redundancy), 4) if deg > 0 else 0.0
        eff_size_sum += eff_size

        m_edges = edges_by_member.get(u, [])
        edge_weights = [float(nbrs[v]) for v in nbr_list]
        slot_counts: Counter = Counter()
        inst_counts: Counter = Counter()
        disc_counts: Counter = Counter()
        venue_counts: Counter = Counter()
        for ed in m_edges:
            w_ed = float(ed.get("size_adjusted_strength") or ed.get("strength") or 1.0)
            for sk in (ed.get("shared_slot_keys") or []):
                slot_counts[sk] += w_ed
            for ik in (ed.get("shared_instructor_ids") or []):
                inst_counts[ik] += w_ed
            for dk in (ed.get("shared_disciplines") or []):
                disc_counts[dk] += w_ed
            for vk in (ed.get("shared_venues") or []):
                venue_counts[vk] += w_ed

        if not slot_counts and node_contexts and u in node_contexts:
            slot_counts.update(node_contexts[u].get("slot_counts") or {})
            inst_counts.update(node_contexts[u].get("instructor_counts") or {})
            disc_counts.update(node_contexts[u].get("discipline_counts") or {})
            venue_counts.update(node_contexts[u].get("venue_counts") or {})

        jaccard = None
        if prev_adjacency is not None:
            prev_n = set(prev_adjacency.get(u, {}).keys())
            curr_n = set(nbr_list)
            union_n = prev_n | curr_n
            jaccard = round(len(prev_n & curr_n) / len(union_n), 4) if union_n else None

        pocket_span_ratio = round(alter_pockets / deg, 4) if deg > 0 else 0.0

        per_member[u] = {
            "degree": deg,
            "effective_size": eff_size,
            "burt_constraint": burt.get(u, 1.0),
            "alter_pockets_count": alter_pockets,
            "pocket_span_ratio": pocket_span_ratio,
            "community_id": u_comm,
            "communities_spanned": len(comm_spanned),
            "cross_community_edges": external_edges,
            "external_internal_ei_index": ei_index,
            "relationship_concentration": {
                "dyad_hhi": compute_hhi(edge_weights),
                "slot_hhi": compute_hhi(slot_counts.values()),
                "instructor_hhi": compute_hhi(inst_counts.values()),
                "discipline_hhi": compute_hhi(disc_counts.values()),
                "venue_hhi": compute_hhi(venue_counts.values()),
                "cross_venue_edge_share": round(
                    sum(1 for ed in m_edges if len(ed.get("shared_venues") or []) > 1) / len(m_edges), 4
                )
                if m_edges
                else 0.0,
            },
            "local_closure": {
                "raw_clustering": raw_cc,
                "closed_triads": closed,
                "single_session_roster_triads": single_session_closed,
                "independent_multi_session_triads": independent_closed,
                "roster_adjusted_closure": adj_cc,
            },
            "group_stability_jaccard": jaccard,
        }

    stabilities = [v["group_stability_jaccard"] for v in per_member.values() if v["group_stability_jaccard"] is not None]
    n_pop = len(pop)
    return {
        "projection": projection_name,
        "interpretation_guard": "Descriptive topology only; do not infer psychological belonging or social value.",
        "population_nodes": n_pop,
        "mean_burt_constraint": round(sum(burt.values()) / n_pop, 4),
        "mean_effective_size": round(eff_size_sum / n_pop, 4),
        "communities_detected": len(set(communities.values())),
        "cross_community_bridge_share": round(cross_comm_total_edges / total_edges_twice, 4) if total_edges_twice > 0 else 0.0,
        "raw_clustering": round(raw_cc_sum / n_pop, 4),
        "roster_adjusted_closure": round(adj_cc_sum / n_pop, 4),
        "group_stability_jaccard": round(sum(stabilities) / len(stabilities), 4) if stabilities else None,
        "per_member": per_member,
    }
