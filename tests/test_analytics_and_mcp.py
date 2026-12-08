"""End-to-end tests for FastMCP tools, prompts, resources, demo dataset, and Case Study 004 math."""

from __future__ import annotations

import asyncio
import json
import unittest

from synq_mcp.demo import DEMO_CSV_PATH
from synq_mcp.server import create_server


def _extract_json(call_result) -> dict:
    """FastMCP call_tool returns a sequence of TextContent or (content_list, meta)."""
    if isinstance(call_result, tuple):
        content_list = call_result[0]
    else:
        content_list = call_result
    text = content_list[0].text
    return json.loads(text)


class TestMCPServerEndToEnd(unittest.TestCase):
    def test_mcp_registration_and_full_case_study_004_flow_on_demo(self) -> None:
        async def _run() -> None:
            server = create_server()

            tools = await server.list_tools()
            tool_names = {t.name for t in tools}
            expected_tools = {
                "inspect_csv_headers",
                "load_and_audit_bookings",
                "map_community_positions",
                "audit_capacity_and_onboarding",
                "analyze_instructor_dependency",
                "model_growth_without_expansion",
                "size_causal_pilot",
                "generate_weekly_operator_brief",
                "identify_room_gravity_and_schedule_fixes",
                "compare_period_snapshots",
            }
            self.assertEqual(tool_names, expected_tools)

            prompts = await server.list_prompts()
            prompt_names = {p.name for p in prompts}
            self.assertEqual(
                prompt_names,
                {
                    "run_case_study_004_diagnosis",
                    "board_capacity_audit",
                    "design_causal_pilot",
                    "run_monday_operator_brief",
                },
            )

            resources = await server.list_resources()
            self.assertTrue(any("case-study-004" in str(r.uri) for r in resources))

            # 1. inspect_csv_headers on bundled demo CSV (must never expose raw PII)
            inspect_res = _extract_json(
                await server.call_tool("inspect_csv_headers", {"csv_path": str(DEMO_CSV_PATH)})
            )
            self.assertEqual(inspect_res["missing_required"], [])
            self.assertIn("email", inspect_res["pii_columns_detected_and_will_be_stripped"])

            # 2. load_and_audit_bookings("demo")
            load_res = _extract_json(await server.call_tool("load_and_audit_bookings", {"source": "demo"}))
            self.assertEqual(load_res["source_kind"], "bundled_synthetic_demo")
            self.assertGreaterEqual(load_res["audit"]["duplicate_identity_candidates_count"], 1)
            self.assertEqual(load_res["audit"]["future_booked_members_count"], 3)

            # 3. map_community_positions
            pos_res = _extract_json(await server.call_tool("map_community_positions", {"max_members": 100}))
            counts = pos_res["position_counts"]
            for pos_name in (
                "New entrant",
                "Socially isolated",
                "Emerging connections",
                "Socially embedded",
                "Attendance drift",
                "At-risk anchor",
                "Dormant",
            ):
                self.assertGreater(counts[pos_name], 0, f"Expected non-zero count for {pos_name}")
            self.assertEqual(sum(counts.values()), pos_res["total_members"])

            # 4. audit_capacity_and_onboarding
            cap_res = _extract_json(await server.call_tool("audit_capacity_and_onboarding", {}))
            util = cap_res["capacity"]["avg_utilisation_pct"]
            self.assertIsNotNone(util)
            self.assertGreaterEqual(util, 40.0)
            self.assertLessEqual(util, 70.0)
            self.assertTrue(cap_res["capacity"]["strongest_recurring_slots"][0]["day_time_label"].startswith(("Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun")))
            self.assertIn("not verified friendships", pos_res["network_topology_summary"]["interpretation_note"])

            # 5. analyze_instructor_dependency
            inst_res = _extract_json(await server.call_tool("analyze_instructor_dependency", {}))
            self.assertEqual(inst_res["status"], "ok")
            self.assertGreaterEqual(len(inst_res["dependency_risks"]), 1)
            self.assertEqual(inst_res["dependency_risks"][0]["staff_id"], "Instructor_A")
            self.assertIn("NOT class booking cancellations", inst_res["metric_definition"])

            # 6. model_growth_without_expansion (Case Study 004 reference calibration check)
            fin_res = _extract_json(
                await server.call_tool(
                    "model_growth_without_expansion",
                    {"baseline_annual_revenue": 110000, "currency": "GBP"},
                )
            )
            central = fin_res["scenarios"]["central_case_study_004_reference"]
            self.assertEqual(central["combined_annualised_lift_pct"], 23.6)
            self.assertEqual(central["incremental_automation_subtotal_pct"], 12.7)
            self.assertEqual(central["year_one_cash_pct_of_baseline"], 12.9)  # 23.6 * 0.548 = 12.93%
            self.assertEqual(central["year_one_contribution_pct_of_baseline"], 10.6)

            # 7. size_causal_pilot (dataset + custom)
            pilot_res = _extract_json(await server.call_tool("size_causal_pilot", {}))
            self.assertGreater(pilot_res["eligible_cohorts_detected"]["familiarity_routing_pool"], 0)
            self.assertGreater(pilot_res["eligible_cohorts_detected"]["retention_reembedding_pool"], 0)

            custom_pwr = _extract_json(
                await server.call_tool("size_causal_pilot", {"custom_cohort_size": 600})
            )
            self.assertTrue(custom_pwr["is_powered"])

            # 8. identify_room_gravity_and_schedule_fixes
            grav_res = _extract_json(
                await server.call_tool("identify_room_gravity_and_schedule_fixes", {})
            )
            self.assertGreater(grav_res["recurring_slots_analysed"], 0)
            self.assertGreater(len(grav_res["top_landing_pad_slots"]), 0)

            # 9. generate_weekly_operator_brief
            brief_res = _extract_json(
                await server.call_tool("generate_weekly_operator_brief", {"max_actions": 15})
            )
            self.assertLessEqual(brief_res["actions_returned"], 15)
            self.assertGreater(brief_res["actions_returned"], 0)
            self.assertGreater(brief_res["suppression_audit"]["socially_embedded_protected"], 0)
            self.assertGreater(brief_res["suppression_audit"]["holiday_future_booking_protected"], 0)
            # Zero Socially embedded members may ever enter weekly_actions
            for act in brief_res["weekly_actions"]:
                self.assertNotEqual(act["position"], "Socially embedded")

            # 10. compare_period_snapshots (midpoint chronological split)
            cmp_res = _extract_json(await server.call_tool("compare_period_snapshots", {}))
            self.assertEqual(cmp_res["comparison_mode"], "chronological_split")
            self.assertIn("avg_utilisation_pct", cmp_res["deltas"])
            self.assertIn("NOT verified causal attribution", cmp_res["epistemic_guard"])

            # Zero-PII assertion across ALL 10 tool responses combined
            combined_blob = json.dumps([
                inspect_res,
                load_res,
                pos_res,
                cap_res,
                inst_res,
                fin_res,
                pilot_res,
                grav_res,
                brief_res,
                cmp_res,
            ])
            for forbidden in (
                "@example.invalid",
                "Taylor Duplicate",
                "Alex Carter",
                "DEMO_EMB_0_0",
                "DEMO_DUP_ACCOUNT_1",
                "DEMO_AGG_0",
            ):
                self.assertNotIn(forbidden, combined_blob, f"Raw synthetic PII/ID leaked into MCP response: {forbidden}")

        asyncio.run(_run())


if __name__ == "__main__":
    unittest.main()
