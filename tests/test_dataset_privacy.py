"""Tests for BookingDataset ingestion, SQLite/CSV loaders, and Zero-PII boundary."""

from __future__ import annotations

import csv
import json
import sqlite3
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path

from synq_mcp.data import BookingDataset, inspect_csv_schema
from synq_mcp.state import MemberStateEngine, project_roster_positions


CANARY_PII = [
    "Canary Alice",
    "Canary Bob",
    "alice.canary@example.com",
    "bob.canary@example.com",
    "+447700900111",
    "+447700900222",
    "raw_member_alice_99",
    "raw_member_bob_88",
]


class TestDatasetAndPrivacyBoundary(unittest.TestCase):
    def _sample_rows(self) -> list[dict]:
        return [
            {
                "client_id": "raw_member_alice_99",
                "full_name": "Canary Alice",
                "email": "alice.canary@example.com",
                "phone": "+447700900111",
                "class_id": "S1",
                "start_time": "2026-06-01T09:00:00Z",
                "instructor": "Coach_1",
                "status": "attended",
                "capacity": "8",
            },
            # Duplicate account for Alice with same email
            {
                "client_id": "raw_member_alice_dup",
                "full_name": "Canary Alice",
                "email": "alice.canary@example.com",
                "phone": "+447700900111",
                "class_id": "S2",
                "start_time": "2026-06-08T09:00:00Z",
                "instructor": "Coach_1",
                "status": "attended",
                "capacity": "8",
            },
            {
                "client_id": "raw_member_bob_88",
                "full_name": "Canary Bob",
                "email": "bob.canary@example.com",
                "phone": "+447700900222",
                "class_id": "S1",
                "start_time": "2026-06-01T09:00:00Z",
                "instructor": "Coach_1",
                "status": "attended",
                "capacity": "8",
            },
            # Future booking for Bob after as_of
            {
                "client_id": "raw_member_bob_88",
                "full_name": "Canary Bob",
                "email": "bob.canary@example.com",
                "phone": "+447700900222",
                "class_id": "S_FUTURE",
                "start_time": "2026-06-25T09:00:00Z",
                "instructor": "Coach_1",
                "status": "booked",
                "capacity": "8",
            },
        ]

    def test_zero_pii_leaks_across_dataset_state_and_projection(self) -> None:
        as_of = datetime(2026, 6, 15, 12, 0, tzinfo=timezone.utc)
        with tempfile.TemporaryDirectory() as tmp:
            csv_path = Path(tmp) / "bookings.csv"
            rows = self._sample_rows()
            with csv_path.open("w", newline="", encoding="utf-8") as f:
                writer = csv.DictWriter(f, fieldnames=list(rows[0].keys()))
                writer.writeheader()
                writer.writerows(rows)

            schema_info = inspect_csv_schema(csv_path)
            ds = BookingDataset.from_csv(csv_path, as_of=as_of, salt="test_salt_123")
            states, graph = MemberStateEngine.compute(ds)
            summary = project_roster_positions(states)

            # Serialize ALL MCP-facing payloads and verify ZERO canary PII appears anywhere
            payload_blob = json.dumps(
                {
                    "schema": schema_info,
                    "audit": ds.audit_summary(),
                    "events": ds.events,
                    "summary": summary.to_dict(include_members=True),
                    "graph_nodes": graph["population_nodes"],
                },
                default=str,
            )
            for secret in CANARY_PII:
                self.assertNotIn(secret, payload_blob, f"PII canary leaked into output: {secret}")

            # Duplicate email caught pre-strip and reported as pseudonymised token pair
            self.assertEqual(len(ds.duplicate_candidates), 1)
            self.assertEqual(ds.duplicate_candidates[0].match_reason, "exact_email")
            self.assertTrue(ds.duplicate_candidates[0].member_token_a.startswith("M_"))

            # Bob's future booking separated into holiday immunity, NOT past events
            self.assertEqual(len(ds.future_booked_members), 1)
            bob_tok = ds.pseudonymiser.tokenise_member("raw_member_bob_88")
            self.assertIn(bob_tok, ds.future_booked_members)
            self.assertTrue(states[bob_tok].trajectory.has_future_booking)

            # Local lookup CSV writes cleanly on disk
            lookup_path = Path(tmp) / "local_lookup.csv"
            written = ds.pseudonymiser.write_local_lookup_csv(lookup_path)
            self.assertGreaterEqual(written, 3)
            self.assertTrue(lookup_path.exists())

    def test_sqlite_loader_works_read_only(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            db_path = Path(tmp) / "studio.sqlite"
            conn = sqlite3.connect(db_path)
            conn.execute(
                "CREATE TABLE bookings (member_id TEXT, session_id TEXT, session_start TEXT, status TEXT)"
            )
            conn.execute(
                "INSERT INTO bookings VALUES ('u1', 's1', '2026-06-01T09:00:00Z', 'attended')"
            )
            conn.execute(
                "INSERT INTO bookings VALUES ('u2', 's1', '2026-06-01T09:00:00Z', 'attended')"
            )
            conn.commit()
            conn.close()

            ds = BookingDataset.from_sqlite(db_path, table_or_query="bookings")
            self.assertEqual(len(ds.member_tokens), 2)
            self.assertEqual(len(ds.session_ids), 1)


if __name__ == "__main__":
    unittest.main()
