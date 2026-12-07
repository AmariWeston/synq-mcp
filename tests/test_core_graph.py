"""Unit tests for synq_mcp.core (graph engine determinism, null model, loyalty, RCT power)."""

from __future__ import annotations

import random
import unittest
from datetime import datetime, timedelta, timezone

from synq_mcp.core import (
    EdgeLifecycleState,
    RCTPowerCalculator,
    StaffImpactAnalyzer,
    UniversalGraphEngine,
    calculate_bond_score,
    is_dependency_risk,
    is_exclusive_loyalist,
)


class TestCoreGraphDeterminism(unittest.TestCase):
    def test_out_of_order_events_produce_identical_size_adjusted_peak_strength(self) -> None:
        base = datetime(2026, 6, 1, 9, 0, tzinfo=timezone.utc)
        events = []
        # Session 0: small room (3 members), Session 1: large room (12 members), Session 2: small room (3 members)
        room_specs = [(0, 3), (14, 12), (28, 3)]
        for idx, (day_offset, room_size) in enumerate(room_specs):
            dt = base + timedelta(days=day_offset)
            sid = f"S{idx}"
            for m_idx in range(room_size):
                events.append({
                    "principal_id": f"M{m_idx}",
                    "session_id": sid,
                    "parsed_dt": dt,
                    "status": "attended",
                    "venue_id": "V1",
                    "discipline": "reformer",
                })

        as_of = base + timedelta(days=40)
        g_ordered = UniversalGraphEngine.build_co_occurrence_graph(
            events, as_of=as_of, use_size_adjusted_weights=True, include_all_lifecycle_edges=True
        )
        shuffled = list(events)
        rng = random.Random(42)
        rng.shuffle(shuffled)
        g_shuffled = UniversalGraphEngine.build_co_occurrence_graph(
            shuffled, as_of=as_of, use_size_adjusted_weights=True, include_all_lifecycle_edges=True
        )

        e_ord = {(e["source"], e["target"]): e for e in g_ordered["all_edges"]}
        e_shuf = {(e["source"], e["target"]): e for e in g_shuffled["all_edges"]}
        self.assertEqual(set(e_ord.keys()), set(e_shuf.keys()))
        for pair in e_ord:
            self.assertEqual(
                e_ord[pair]["historical_peak_strength"],
                e_shuf[pair]["historical_peak_strength"],
            )
            self.assertEqual(
                e_ord[pair]["expected_co_attendance"],
                e_shuf[pair]["expected_co_attendance"],
            )
            self.assertEqual(
                e_ord[pair]["lifecycle_state"],
                e_shuf[pair]["lifecycle_state"],
            )

    def test_edge_lifecycle_transitions(self) -> None:
        base = datetime(2026, 6, 1, 9, 0, tzinfo=timezone.utc)
        events = []
        # M0 & M1 attend 4 weekly classes together -> ACTIVE_TIE at day 25, LATENT_TIE at day 60
        for w in range(4):
            dt = base + timedelta(days=w * 7)
            for m in ("M0", "M1", "M2"):
                events.append({"principal_id": m, "session_id": f"W{w}", "parsed_dt": dt, "status": "attended"})
        # M0 & M3 attend once -> CONTACT; M0 & M4 attend twice -> PROTO_DYAD
        events.append({"principal_id": "M3", "session_id": "W0", "parsed_dt": base, "status": "attended"})
        events.append({"principal_id": "M4", "session_id": "W0", "parsed_dt": base, "status": "attended"})
        events.append({"principal_id": "M4", "session_id": "W1", "parsed_dt": base + timedelta(days=7), "status": "attended"})

        g_fresh = UniversalGraphEngine.build_co_occurrence_graph(
            events, as_of=base + timedelta(days=25), include_all_lifecycle_edges=True
        )
        by_pair = {(e["source"], e["target"]): e["lifecycle_state"] for e in g_fresh["all_edges"]}
        self.assertEqual(by_pair[("M0", "M1")], EdgeLifecycleState.ACTIVE_TIE.value)
        self.assertEqual(by_pair[("M0", "M3")], EdgeLifecycleState.CONTACT.value)
        self.assertEqual(by_pair[("M0", "M4")], EdgeLifecycleState.PROTO_DYAD.value)

        g_stale = UniversalGraphEngine.build_co_occurrence_graph(
            events, as_of=base + timedelta(days=60), include_all_lifecycle_edges=True
        )
        by_pair_stale = {(e["source"], e["target"]): e["lifecycle_state"] for e in g_stale["all_edges"]}
        self.assertEqual(by_pair_stale[("M0", "M1")], EdgeLifecycleState.LATENT_TIE.value)


class TestLoyaltyAndPower(unittest.TestCase):
    def test_loyalty_shrinkage_vs_classification_and_parameterisation(self) -> None:
        self.assertEqual(calculate_bond_score(4, 4), 0.70)
        self.assertTrue(is_exclusive_loyalist(4, 4))
        self.assertFalse(is_exclusive_loyalist(2, 2))
        # Custom prior parameterisation works
        self.assertNotEqual(calculate_bond_score(4, 4, prior_mean=0.50, prior_weight=4.0), 0.70)
        self.assertTrue(is_dependency_risk(3, 10, threshold=0.25))
        self.assertFalse(is_dependency_risk(2, 10, threshold=0.25))

        analyzer = StaffImpactAnalyzer()
        members = [
            {"status": "active", "interactions": ["inst_a"] * 5} for _ in range(4)
        ] + [
            {"status": "churned", "interactions": ["inst_a", "inst_b", "inst_c", "inst_d"]} for _ in range(3)
        ]
        res = analyzer.analyze_impact(members, min_clients_for_analysis=5)
        self.assertEqual(res["status"], "ok")
        self.assertEqual(len(res["dependency_risks"]), 1)
        self.assertEqual(res["dependency_risks"][0]["staff_id"], "inst_a")

    def test_rct_power_matches_known_mde_bounds(self) -> None:
        small = RCTPowerCalculator.calculate_statistical_power(cohort_size=40, baseline_rate=0.20, expected_relative_lift=0.50)
        self.assertFalse(small["is_powered"])
        self.assertGreater(small["mde_absolute_pp"], 35.0)

        large = RCTPowerCalculator.calculate_statistical_power(cohort_size=600, baseline_rate=0.20, expected_relative_lift=0.50)
        self.assertTrue(large["is_powered"])
        self.assertLessEqual(large["mde_absolute_pp"], 11.0)


if __name__ == "__main__":
    unittest.main()
