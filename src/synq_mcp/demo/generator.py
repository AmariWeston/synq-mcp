"""
Deterministic 100% Synthetic Boutique Studio Dataset Generator
==============================================================
Generates an 8-bed boutique Reformer studio (~6 months of synthetic bookings,
~55% average utilisation, 5 synthetic instructors, and clear cohorts for all 6
Case Study 004 Community Positions + honesty guards + 2 synthetic duplicates).

Contains ZERO real member or venue data.
"""

from __future__ import annotations

import csv
import random
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Dict, List, Tuple

AS_OF = datetime(2026, 10, 15, 12, 0, tzinfo=timezone.utc)
CAPACITY = 8

_FIRST_NAMES = [
    "Alex", "Jordan", "Taylor", "Morgan", "Casey", "Riley", "Avery", "Quinn",
    "Skyler", "Rowan", "Finley", "Hayden", "Emerson", "Dakota", "Parker", "Reese",
    "Sage", "Blair", "Drew", "Cameron", "Ellis", "Harper", "Kendall", "Logan",
]
_LAST_NAMES = [
    "Carter", "Reed", "Brooks", "Bennett", "Hayes", "Fletcher", "Mercer", "Grant",
    "Sutton", "Ellis", "Vance", "Foster", "Barker", "Clarke", "Walsh", "Barton",
    "Houghton", "Lawson", "Cross", "Preston", "Nolan", "Hale", "Kerr", "Sloan",
]


def _synthetic_name(idx: int) -> str:
    return f"{_FIRST_NAMES[idx % len(_FIRST_NAMES)]} {_LAST_NAMES[(idx // len(_FIRST_NAMES)) % len(_LAST_NAMES)]}"


def generate_demo_rows(seed: int = 202604) -> List[Dict[str, object]]:
    rng = random.Random(seed)
    start_dt = AS_OF - timedelta(days=180)
    end_dt = AS_OF + timedelta(days=10)

    # Weekly timetable: (weekday 0=Mon..6=Sun, hour, class_type, instructor)
    timetable: List[Tuple[int, int, str, str]] = [
        (0, 7, "Reformer Foundations", "Instructor_A"),
        (0, 9, "Reformer Flow", "Instructor_A"),
        (0, 12, "Express Reformer", "Instructor_C"),
        (0, 18, "Reformer Dynamic", "Instructor_B"),
        (1, 8, "Reformer Flow", "Instructor_A"),
        (1, 13, "Reformer Foundations", "Instructor_D"),
        (1, 18, "Reformer Dynamic", "Instructor_B"),
        (2, 7, "Reformer Flow", "Instructor_A"),
        (2, 10, "Reformer Sculpt", "Instructor_C"),
        (2, 17, "Reformer Dynamic", "Instructor_B"),
        (3, 8, "Reformer Flow", "Instructor_A"),
        (3, 12, "Express Reformer", "Instructor_D"),
        (3, 18, "Reformer Sculpt", "Instructor_E"),
        (4, 7, "Reformer Foundations", "Instructor_A"),
        (4, 10, "Reformer Flow", "Instructor_C"),
        (4, 17, "Reformer Dynamic", "Instructor_E"),
        (5, 9, "Weekend Flow", "Instructor_A"),
        (5, 11, "Reformer Foundations", "Instructor_D"),
        (6, 10, "Sunday Stretch & Flow", "Instructor_B"),
    ]

    sessions: List[Dict[str, object]] = []
    cur = start_dt.replace(hour=0, minute=0, second=0, microsecond=0)
    idx = 0
    while cur <= end_dt:
        wd = cur.weekday()
        for slot_i, (t_wd, hr, ctype, inst) in enumerate(timetable):
            if t_wd == wd:
                sdt = cur.replace(hour=hr, minute=0)
                if start_dt <= sdt <= end_dt:
                    idx += 1
                    sessions.append({
                        "session_id": f"DEMO_S{idx:04d}",
                        "dt": sdt,
                        "weekday": wd,
                        "hour": hr,
                        "class_type": ctype,
                        "instructor_id": inst,
                        "slot_idx": slot_i,
                        "members": set(),
                    })
        cur += timedelta(days=1)

    past_sessions = [s for s in sessions if s["dt"] <= AS_OF]
    future_sessions = [s for s in sessions if s["dt"] > AS_OF]
    by_slot: Dict[int, List[Dict[str, object]]] = {}
    for s in past_sessions:
        by_slot.setdefault(int(s["slot_idx"]), []).append(s)

    member_names: Dict[str, str] = {}
    next_name_idx = 0

    def get_name(mid: str) -> str:
        nonlocal next_name_idx
        if mid not in member_names:
            member_names[mid] = _synthetic_name(next_name_idx)
            next_name_idx += 1
        return member_names[mid]

    rows: List[Dict[str, object]] = []

    def book(
        member_id: str,
        sess: Dict[str, object],
        *,
        status: str = "attended",
        email_override: str | None = None,
        name_override: str | None = None,
        pass_name: str = "Monthly Unlimited Membership",
        booking_source: str = "Direct App",
    ) -> bool:
        mset = sess["members"]
        if member_id in mset or len(mset) >= CAPACITY:
            return False
        mset.add(member_id)
        sdt: datetime = sess["dt"]  # type: ignore[assignment]
        booked_dt = sdt - timedelta(days=rng.randint(1, 6), hours=rng.randint(1, 12))
        rows.append({
            "member_id": member_id,
            "full_name": name_override or get_name(member_id),
            "email": email_override or f"{member_id.lower()}@example.invalid",
            "session_id": sess["session_id"],
            "session_start": sdt.isoformat(),
            "booked_at": booked_dt.isoformat(),
            "instructor_id": sess["instructor_id"],
            "class_type": sess["class_type"],
            "pass_name": pass_name,
            "booking_source": booking_source,
            "status": status,
            "capacity": CAPACITY,
            "venue_id": "demo_studio_01",
        })
        return True

    # 1. Socially Embedded Clusters (30 members across 5 tight recurring slots over full 6 months)
    cluster_slots = [(0, 4), (1, 7), (3, 6), (10, 13), (16, 18)]
    for c_i, (slot_a, slot_b) in enumerate(cluster_slots):
        members = [f"DEMO_EMB_{c_i}_{k}" for k in range(6)]
        s_list_a = by_slot[slot_a]
        s_list_b = by_slot[slot_b]
        for m in members:
            for s in s_list_a:
                if rng.random() < 0.78:
                    book(m, s)
            for s in s_list_b:
                if rng.random() < 0.58:
                    book(m, s)
            # Guarantee active recent attendance within 7 days
            book(m, s_list_a[-1])

    # 2. At-Risk Anchors (4 central hubs who trained heavily across cluster slots, then drifted 31-40d ago)
    for h_i in range(4):
        hub_id = f"DEMO_HUB_{h_i}"
        slot_a, slot_b = cluster_slots[h_i]
        for s in by_slot[slot_a]:
            days_ago = (AS_OF - s["dt"]).days
            if 31 <= days_ago <= 170:
                book(hub_id, s)
        for s in by_slot[slot_b]:
            days_ago = (AS_OF - s["dt"]).days
            if 33 <= days_ago <= 170 and rng.random() < 0.7:
                book(hub_id, s)

    # 3. Attendance Drift regulars (12 established non-hub regulars who stopped 29-42d ago)
    offpeak_slots = [2, 5, 8, 9, 11, 12, 14, 15, 17]
    for d_i in range(12):
        mid = f"DEMO_DRIFT_{d_i}"
        slot_primary = offpeak_slots[d_i % len(offpeak_slots)]
        stop_days = 29 + (d_i % 13)
        for s in by_slot[slot_primary]:
            days_ago = (AS_OF - s["dt"]).days
            if stop_days <= days_ago <= stop_days + 90 and rng.random() < 0.80:
                book(mid, s)

    # 4. Holiday-protected regulars (3 members absent 32d BUT holding future bookings!)
    for h_i in range(3):
        mid = f"DEMO_HOLIDAY_{h_i}"
        slot_p = offpeak_slots[h_i]
        for s in by_slot[slot_p]:
            days_ago = (AS_OF - s["dt"]).days
            if 32 <= days_ago <= 120:
                book(mid, s)
        if future_sessions:
            book(mid, future_sessions[h_i % len(future_sessions)], status="booked")

    # 5. Socially Isolated Regulars (12 active regulars attending rotating off-peak slots with 0 repeat ties)
    #    Explicitly guarantee zero repeated peer co-attendances so they stay pure Socially Isolated!
    offpeak_recent_60d = [
        s for s in past_sessions
        if int(s["slot_idx"]) in offpeak_slots and 1 <= (AS_OF - s["dt"]).days <= 58
    ]
    used_for_iso: set[str] = set()
    for iso_i in range(12):
        mid = f"DEMO_ISO_{iso_i}"
        seen_peers: set[str] = set()
        for w in range(9):
            target_days_ago = 3 + w * 6
            cands = [
                s for s in offpeak_recent_60d
                if abs((AS_OF - s["dt"]).days - target_days_ago) <= 2
                and s["session_id"] not in used_for_iso
                and len(s["members"]) <= CAPACITY - 3
                and len(set(s["members"]) & seen_peers) == 0
            ]
            if not cands:
                continue
            pick = cands[0]
            used_for_iso.add(str(pick["session_id"]))
            book(mid, pick)
            seen_peers.update(pick["members"])
            # Ensure room has >= 3 attendees with unique casuals so peer_opportunity_sessions >= 5
            while len(pick["members"]) < 3:
                drop_id = f"DEMO_CASUAL_{pick['session_id']}_{len(pick['members'])}"
                book(drop_id, pick)
                seen_peers.add(drop_id)

    # 6. Emerging Connections (14 members with 3-5 recent visits and exactly 2 shared sessions -> proto-dyads)
    for em_i in range(14):
        mid = f"DEMO_EMERG_{em_i}"
        slot_a = cluster_slots[em_i % len(cluster_slots)][0]
        for s in by_slot[slot_a][-2:]:
            book(mid, s)
        slot_b = offpeak_slots[(em_i + 2) % len(offpeak_slots)]
        for s in by_slot[slot_b][-2:]:
            book(mid, s)

    # 7. New Entrants (18 members with 1-2 recent visits in the last 18 days)
    recent_18d = [s for s in past_sessions if 1 <= (AS_OF - s["dt"]).days <= 18]
    for n_i in range(18):
        mid = f"DEMO_NEW_{n_i}"
        visits = 1 if n_i % 2 == 0 else 2
        for v in range(visits):
            if recent_18d:
                book(
                    mid,
                    recent_18d[(n_i * 5 + v * 7) % len(recent_18d)],
                    pass_name="Intro 3-Pack",
                    booking_source="Direct Web",
                )

    # 8. Dormant Historical Members (18 members last seen 100-175 days ago; half Instructor_A devotees)
    old_sessions = [s for s in past_sessions if 100 <= (AS_OF - s["dt"]).days <= 175]
    for dor_i in range(18):
        mid = f"DEMO_DORM_{dor_i}"
        inst_pool = [s for s in old_sessions if s["instructor_id"] == "Instructor_A"] if dor_i < 10 else old_sessions
        for k in range(5):
            if inst_pool:
                book(mid, inst_pool[(dor_i * 3 + k * 4) % len(inst_pool)])

    # 9. Background steady-state off-peak regulars (fills off-peak sessions to realistic ~54-58% studio utilisation)
    for bg_i in range(24):
        mid = f"DEMO_REG_{bg_i}"
        slot_p = offpeak_slots[bg_i % len(offpeak_slots)]
        for s in by_slot[slot_p]:
            if rng.random() < 0.48:
                book(mid, s)
        book(mid, by_slot[slot_p][-1])

    # 10. Third-party aggregator visitors (ClassPass & Wellhub):
    #     - 12 pure third-party visitors who attended steadily until 24d ago, then
    #       experienced a simulated aggregator inventory drop in the last 3 weeks
    #       (while direct members stayed steady) so channel-disruption guards fire cleanly.
    #     - 3 third-party visitors who converted to Direct Membership mid-window.
    agg_slots = [2, 5, 11, 14]
    agg_candidates_early = [
        s for s in past_sessions
        if int(s["slot_idx"]) in agg_slots and 24 <= (AS_OF - s["dt"]).days <= 165
    ]
    for ag_i in range(12):
        mid = f"DEMO_AGG_{ag_i}"
        src = "ClassPass" if ag_i < 9 else "Wellhub"
        p_label = "ClassPass Drop-In" if ag_i < 9 else "Wellhub Partner Visit"
        for k in range(10):
            if agg_candidates_early:
                s = agg_candidates_early[(ag_i * 5 + k * 7) % len(agg_candidates_early)]
                book(mid, s, pass_name=p_label, booking_source=src)

    # 3 converted third-party -> direct members
    agg_recent_21d = [
        s for s in past_sessions
        if int(s["slot_idx"]) in offpeak_slots and 1 <= (AS_OF - s["dt"]).days <= 21
    ]
    for cv_i in range(3):
        mid = f"DEMO_AGG_CONV_{cv_i}"
        for k in range(3):
            if agg_candidates_early:
                s = agg_candidates_early[(cv_i * 11 + k * 4) % len(agg_candidates_early)]
                book(mid, s, pass_name="ClassPass Drop-In", booking_source="ClassPass")
        for k in range(3):
            if agg_recent_21d:
                s = agg_recent_21d[(cv_i * 3 + k * 5) % len(agg_recent_21d)]
                book(mid, s, pass_name="Monthly Unlimited Membership", booking_source="Direct App")

    # 11. Add 2 synthetic duplicate accounts (same synthetic email on two IDs) in recent sessions with open spots
    open_recent = [s for s in reversed(past_sessions) if len(s["members"]) < CAPACITY]
    if len(open_recent) >= 2:
        book(
            "DEMO_DUP_ACCOUNT_1",
            open_recent[0],
            email_override="demo.duplicate.one@example.invalid",
            name_override="Taylor Duplicate",
            pass_name="10-Class Pack",
            booking_source="Direct Web",
        )
        book(
            "DEMO_DUP_ACCOUNT_2",
            open_recent[1],
            email_override="demo.duplicate.one@example.invalid",
            name_override="Taylor Duplicate",
            pass_name="10-Class Pack",
            booking_source="Direct Web",
        )

    # 12. Realistic cancellations (~3%) so cancellation audit sees live status variance
    for c_i in range(25):
        s = past_sessions[(c_i * 19) % len(past_sessions)]
        sdt: datetime = s["dt"]  # type: ignore[assignment]
        mid = f"DEMO_EMB_0_{c_i % 6}"
        rows.append({
            "member_id": mid,
            "full_name": get_name(mid),
            "email": f"{mid.lower()}@example.invalid",
            "session_id": s["session_id"],
            "session_start": sdt.isoformat(),
            "booked_at": (sdt - timedelta(days=4)).isoformat(),
            "instructor_id": s["instructor_id"],
            "class_type": s["class_type"],
            "pass_name": "Monthly Unlimited Membership",
            "booking_source": "Direct App",
            "status": "cancelled",
            "capacity": CAPACITY,
            "venue_id": "demo_studio_01",
        })

    rng.shuffle(rows)
    return rows


def write_demo_csv(output_path: Path | None = None) -> Path:
    path = output_path or (Path(__file__).parent / "demo_studio.csv")
    rows = generate_demo_rows()
    fieldnames = [
        "member_id",
        "full_name",
        "email",
        "session_id",
        "session_start",
        "booked_at",
        "instructor_id",
        "class_type",
        "pass_name",
        "booking_source",
        "status",
        "capacity",
        "venue_id",
    ]
    with path.open("w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=fieldnames)
        writer.writeheader()
        writer.writerows(rows)
    return path


if __name__ == "__main__":
    out = write_demo_csv()
    print(f"Wrote synthetic demo dataset to {out}")
