# `synq-mcp`

**Growth without expansion — open-source Experience & Relationship Intelligence for membership and community businesses (Claude & ChatGPT).**

`synq-mcp` is a local, zero-cost [Model Context Protocol (MCP)](https://modelcontextprotocol.io) server (`Apache-2.0`) that gives **any** membership or community-based business—fitness studios, gyms, private clubs, padel/tennis/golf clubs, coworking spaces, wellness/recovery venues, cohorts, and recurring hospitality—a complete **10-tool retention operating system** inside Claude or ChatGPT, with **default-on PII pseudonymisation** so raw member names, emails, and phone numbers never leave your machine.

---

## 60-Second Quickstart (Try on the Bundled Synthetic Demo Venue)

### 1. Run with `uvx` (or `pip install synq-mcp`)

**Claude Desktop** (`claude_desktop_config.json`):
```json
{
  "mcpServers": {
    "synq": {
      "command": "uvx",
      "args": ["synq-mcp"]
    }
  }
}
```

**Claude Code:**
```bash
claude mcp add synq -- uvx synq-mcp
```

**Remote / ChatGPT Connectors (Streamable HTTP):**
```bash
synq-mcp --transport streamable-http --host 127.0.0.1 --port 8000
```

### 2. Ask Claude or ChatGPT:
> *"Load the SYNQ demo venue and run my Monday morning operator brief, Room Gravity schedule fixes, and a full Case Study 004 diagnosis with a £110,000 baseline revenue."*

Or point it at your own local CSV / SQLite attendance export:
> *"Inspect `/path/to/bookings.csv`, load it locally, generate this week's capped floor action brief, highlight Visit-1 leakage slots, and compare our last 90 days vs prior 90 days."*

---

## Universal Input Schema (Any Membership or Community Business)

Only **3 columns** are strictly required:
* `member_id` *(also auto-maps `participant_id`, `client_id`, `guest_id`, `subscriber_id`, `user_id`, `attendee_id`, `account_id`)*
* `session_id` *(also auto-maps `class_id`, `event_id`, `gathering_id`, `tee_time_id`, `court_session_id`, `meeting_id`, `occurrence_id`)*
* `session_start` *(ISO-8601 timestamp; also auto-maps `start_time`, `event_start`, `checkin_time`, `date_start`)*

Optional columns (`instructor_id`/`host_id`/`facilitator_id`, `class_type`/`event_type`/`format`, `pass_name`/`tier`/`membership_type`, `booking_source`/`channel`, `status`, `capacity`/`seats`, `amount_paid`, `booked_at`, `venue_id`/`club_name`) progressively unlock Room Gravity landing pads, third-party aggregator protection, *Artist vs. Brand* key-person dependency, and utilisation audits.

Built-in column presets are included for **bsport**, **Mindbody**, **Glofox**, **Mariana Tek**, and **Momence**, plus automatic alias matching for generic club, racquet, coworking, and community exports.

---

## Privacy, Aggregator & Epistemic Guardrails

* **Zero raw PII to the LLM:** Every `member_id` is mapped to a salted SHA-256 session token (`M_<10hex>`) and all name/email/phone columns are stripped in memory before any JSON enters tool responses. Duplicate-identity detection runs pre-strip and emits token pairs only.
* **Local-only key export:** Pass `write_local_lookup_path="/path/to/local_key.csv"` to resolve flagged tokens internally on disk without ever exposing identities to Claude or ChatGPT.
* **Universal third-party aggregator & channel-disruption guard:** Automatically separates direct memberships/packs from third-party aggregators and marketplaces (**ClassPass, Wellhub/Gympass, Urban Sports Club, Hussle, OnePass, Deskpass, OTAs**) while keeping them in physical room capacity and peer-exposure graphs. Third-party-only visitors are **blocked from direct outreach by default** (`direct_outreach_blocked=True`), and if third-party volume suddenly drops `>=40%` while direct memberships hold steady, `AGGREGATOR_CHANNEL_DISRUPTION` suppresses false individual churn alerts.
* **Honesty guards (`SYNQ-ELIG-001`):** Thin, unverified (`booked`-only), channel-disrupted, or dormant records are explicitly surfaced under guard states (`Insufficient data`, `No verified attendance`, `Dormant`). Co-attendance is treated strictly as an observable proxy for recurring familiarity—never overstated as proof of friendship or causal lift.

---

## 10 MCP Tools & 4 Prompts Included (Free Forever, Apache 2.0)

| Tool | What It Computes |
| :--- | :--- |
| `inspect_csv_headers` | Inspects CSV headers & inferred types without returning raw PII values. |
| `load_and_audit_bookings` | Loads `"demo"`, CSV, or read-only SQLite; pseudonymises PII; audits duplicates, channel health, third-party aggregator mix & channel disruptions. |
| `map_community_positions` | 100% roster breakdown across the 6 Case Study 004 positions (*New entrant, Socially isolated, Emerging connections, Socially embedded, Attendance drift, At-risk anchor*) + honesty guards + 5-dimension Layer-1 orthogonal state. |
| `generate_weekly_operator_brief` | Capped, brand-safe Monday floor action brief (anchor rescues, New Entrant landing pads, drift re-embedding, isolated regular intros) with hard suppressions for Socially Embedded regulars, holiday-booked members, and third-party aggregator visitors. |
| `identify_room_gravity_and_schedule_fixes` | Ranks recurring slots by Room Gravity to surface top **Landing Pads**, **Visit-1 Leakage Slots**, **Chronic Dead-Capacity Slots**, and **Aggregator-Heavy Conversion Slots**. |
| `compare_period_snapshots` | Tracks progress over time across two loaded datasets or a chronological split (utilisation, Visit-1→2 progression, embedded share, drift/anchor counts, third-party→direct conversion, host dependency). |
| `audit_capacity_and_onboarding` | Physical capacity utilisation, peak vs off-peak fill, recurring slot health, and visits `1–2` / `3–9` / `10+` progression. |
| `analyze_instructor_dependency` | *Artist vs. Brand* key-person host/instructor exclusivity & lapsed-client variance. |
| `model_growth_without_expansion` | Case Study 004 percentage-based economic sensitivity (conservative / central / upside) separating human-led onboarding from automated routing lift. |
| `size_causal_pilot` | Stdlib-only two-arm statistical power & Minimum Detectable Effect (MDE) sizing on your actual eligible cohorts. |

Built-in MCP Prompts: `run_monday_operator_brief`, `run_case_study_004_diagnosis`, `board_capacity_audit`, `design_causal_pilot`.

---

## Open-Core Boundary (Apache 2.0 vs. Commercial SYNQ)

* **Open-Source (`synq-mcp`, Apache 2.0, £0 forever):** Full local retention operating system — 10 tools covering 6-position diagnosis, universal third-party aggregator & channel-disruption protection, Room Gravity schedule fixes, capped weekly operator floor briefs, period-over-period tracking, financial scenario modelling, and RCT power sizing.
* **Commercial SYNQ (FDE Sprints & Pro Licence — [synq-ei.com/mcp](https://synq-ei.com/mcp)):**
  * **Fixed-Fee FDE Sprint (2–4 weeks):** Hands-on onboarding redesign, operator floor SOPs, staff-led anchor recovery playbooks, and multi-site baselining (50% credited toward Year-1 Pro if activated within 30 days).
  * **SYNQ Pro Licence:** Live bidirectional PMS/CRM sync, real-time *forward-roster* Familiarity Routing, 7-gate automated brand-safe outreach dispatch, V3 vertical calibration, and pre-registered causal experiment attribution.

Ready to turn your local operating system into hands-on floor SOPs or live automated routing? **[Book a 30-minute Commercial Diagnostic Review →](https://synq-ei.com/mcp#book)**
