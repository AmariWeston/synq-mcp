"""
Tests for Universal Third-Party Aggregator Provenance, Channel-Disruption Guards,
Membership/Community Schema Generalization, and Free Solution Tools.
"""

from __future__ import annotations

import asyncio
import json
import unittest
from datetime import datetime, timedelta, timezone

from synq_mcp.analytics import (
    compare_period_snapshots,
    generate_weekly_operator_brief,
    identify_room_gravity_and_schedule_fixes,
)
from synq_mcp.core.provenance import (
    BookingOrigin,
    analyze_dataset_provenance,
    classify_booking_origin,
)
from synq_mcp.data import BookingDataset
from synq_mcp.server import create_server
from synq_mcp.state import (
    CommunityPosition,
    MemberStateEngine,
    project_roster_positions,
)


def _extract_json(call_result) -> dict:
    content_list = call_result[0] if isinstance(call_result, tuple) else call_result
    return json.loads(content_list[0].text)


class TestProvenanceAndChannelDisruption(unittest.TestCase):
    def test_universal_origin_classification(self) -> None:
        self.assertEqual(
            classify_booking_origin(pass_name="ClassPass", booking_source="ClassPass"),
            BookingOrigin.THIRD_PARTY_AGGREGATOR,
        )
        self.assertEqual(
            classify_booking_origin(pass_name="Wellhub Partner Visit"),
            BookingOrigin.THIRD_PARTY_AGGREGATOR,
        )
        self.assertEqual(
            classify_booking_origin(booking_source="Deskpass", pass_name="Day Desk"),
            BookingOrigin.THIRD_PARTY_AGGREGATOR,
        )
        self.assertEqual(
            classify_booking_origin(booking_source="Booking.com OTA", pass_name="Retreat Day"),
            BookingOrigin.THIRD_PARTY_AGGREGATOR,
        )
        # Operator-sold transition block via direct web checkout counts as direct pack
        self.assertEqual(
            classify_booking_origin(pass_name="ClassPass 4-Pack Transition", booking_source="Direct Web", amount_paid=80.0),
            BookingOrigin.DIRECT_PACK_OR_PASS,
        )
        self.assertEqual(
            classify_booking_origin(pass_name="Monthly Unlimited Membership", booking_source="Direct App"),
            BookingOrigin.DIRECT_MEMBERSHIP,
        )
        self.assertEqual(
            classify_booking_origin(pass_name="Guest Pass (Free)"),
            BookingOrigin.COMPLIMENTARY_OR_INTERNAL,
        )

    def test_channel_disruption_suppresses_false_churn_and_blocks_aggregator_outreach(self) -> None:
        as_of = datetime(2026, 10, 15, 12, 0, tzinfo=timezone.utc)
        rows = []

        # Steady direct membership cluster across 12 weeks (control channel holds completely steady!)
        for w in range(12):
            dt = as_of - timedelta(days=2 + w * 7)
            for m in ("DIR_1", "DIR_2", "DIR_3", "DIR_4", "DIR_5"):
                rows.append({
                    "member_id": m,
                    "session_id": f"DIR_S_{w}",
                    "session_start": dt.isoformat(),
                    "pass_name": "Monthly Unlimited Membership",
                    "booking_source": "Direct App",
                    "status": "attended",
                    "capacity": 10,
                    "instructor_id": "Host_A",
                })

        # Direct drifter (must still be flagged Attendance drift AND enter weekly brief!)
        for w in range(6):
            dt = as_of - timedelta(days=34 + w * 7)
            rows.append({
                "member_id": "DIR_DRIFT",
                "session_id": f"DD_S_{w}",
                "session_start": dt.isoformat(),
                "pass_name": "Monthly Unlimited Membership",
                "booking_source": "Direct App",
                "status": "attended",
                "capacity": 10,
                "instructor_id": "Host_B",
            })

        # Third-party ClassPass visitors: 6 visits/week for weeks 3..11, then ZERO in trailing 3 weeks
        for w in range(3, 12):
            dt = as_of - timedelta(days=2 + w * 7)
            for k in range(6):
                rows.append({
                    "member_id": f"CP_USER_{k}",
                    "member_name": f"Jordan Visitor{k}",
                    "email": f"jordan.v{k}@example.invalid",
                    "session_id": f"CP_S_{w}",
                    "session_start": dt.isoformat(),
                    "pass_name": "ClassPass Drop-In",
                    "booking_source": "ClassPass",
                    "status": "attended",
                    "capacity": 10,
                    "instructor_id": "Host_A",
                })

        # One ClassPass visitor who converted to Direct Membership in trailing 3 weeks
        for w in range(5, 8):
            dt = as_of - timedelta(days=2 + w * 7)
            rows.append({
                "member_id": "CP_CONVERTED",
                "session_id": f"CP_S_{w}",
                "session_start": dt.isoformat(),
                "pass_name": "ClassPass Drop-In",
                "booking_source": "ClassPass",
                "status": "attended",
                "capacity": 10,
                "instructor_id": "Host_A",
            })
        for w in range(3):
            dt = as_of - timedelta(days=2 + w * 7)
            rows.append({
                "member_id": "CP_CONVERTED",
                "session_id": f"DIR_S_{w}",
                "session_start": dt.isoformat(),
                "pass_name": "Monthly Unlimited Membership",
                "booking_source": "Direct App",
                "status": "attended",
                "capacity": 10,
                "instructor_id": "Host_A",
            })

        ds = BookingDataset.from_rows(rows, as_of=as_of, salt="prov_test")
        states, graph = MemberStateEngine.compute(ds)
        summary = project_roster_positions(states)
        by_tok = {a.member_id: a for a in summary.assessments}

        ch = graph["channel_health"]
        self.assertTrue(ch["provenance_available"])
        self.assertTrue(ch["channel_disruption_active"])
        self.assertGreaterEqual(len(ch["disruption_episodes"]), 1)
        self.assertEqual(ch["converted_third_party_to_direct_count"], 1)

        # Pure ClassPass members paused during channel disruption are suppressed to Insufficient data
        # (NEVER falsely labelled Attendance drift or At-risk anchor!) and blocked from outreach
        cp0_tok = ds.pseudonymiser.tokenise_member("CP_USER_0")
        self.assertEqual(by_tok[cp0_tok].position, CommunityPosition.INSUFFICIENT_DATA)
        self.assertTrue(by_tok[cp0_tok].direct_outreach_blocked)
        self.assertIn("channel_disruption_suppressed", by_tok[cp0_tok].secondary_flags)
        self.assertFalse(by_tok[cp0_tok].may_claim_relationship_loss)

        # Converted member is NOT blocked and carries converted_from_third_party flag
        conv_tok = ds.pseudonymiser.tokenise_member("CP_CONVERTED")
        self.assertFalse(by_tok[conv_tok].direct_outreach_blocked)
        self.assertIn("converted_from_third_party", by_tok[conv_tok].secondary_flags)

        # Direct drifter is still caught properly!
        dd_tok = ds.pseudonymiser.tokenise_member("DIR_DRIFT")
        self.assertEqual(by_tok[dd_tok].position, CommunityPosition.ATTENDANCE_DRIFT)
        self.assertFalse(by_tok[dd_tok].direct_outreach_blocked)

        # Weekly operator brief must NEVER include any ClassPass-only visitor
        brief = generate_weekly_operator_brief(ds, states, summary, graph, max_actions=20)
        self.assertIsNotNone(brief["channel_health_alert"])
        action_ids = {a["member_id"] for a in brief["weekly_actions"]}
        for k in range(6):
            self.assertNotIn(ds.pseudonymiser.tokenise_member(f"CP_USER_{k}"), action_ids)
        self.assertIn(dd_tok, action_ids)


class TestUniversalCommunitySchemaAndPeriodComparison(unittest.TestCase):
    def test_padel_and_coworking_community_schema_aliases(self) -> None:
        """Verify non-fitness community schemas ingest cleanly with zero custom mapping."""
        as_of = datetime(2026, 11, 1, 12, 0, tzinfo=timezone.utc)
        rows = []
        for w in range(8):
            dt = as_of - timedelta(days=2 + w * 7)
            for p in ("P1", "P2", "P3", "P4"):
                rows.append({
                    "participant_id": p,
                    "gathering_id": f"PADEL_MATCH_{w}",
                    "event_start": dt.isoformat(),
                    "host_name": "Club_Pro_Elena",
                    "event_type": "Social Mix-In Padel",
                    "channel": "Member Portal",
                    "tier": "Annual Club Membership",
                    "seats": 8,
                    "club_name": "Riverside_Club",
                    "status": "checked_in",
                })
        ds = BookingDataset.from_rows(rows, as_of=as_of, salt="club_salt")
        self.assertEqual(len(ds.member_tokens), 4)
        self.assertEqual(len(ds.session_ids), 8)
        self.assertTrue(ds.audit.instructor_ids_available)
        self.assertTrue(ds.audit.capacity_available)
        self.assertTrue(ds.audit.provenance_available)

        states, graph = MemberStateEngine.compute(ds)
        summary = project_roster_positions(states)
        self.assertEqual(summary.position_counts["Socially embedded"], 4)

        gravity = identify_room_gravity_and_schedule_fixes(ds, states, summary)
        self.assertEqual(len(gravity["top_landing_pad_slots"]), 1)
        self.assertEqual(gravity["top_landing_pad_slots"][0]["discipline"], "Social Mix-In Padel")
        self.assertEqual(gravity["top_landing_pad_slots"][0]["direct_share_pct"], 100.0)

    def test_compare_two_loaded_datasets_over_mcp(self) -> None:
        async def _run() -> None:
            server = create_server()
            await server.call_tool("load_and_audit_bookings", {"source": "demo", "dataset_id": "period_a"})
            await server.call_tool("load_and_audit_bookings", {"source": "demo", "dataset_id": "period_b"})
            res = _extract_json(
                await server.call_tool(
                    "compare_period_snapshots",
                    {"dataset_id": "period_b", "baseline_dataset_id": "period_a"},
                )
            )
            self.assertEqual(res["comparison_mode"], "two_loaded_datasets")
            self.assertEqual(res["deltas"]["avg_utilisation_pct"]["delta"], 0.0)
            self.assertEqual(res["deltas"]["avg_utilisation_pct"]["direction"], "flat")

        asyncio.run(_run())


if __name__ == "__main__":
    unittest.main()
