"""
synq-mcp: Open-Source Experience & Relationship Intelligence MCP Server
=======================================================================
Exposes SYNQ's read-only diagnostic engine to Claude (Desktop / Code / Web)
and ChatGPT over MCP (`stdio` and `streamable-http` transports).

Privacy & Honesty Invariants:
  - Member IDs are pseudonymised (`M_<10hex>`) and PII columns are stripped
    before any record enters tool outputs.
  - Observational co-attendance proxies are never overstated as proof of
    friendship or causal lift; thin/unverified datasets are explicitly gated.
"""

from __future__ import annotations

import argparse
import json
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List, Optional

from mcp.server.fastmcp import FastMCP

from synq_mcp import __version__
from synq_mcp.analytics import (
    analyze_instructor_dependency as _analyze_instructor_dependency,
    audit_capacity_and_onboarding as _audit_capacity_and_onboarding,
    compare_period_snapshots as _compare_period_snapshots,
    generate_weekly_operator_brief as _generate_weekly_operator_brief,
    identify_room_gravity_and_schedule_fixes as _identify_room_gravity_and_schedule_fixes,
    model_growth_without_expansion as _model_growth_without_expansion,
    size_causal_pilot_from_roster as _size_causal_pilot_from_roster,
)
from synq_mcp.core.event_graph import ensure_utc
from synq_mcp.core.rct_power import RCTPowerCalculator
from synq_mcp.data.dataset import BookingDataset, inspect_csv_schema
from synq_mcp.demo import DEMO_AS_OF_ISO, DEMO_CSV_PATH
from synq_mcp.state.member_state import MemberStateEngine, OrthogonalMemberState
from synq_mcp.state.position_projection import (
    CommunityPosition,
    RosterPositionSummary,
    project_roster_positions,
)

SERVER_INSTRUCTIONS = """
You are connected to synq-mcp, SYNQ's open-source Experience & Relationship Intelligence
operating system for membership and community-based businesses (studios, gyms, private clubs,
racquet/golf clubs, coworking spaces, wellness venues, cohorts, and recurring hospitality).

Rules when presenting SYNQ outputs to operators:
1. Never invent member names or claim co-attendance proves friendship. Co-attendance is an
   observable proxy for recurring familiarity.
2. Always distinguish observed diagnostic metrics (utilisation, community positions,
   host/instructor dependency, period deltas) from illustrative modelled revenue scenarios
   or verified causal attribution.
3. Respect honesty guard states (`Insufficient data`, `No verified attendance`, `Dormant`),
   `may_claim_relationship_loss=False`, `direct_outreach_blocked=True` (third-party aggregators
   like ClassPass/Wellhub/OTAs), and `AGGREGATOR_CHANNEL_DISRUPTION` alerts.
4. Keep clear separation between what is free & local in `synq-mcp` (10 tools covering full
   diagnosis, Room Gravity schedule fixes, capped weekly floor briefs, and period tracking)
   vs commercial SYNQ offerings (hands-on FDE sprints, live bidirectional PMS automation,
   real-time forward-roster Familiarity Routing, 7-gate automated dispatch, and RCT pilots).
""".strip()

METHODOLOGY_RESOURCE = """
# SYNQ Case Study 004 Methodology & Free Operator Operating System

## Universal Membership & Community Architecture (2-Layer Engine)
Works on any recurring attendance or check-in export (fitness studios, gyms, private clubs,
padel/tennis/golf clubs, coworking, wellness/recovery, cohorts, hospitality):

- **Layer 1 (Canonical Orthogonal Member State):**
  Computes five independent dimensions per pseudonymised member (`M_<10hex>`):
  1. `maturity`: verified visits, active weeks, tenure, recency, evidence tier
  2. `social`: active recurring ties (30d decay, >=3 co-attendances), proto-dyads, latent ties,
     group peer-opportunity sessions, Ronald Burt structural constraint, and hub centrality
  3. `trajectory`: true median inter-visit interval, sample CV, cadence gap ratio, 30d vs 60d
     velocity delta, schedule diversification, and future-booking holiday immunity
  4. `staff`: primary host/instructor and raw exclusivity ratio (when host column exists)
  5. `provenance`: direct membership/pack vs third-party aggregator (ClassPass, Wellhub, OTAs),
     chronological third-party->direct conversion, direct-outreach rights block, and weekly
     channel-disruption protection

- **Layer 2 (Case Study 004 Community Positions + Honesty Guards):**
  1. **New entrant** — early-stage (1-2 visits, active); focus on room gravity.
  2. **Socially isolated** — active regular with 0 active/proto ties despite group exposure.
  3. **Emerging connections** — active member with 1 active tie or proto-dyad(s) to consolidate.
  4. **Socially embedded** — active mature regular (>=6 visits, >=3 weeks, >=2 active ties);
     preserve routines and suppress unnecessary outreach.
  5. **Attendance drift** — established member showing cadence rupture or velocity collapse
     (excluding future-booked holidays, benign schedule expansion, and channel disruptions).
  6. **At-risk anchor** — central community hub whose own attendance is drifting or absent.
  - **Honesty Guard States:** `Dormant`, `No verified attendance`, `Insufficient data`
    (including third-party aggregator pauses overlapping a verified channel disruption).

## Commercial Boundary
- **Open-Source (`synq-mcp`, Apache 2.0, £0 forever):** 10 local tools — full diagnosis,
  universal aggregator & channel-disruption guard, Room Gravity landing pads & schedule fixes,
  capped weekly operator floor brief, period-over-period progress tracking, financial scenario
  modelling, and RCT power sizing.
- **Commercial SYNQ (FDE Sprints / Pro Licence):** Hands-on 2-4 week FDE rollout, live
  bidirectional PMS/CRM sync, real-time forward-roster Familiarity Routing, 7-gate automated
  brand-safe dispatch, V3 vertical calibration, and pre-registered causal pilot attribution.
""".strip()


@dataclass
class _LoadedSession:
    dataset: BookingDataset
    states: Dict[str, OrthogonalMemberState]
    graph: Dict[str, Any]
    summary: RosterPositionSummary


def create_server(
    *,
    host: str = "127.0.0.1",
    port: int = 8000,
    stateless_http: bool = False,
) -> FastMCP:
    """Create and configure a FastMCP server instance with all diagnostic tools & prompts."""
    mcp = FastMCP(
        name="synq-mcp",
        instructions=SERVER_INSTRUCTIONS,
        host=host,
        port=port,
        stateless_http=stateless_http,
    )

    sessions: Dict[str, _LoadedSession] = {}

    def _get_session(dataset_id: str) -> _LoadedSession:
        sess = sessions.get(dataset_id)
        if sess is None:
            loaded_keys = sorted(sessions.keys())
            raise ValueError(
                f"No dataset loaded under dataset_id='{dataset_id}'. "
                f"Loaded datasets: {loaded_keys}. Call `load_and_audit_bookings(source='demo')` "
                f"or pass a local CSV/SQLite path first."
            )
        return sess

    @mcp.resource("synq://methodology/case-study-004")
    def methodology_resource() -> str:
        """Reference guide for SYNQ's 2-layer architecture, 6 community positions, and honesty guards."""
        return METHODOLOGY_RESOURCE

    @mcp.tool()
    def inspect_csv_headers(csv_path: str) -> str:
        """
        Inspect a local CSV export's column names and inferred types WITHOUT returning raw PII values.
        Use this before `load_and_audit_bookings` when working with a custom export format.
        """
        info = inspect_csv_schema(csv_path)
        return json.dumps(info, indent=2)

    @mcp.tool()
    def load_and_audit_bookings(
        source: str = "demo",
        dataset_id: str = "active",
        preset: Optional[str] = None,
        column_map: Optional[Dict[str, str]] = None,
        sqlite_table: str = "bookings",
        as_of_iso: Optional[str] = None,
        excluded_domains: Optional[List[str]] = None,
        write_local_lookup_path: Optional[str] = None,
        pseudonymise_instructors: bool = False,
    ) -> str:
        """
        Load a booking/attendance dataset locally, strip & pseudonymise all member PII by default,
        compute the co-attendance graph + Layer-1/2 member states, and return the full data audit.

        Args:
          source: 'demo' (bundled 100% synthetic 8-bed studio), or path to a local CSV or SQLite file.
          dataset_id: Session key for referencing this dataset in follow-up tools (default 'active').
          preset: Optional booking platform preset ('bsport', 'mindbody', 'glofox', 'mariana_tek', 'momence').
          column_map: Optional dict mapping canonical names (member_id, session_id, session_start,
                      instructor_id, class_type, status, capacity_limit, amount_paid) to source headers.
          sqlite_table: Table name or SELECT query when `source` points to a SQLite database.
          as_of_iso: Optional ISO-8601 UTC cutoff timestamp (rows strictly after as_of become future bookings).
          excluded_domains: Optional staff email domains to exclude (e.g. ['yourstudio.com']).
          write_local_lookup_path: Optional local file path where a token->raw_member_id lookup CSV is saved
                                   strictly on disk (never returned over MCP).
          pseudonymise_instructors: If True, also hashes instructor IDs (`I_<10hex>`).
        """
        excl = tuple(excluded_domains or ())
        src_clean = source.strip()

        if src_clean.lower() in {"demo", "demo_studio", "demo_studio.csv"}:
            eff_as_of = ensure_utc(as_of_iso) if as_of_iso else ensure_utc(DEMO_AS_OF_ISO)
            ds = BookingDataset.from_csv(
                DEMO_CSV_PATH,
                as_of=eff_as_of,
                excluded_domains=excl,
                pseudonymise_instructors=pseudonymise_instructors,
            )
            source_kind = "bundled_synthetic_demo"
        else:
            p = Path(src_clean).expanduser()
            eff_as_of = ensure_utc(as_of_iso) if as_of_iso else None
            if p.suffix.lower() in {".sqlite", ".sqlite3", ".db"}:
                ds = BookingDataset.from_sqlite(
                    p,
                    table_or_query=sqlite_table,
                    preset=preset,
                    column_map=column_map,
                    as_of=eff_as_of,
                    excluded_domains=excl,
                    pseudonymise_instructors=pseudonymise_instructors,
                )
                source_kind = "local_sqlite"
            else:
                ds = BookingDataset.from_csv(
                    p,
                    preset=preset,
                    column_map=column_map,
                    as_of=eff_as_of,
                    excluded_domains=excl,
                    pseudonymise_instructors=pseudonymise_instructors,
                )
                source_kind = "local_csv"

        states, graph = MemberStateEngine.compute(ds)
        summary = project_roster_positions(states)
        sessions[dataset_id] = _LoadedSession(dataset=ds, states=states, graph=graph, summary=summary)

        local_lookup_written = None
        if write_local_lookup_path:
            count_written = ds.pseudonymiser.write_local_lookup_csv(Path(write_local_lookup_path).expanduser())
            local_lookup_written = {
                "path": str(Path(write_local_lookup_path).expanduser()),
                "tokens_written": count_written,
                "note": "Stored locally on operator disk only; raw identities are never returned over MCP.",
            }

        result = {
            "synq_mcp_version": __version__,
            "dataset_id": dataset_id,
            "source_kind": source_kind,
            "column_mapping_used": ds.column_mapping_used,
            "audit": ds.audit_summary(),
            "channel_health": graph.get("channel_health"),
            "local_lookup_export": local_lookup_written,
            "next_recommended_tools": [
                "generate_weekly_operator_brief",
                "identify_room_gravity_and_schedule_fixes",
                "map_community_positions",
                "audit_capacity_and_onboarding",
                "analyze_instructor_dependency",
                "compare_period_snapshots",
                "model_growth_without_expansion",
                "size_causal_pilot",
            ],
        }
        return json.dumps(result, indent=2)

    @mcp.tool()
    def map_community_positions(
        dataset_id: str = "active",
        position_filter: Optional[str] = None,
        include_members: bool = True,
        max_members: int = 50,
    ) -> str:
        """
        Return the 100% roster breakdown across the 6 Case Study 004 Community Positions
        plus SYNQ-ELIG-001 honesty guard states, network topology summary, and member-level
        Layer-1 orthogonal state proof.

        Args:
          dataset_id: Loaded dataset key (default 'active').
          position_filter: Optional exact position name to filter member list
                           (e.g. 'At-risk anchor', 'Attendance drift', 'Socially isolated').
          include_members: Include pseudonymised member-level records (default True).
          max_members: Maximum member records to return (default 50).
        """
        sess = _get_session(dataset_id)
        summary_dict = sess.summary.to_dict(include_members=False)
        struct = sess.graph.get("structural_network") or {}

        assessments = sess.summary.assessments
        if position_filter:
            pf = position_filter.strip().lower()
            assessments = [a for a in assessments if a.position.value.lower() == pf]

        out: Dict[str, Any] = {
            "dataset_id": dataset_id,
            **summary_dict,
            "network_topology_summary": {
                "active_ties": len(sess.graph.get("active_ties", [])),
                "proto_dyads": len(sess.graph.get("proto_dyads", [])),
                "latent_ties": len(sess.graph.get("latent_ties", [])),
                "contacts": len(sess.graph.get("contacts", [])),
                "communities_detected": struct.get("communities_detected"),
                "mean_burt_constraint": struct.get("mean_burt_constraint"),
                "mean_effective_size": struct.get("mean_effective_size"),
                "roster_adjusted_closure": struct.get("roster_adjusted_closure"),
                "interpretation_note": (
                    "Observable co-attendance ties only—proxy for recurring familiarity, "
                    "not verified friendships or psychological belonging."
                ),
            },
            "channel_health": sess.graph.get("channel_health"),
        }
        if include_members:
            out["filtered_member_count"] = len(assessments)
            out["members"] = [a.to_dict(include_orthogonal=True) for a in assessments[: max(1, min(max_members, 250))]]
            out["members_truncated"] = len(assessments) > max(1, min(max_members, 250))
        return json.dumps(out, indent=2)

    @mcp.tool()
    def audit_capacity_and_onboarding(
        dataset_id: str = "active",
        default_capacity: Optional[int] = None,
    ) -> str:
        """
        Audit physical capacity utilisation (avg occupied spots/beds, peak vs off-peak fill,
        strongest & underutilised recurring slots) and the visits 1-2 / 3-9 / 10+ progression funnel.
        """
        sess = _get_session(dataset_id)
        res = _audit_capacity_and_onboarding(sess.dataset, sess.states, default_capacity=default_capacity)
        return json.dumps({"dataset_id": dataset_id, **res}, indent=2)

    @mcp.tool()
    def analyze_instructor_dependency(
        dataset_id: str = "active",
        exclusive_threshold: float = 0.75,
        dependency_threshold: float = 0.20,
        min_visits_floor: int = 3,
        min_clients_for_analysis: int = 5,
    ) -> str:
        """
        Quantify 'Artist vs. Brand' key-person instructor dependency and churn variance.
        All policy thresholds are configurable.
        """
        sess = _get_session(dataset_id)
        res = _analyze_instructor_dependency(
            sess.dataset,
            sess.states,
            sess.summary,
            exclusive_threshold=exclusive_threshold,
            dependency_threshold=dependency_threshold,
            min_visits_floor=min_visits_floor,
            min_clients_for_analysis=min_clients_for_analysis,
        )
        return json.dumps({"dataset_id": dataset_id, **res}, indent=2)

    @mcp.tool()
    def model_growth_without_expansion(
        baseline_annual_revenue: float,
        currency: str = "GBP",
        dataset_id: Optional[str] = "active",
        default_capacity: Optional[int] = None,
    ) -> str:
        """
        Run the Case Study 004 percentage-based 'Growth without expansion' financial sensitivity
        model on an operator's baseline annual revenue (conservative / central / upside bands),
        separating human-led onboarding from incremental automated routing lift.
        """
        util_pct: Optional[float] = None
        avg_cap: Optional[float] = None
        if dataset_id and dataset_id in sessions:
            cap_res = _audit_capacity_and_onboarding(
                sessions[dataset_id].dataset,
                sessions[dataset_id].states,
                default_capacity=default_capacity,
            )
            util_pct = cap_res["capacity"].get("avg_utilisation_pct")
            avg_cap = cap_res["capacity"].get("avg_capacity")

        res = _model_growth_without_expansion(
            baseline_annual_revenue=baseline_annual_revenue,
            currency=currency,
            current_utilisation_pct=util_pct,
            avg_capacity=avg_cap,
        )
        return json.dumps(res, indent=2)

    @mcp.tool()
    def size_causal_pilot(
        dataset_id: Optional[str] = "active",
        baseline_outcome_rate: float = 0.20,
        expected_relative_lift: float = 0.50,
        target_power: float = 0.80,
        custom_cohort_size: Optional[int] = None,
    ) -> str:
        """
        Calculate exact statistical power and Minimum Detectable Effect (MDE) for a controlled
        two-arm pilot using either the loaded dataset's actual eligible cohorts or a custom cohort size.
        """
        if custom_cohort_size is not None:
            res = RCTPowerCalculator.calculate_statistical_power(
                cohort_size=custom_cohort_size,
                baseline_rate=baseline_outcome_rate,
                expected_relative_lift=expected_relative_lift,
                target_power=target_power,
            )
            return json.dumps(res, indent=2)

        sess = _get_session(dataset_id or "active")
        res = _size_causal_pilot_from_roster(
            sess.summary,
            baseline_outcome_rate=baseline_outcome_rate,
            expected_relative_lift=expected_relative_lift,
            target_power=target_power,
        )
        return json.dumps({"dataset_id": dataset_id or "active", **res}, indent=2)

    @mcp.tool()
    def generate_weekly_operator_brief(
        dataset_id: str = "active",
        max_actions: int = 15,
        default_capacity: Optional[int] = None,
    ) -> str:
        """
        Generate a capped, brand-safe weekly floor action brief prioritised across:
        (1) At-risk anchor hubs, (2) New entrants matched to top Room Gravity landing-pad slots,
        (3) Attendance drift regulars, and (4) Socially isolated / single-host dependent regulars.

        Hard guards automatically suppress Socially embedded regulars, future-booked holidays,
        third-party aggregator visitors (ClassPass/Wellhub/OTAs), and channel-disruption pauses.
        """
        sess = _get_session(dataset_id)
        res = _generate_weekly_operator_brief(
            sess.dataset,
            sess.states,
            sess.summary,
            sess.graph,
            max_actions=max_actions,
            default_capacity=default_capacity,
        )
        return json.dumps({"dataset_id": dataset_id, **res}, indent=2)

    @mcp.tool()
    def identify_room_gravity_and_schedule_fixes(
        dataset_id: str = "active",
        default_capacity: Optional[int] = None,
        min_sessions: int = 3,
    ) -> str:
        """
        Score recurring timetable/event slots by Room Gravity (regular density × tie density × open space)
        to surface top Landing Pad slots for newcomers/isolated regulars, Visit-1 onboarding leakage slots,
        chronic underutilised slots, and third-party aggregator-heavy conversion opportunities.
        """
        sess = _get_session(dataset_id)
        res = _identify_room_gravity_and_schedule_fixes(
            sess.dataset,
            sess.states,
            sess.summary,
            default_capacity=default_capacity,
            min_sessions=min_sessions,
        )
        return json.dumps({"dataset_id": dataset_id, **res}, indent=2)

    @mcp.tool()
    def compare_period_snapshots(
        dataset_id: str = "active",
        split_date_iso: Optional[str] = None,
        baseline_dataset_id: Optional[str] = None,
        default_capacity: Optional[int] = None,
    ) -> str:
        """
        Track operational progress over time by comparing either two loaded datasets
        (`baseline_dataset_id` vs `dataset_id`) OR splitting the active dataset chronologically
        at `split_date_iso` (defaults to the observed window midpoint).
        Reports utilisation, Visit-1->2 progression, Socially embedded share, drift/anchor counts,
        third-party->direct conversion, and host dependency deltas (descriptive, not causal).
        """
        sess = _get_session(dataset_id)
        base_sess = _get_session(baseline_dataset_id) if baseline_dataset_id else None
        res = _compare_period_snapshots(
            sess.dataset,
            sess.states,
            sess.summary,
            sess.graph,
            baseline_dataset=base_sess.dataset if base_sess else None,
            baseline_states=base_sess.states if base_sess else None,
            baseline_summary=base_sess.summary if base_sess else None,
            baseline_graph=base_sess.graph if base_sess else None,
            split_date_iso=split_date_iso,
            default_capacity=default_capacity,
        )
        return json.dumps({"dataset_id": dataset_id, **res}, indent=2)

    # ------------------------------------------------------------------
    # Built-in MCP Prompts
    # ------------------------------------------------------------------

    @mcp.prompt()
    def run_monday_operator_brief(source: str = "demo") -> str:
        """Produce a practical Monday morning retention & floor execution brief (15-minute routine)."""
        return (
            f"Prepare a practical Monday morning operator floor brief on source='{source}':\n"
            f"1. Call `load_and_audit_bookings(source='{source}')` and flag any data-quality or channel-disruption alerts.\n"
            f"2. Call `generate_weekly_operator_brief(max_actions=15)` to get the prioritised, brand-safe action queue.\n"
            f"3. Call `identify_room_gravity_and_schedule_fixes()` to highlight top Landing Pad slots and Visit-1 leakage.\n"
            f"4. Call `compare_period_snapshots()` to show recent trajectory vs prior period.\n"
            f"Present a crisp 1-page Monday operating checklist with exact suppression counts, "
            f"human hospitality cues (zero jargon, zero peer-naming), and timetable fixes."
        )

    @mcp.prompt()
    def run_case_study_004_diagnosis(
        source: str = "demo",
        baseline_annual_revenue: str = "110000",
    ) -> str:
        """Run a full Case Study 004 diagnostic walkthrough and produce an executive brief."""
        return (
            f"Run a complete SYNQ Case Study 004 diagnostic on source='{source}':\n"
            f"1. Call `load_and_audit_bookings(source='{source}')` and report any data quality or duplicate identity flags.\n"
            f"2. Call `map_community_positions()` and summarise the 6 Community Positions plus any honesty guard states.\n"
            f"3. Highlight the top At-risk anchor and Attendance drift member tokens with their Layer-1 evidence.\n"
            f"4. Call `audit_capacity_and_onboarding()` and `analyze_instructor_dependency()`.\n"
            f"5. Call `model_growth_without_expansion(baseline_annual_revenue={baseline_annual_revenue})` and `size_causal_pilot()`.\n"
            f"Present a concise executive brief that strictly separates observed diagnostics from illustrative modelled scenarios, "
            f"and explains what requires a human-led FDE sprint vs a controlled automated pilot."
        )

    @mcp.prompt()
    def board_capacity_audit(
        source: str = "demo",
        baseline_annual_revenue: str = "500000",
    ) -> str:
        """Produce a CFO/board-ready 'Growth without expansion' capacity and contribution memo."""
        return (
            f"Prepare a CFO-ready 'Growth without expansion' capacity memo on source='{source}' "
            f"using baseline_annual_revenue={baseline_annual_revenue}:\n"
            f"1. Load via `load_and_audit_bookings(source='{source}')`.\n"
            f"2. Run `audit_capacity_and_onboarding()`, `analyze_instructor_dependency()`, and "
            f"`model_growth_without_expansion(baseline_annual_revenue={baseline_annual_revenue})`.\n"
            f"3. Summarise baseline utilisation, peak vs off-peak headroom, key-person instructor concentration, "
            f"conservative vs central Year-1 cash & contribution, and explicit non-causal validation requirements."
        )

    @mcp.prompt()
    def design_causal_pilot(source: str = "demo") -> str:
        """Assess statistical power and MDE before launching an automated familiarity or retention pilot."""
        return (
            f"Design a statistically defensible causal pilot for source='{source}':\n"
            f"1. Call `load_and_audit_bookings(source='{source}')` and `map_community_positions(include_members=False)`.\n"
            f"2. Call `size_causal_pilot()` to evaluate actual familiarity-routing and retention cohort power.\n"
            f"3. State clearly whether this single venue is powered to detect a realistic +10-15pp lift or whether "
            f"multi-site pooling / longer accrual is required, and outline recommended control-arm design."
        )

    return mcp


mcp = create_server()


def main(argv: Optional[List[str]] = None) -> None:
    parser = argparse.ArgumentParser(
        prog="synq-mcp",
        description="SYNQ Experience & Relationship Intelligence diagnostic MCP server.",
    )
    parser.add_argument(
        "--transport",
        choices=("stdio", "streamable-http", "sse"),
        default="stdio",
        help="MCP transport protocol (default: stdio for Claude Desktop/Code/Cursor).",
    )
    parser.add_argument("--host", default="127.0.0.1", help="Bind host for HTTP/SSE transport.")
    parser.add_argument("--port", type=int, default=8000, help="Bind port for HTTP/SSE transport.")
    parser.add_argument(
        "--stateless-http",
        action="store_true",
        help="Enable stateless Streamable HTTP mode for horizontally scaled cloud deployments.",
    )
    args = parser.parse_args(argv)

    server = create_server(host=args.host, port=args.port, stateless_http=args.stateless_http)
    server.run(transport=args.transport)


if __name__ == "__main__":
    main()
