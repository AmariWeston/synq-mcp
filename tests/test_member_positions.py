"""End-to-end tests for Layer-1 Orthogonal Member State & Layer-2 Case Study 004 Position Projection."""

from __future__ import annotations

import unittest
from datetime import datetime, timedelta, timezone

from synq_mcp.data import BookingDataset
from synq_mcp.state import (
    CommunityPosition,
    MemberStateEngine,
    project_roster_positions,
)


class TestTwoLayerMemberPositions(unittest.TestCase):
    def _build_rich_studio_rows(self, as_of: datetime) -> list[dict]:
        """Construct deterministic synthetic attendance exhibiting all 6 positions + guards."""
        rows: list[dict] = []

        def add(mid: str, sid: str, days_ago: float, inst: str = "I1", status: str = "attended") -> None:
            dt = as_of - timedelta(days=days_ago)
            rows.append({
                "member_id": mid,
                "session_id": sid,
                "session_start": dt.isoformat(),
                "instructor_id": inst,
                "status": status,
                "capacity": 8,
            })

        # 1. Socially embedded cluster: E1, E2, E3 attend 8 weekly classes together (recent = 2d ago)
        for w in range(8):
            d = 2 + w * 7
            for m in ("E1", "E2", "E3"):
                add(m, f"EMB_{w}", d, inst="I1" if w % 2 == 0 else "I2")

        # 2. At-risk anchor (HUB): attended 8 weekly classes with H1, H2, H3, H4 (4 ties!),
        #    then stopped 32 days ago (cadence stretch 32 / 7 = 4.6x -> drifting hub!)
        for w in range(8):
            d = 32 + w * 7
            for m in ("HUB", "H1", "H2", "H3", "H4"):
                add(m, f"HUB_S_{w}", d, inst="I1")
        # Keep H1..H4 active recently so HUB is the one drifting away
        for w in range(4):
            d = 3 + w * 7
            for m in ("H1", "H2", "H3", "H4"):
                add(m, f"H_RECENT_{w}", d, inst="I1")

        # 3. Attendance drift (regular, non-hub): DRIFT attended 6 weekly solo/small classes, last visit 35d ago
        for w in range(6):
            d = 35 + w * 7
            add("DRIFT", f"DRIFT_S_{w}", d, inst="I2")
            add(f"PASSERBY_{w}", f"DRIFT_S_{w}", d, inst="I2")

        # 4. Holiday-protected regular: HOL same 35d gap as DRIFT, EXCEPT has a future booking (+5d)!
        for w in range(6):
            d = 35 + w * 7
            add("HOL", f"HOL_S_{w}", d, inst="I2")
            add(f"HOL_P_{w}", f"HOL_S_{w}", d, inst="I2")
        add("HOL", "HOL_FUTURE", -5, inst="I2", status="booked")

        # 5. Socially isolated regular (unanchored_regular_priority): ISO attends 9 weekly group classes
        #    with different rotating strangers each week (0 repeat ties, 9 peer opportunities, CV ~ 0.0)
        for w in range(9):
            d = 3 + w * 6
            add("ISO", f"ISO_S_{w}", d, inst="I1")
            add(f"STRANGER_A_{w}", f"ISO_S_{w}", d, inst="I1")
            add(f"STRANGER_B_{w}", f"ISO_S_{w}", d, inst="I1")

        # 6. Emerging connections: EMERG has 4 visits and 2 shared sessions (PROTO_DYAD) with E1
        add("EMERG", "EMB_0", 2, inst="I1")
        add("EMERG", "EMB_1", 9, inst="I2")
        add("EMERG", "EMERG_SOLO_1", 16, inst="I1")
        add("EMERG", "EMERG_SOLO_2", 23, inst="I2")

        # 7. New entrant: NEW has 2 visits, last visit 4d ago
        add("NEW", "EMB_0", 2, inst="I1")
        add("NEW", "NEW_S1", 6, inst="I2")

        # 8. Dormant historical regular: DORM last attended 110d ago
        for w in range(5):
            add("DORM", f"DORM_S_{w}", 110 + w * 7, inst="I1")

        return rows

    def test_all_six_positions_plus_guards_and_holiday_immunity(self) -> None:
        as_of = datetime(2026, 9, 1, 12, 0, tzinfo=timezone.utc)
        rows = self._build_rich_studio_rows(as_of)
        ds = BookingDataset.from_rows(rows, as_of=as_of, salt="unit_test_salt")
        states, _ = MemberStateEngine.compute(ds)
        summary = project_roster_positions(states)
        by_tok = {a.member_id: a for a in summary.assessments}

        def pos_of(raw_id: str) -> CommunityPosition:
            tok = ds.pseudonymiser.tokenise_member(raw_id)
            return by_tok[tok].position

        def assessment_of(raw_id: str):
            tok = ds.pseudonymiser.tokenise_member(raw_id)
            return by_tok[tok]

        self.assertEqual(pos_of("E1"), CommunityPosition.SOCIALLY_EMBEDDED)
        self.assertEqual(pos_of("HUB"), CommunityPosition.AT_RISK_ANCHOR)
        self.assertTrue(assessment_of("HUB").may_claim_relationship_loss)

        self.assertEqual(pos_of("DRIFT"), CommunityPosition.ATTENDANCE_DRIFT)
        self.assertFalse(assessment_of("DRIFT").may_claim_relationship_loss)

        # Holiday immunity protects HOL from being mislabelled Attendance drift
        self.assertNotEqual(pos_of("HOL"), CommunityPosition.ATTENDANCE_DRIFT)
        self.assertIn("holiday_future_booking_protected", assessment_of("HOL").secondary_flags)

        self.assertEqual(pos_of("ISO"), CommunityPosition.SOCIALLY_ISOLATED)
        self.assertIn("unanchored_regular_priority", assessment_of("ISO").secondary_flags)

        self.assertEqual(pos_of("EMERG"), CommunityPosition.EMERGING_CONNECTIONS)
        self.assertEqual(pos_of("NEW"), CommunityPosition.NEW_ENTRANT)
        self.assertFalse(assessment_of("NEW").may_claim_relationship_loss)

        self.assertEqual(pos_of("DORM"), CommunityPosition.DORMANT)

        # 100% roster completeness invariant
        self.assertEqual(sum(summary.position_counts.values()), summary.total_members)

    def test_unverified_booking_only_feed_never_claims_relationship_loss(self) -> None:
        as_of = datetime(2026, 9, 1, 12, 0, tzinfo=timezone.utc)
        rows = []
        for w in range(8):
            dt = (as_of - timedelta(days=35 + w * 7)).isoformat()
            for m in ("A", "B", "C"):
                rows.append({
                    "member_id": m,
                    "session_id": f"S{w}",
                    "session_start": dt,
                    "status": "booked",  # collapsed unverified status
                })
        ds = BookingDataset.from_rows(rows, as_of=as_of, salt="s")
        states, _ = MemberStateEngine.compute(ds)
        summary = project_roster_positions(states)
        for a in summary.assessments:
            self.assertFalse(
                a.may_claim_relationship_loss,
                "Unverified booked-only feed must NEVER permit relationship-loss claims",
            )


if __name__ == "__main__":
    unittest.main()
