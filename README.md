# `synq-mcp`

**Growth without expansion — open-source Experience & Relationship Intelligence for Claude and ChatGPT.**

`synq-mcp` is a local, read-only [Model Context Protocol (MCP)](https://modelcontextprotocol.io) server that lets fitness studios, private clubs, wellness venues, and hospitality operators diagnose their own booking/attendance data inside **Claude** or **ChatGPT**—with **default-on PII pseudonymisation** so raw member names, emails, and phone numbers never leave your machine.

---

## 60-Second Quickstart (Try on the Bundled Synthetic Demo Studio)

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
> *"Load the SYNQ demo studio and run a full Case Study 004 diagnosis with a £110,000 baseline revenue."*

Or point it at your own local CSV / SQLite booking export:
> *"Inspect `/path/to/bookings.csv`, load it with the `bsport` preset, map our 6 community positions, audit capacity utilisation and instructor dependency, and size a controlled causal pilot."*

---

## Minimum Input Schema

Only **3 columns** are strictly required:
* `member_id`
* `session_id`
* `session_start` *(ISO-8601 timestamp)*

Optional columns (`instructor_id`, `class_type`, `status`, `capacity`, `amount_paid`, `booked_at`, `venue_id`) progressively unlock utilisation, onboarding progression, and *Artist vs. Brand* instructor dependency. Built-in column presets are included for **bsport**, **Mindbody**, **Glofox**, **Mariana Tek**, and **Momence**.

---

## Privacy & Epistemic Guardrails

* **Zero raw PII to the LLM:** Every `member_id` is mapped to a salted SHA-256 session token (`M_<10hex>`) and all name/email/phone columns are stripped before any data enters tool responses. Duplicate-identity detection runs in memory pre-strip and emits pseudonymised token pairs only.
* **Local-only key export:** Pass `write_local_lookup_path="/path/to/local_key.csv"` to resolve flagged tokens internally on disk without ever exposing identities to Claude or ChatGPT.
* **Honesty guards (`SYNQ-ELIG-001`):** Thin, unverified (`booked`-only), or dormant records are explicitly surfaced as `Insufficient data`, `No verified attendance`, or `Dormant`. Co-attendance is treated strictly as an observable proxy for familiarity—never overstated as proof of friendship or causal lift.

---

## MCP Tools & Prompts Included

| Tool | What It Computes |
| :--- | :--- |
| `inspect_csv_headers` | Inspects CSV headers & inferred types without returning raw PII values. |
| `load_and_audit_bookings` | Loads `"demo"`, CSV, or read-only SQLite; pseudonymises PII; flags duplicates & evidence reliability. |
| `map_community_positions` | 100% roster breakdown across the 6 Case Study 004 positions (*New entrant, Socially isolated, Emerging connections, Socially embedded, Attendance drift, At-risk anchor*) + honesty guards + Layer-1 orthogonal state. |
| `audit_capacity_and_onboarding` | Physical capacity utilisation, peak vs off-peak fill, recurring slot health, and visits `1–2` / `3–9` / `10+` progression. |
| `analyze_instructor_dependency` | *Artist vs. Brand* key-person exclusivity & churn variance (parameterised thresholds). |
| `model_growth_without_expansion` | Case Study 004 percentage-based economic sensitivity (conservative / central / upside) separating human-led onboarding from automated routing lift. |
| `size_causal_pilot` | Stdlib-only two-arm statistical power & Minimum Detectable Effect (MDE) sizing on your actual eligible cohorts. |

Built-in MCP Prompts: `run_case_study_004_diagnosis`, `board_capacity_audit`, `design_causal_pilot`.

---

## Open-Core Boundary (Apache 2.0 vs. Commercial SYNQ)

* **Open-Source (`synq-mcp`, Apache 2.0):** Read-only diagnosis, 2-layer member position engine, structural topology, utilisation & instructor audits, illustrative financial sensitivity, and RCT power sizing.
* **Commercial SYNQ (FDE Sprints & Pro Licence — [synq-ei.com/mcp](https://synq-ei.com/mcp)):**
  * **Fixed-Fee FDE Sprint (2–4 weeks):** Human-led onboarding redesign, operator floor SOPs, staff-led anchor recovery playbooks, and multi-site financial baselining (50% credited toward Year-1 Pro if activated within 30 days).
  * **SYNQ Pro Licence:** Automated familiarity routing, 7-gate privacy & eligibility release engine, V3 multi-vertical calibration, live bidirectional PMS/dispatch sync, and pre-registered causal experiment attribution.

Ready to turn your local diagnostic into floor SOPs or a controlled multi-site pilot? **[Book a 30-minute Commercial Diagnostic Review →](https://synq-ei.com/mcp#book)**
