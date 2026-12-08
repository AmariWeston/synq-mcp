"""
Booking Provenance, Third-Party Aggregator Protection & Channel-Health Guard
=============================================================================
Pure-Python, vertical-agnostic provenance engine for membership and community
businesses (studios, gyms, private clubs, racquet/golf clubs, coworking spaces,
wellness venues, cohorts, and recurring hospitality).

Solves three critical operational failure modes:
  1. Aggregator Contamination: Separates direct members/pack holders from
     third-party aggregator/marketplace visitors (ClassPass, Wellhub/Gympass,
     Urban Sports Club, Hussle, OnePass, OTAs, Deskpass, Eventbrite, etc.)
     while keeping them in physical room capacity and peer-exposure graphs.
  2. Outreach Rights & Brand Protection: Blocks third-party-only visitors and
     internal/complimentary passes from direct outreach queues by default
     (`direct_outreach_blocked=True`) unless they have converted to a direct
     operator relationship.
  3. Channel-Disruption False Churn: Monitors weekly third-party volume against
     direct-member controls. When an aggregator suddenly drops >=40% while
     direct bookings hold steady, flags `AGGREGATOR_CHANNEL_DISRUPTION` and
     suppresses false individual churn/drift alerts for third-party-only
     visitors.
"""

from __future__ import annotations

from collections import Counter, defaultdict
from dataclasses import asdict, dataclass, field
from datetime import datetime, timedelta
from enum import Enum
from typing import Any, Dict, Iterable, List, Optional, Sequence, Set, Tuple

from synq_mcp.core.event_graph import EventKind, ensure_utc


class BookingOrigin(str, Enum):
    DIRECT_MEMBERSHIP = "DIRECT_MEMBERSHIP"
    DIRECT_PACK_OR_PASS = "DIRECT_PACK_OR_PASS"
    THIRD_PARTY_AGGREGATOR = "THIRD_PARTY_AGGREGATOR"
    COMPLIMENTARY_OR_INTERNAL = "COMPLIMENTARY_OR_INTERNAL"
    UNKNOWN = "UNKNOWN"


AGGREGATOR_ORIGINS = {BookingOrigin.THIRD_PARTY_AGGREGATOR}
DIRECT_ORIGINS = {
    BookingOrigin.DIRECT_MEMBERSHIP,
    BookingOrigin.DIRECT_PACK_OR_PASS,
}

_AGGREGATOR_KEYWORDS: Tuple[str, ...] = (
    "classpass",
    "wellhub",
    "gympass",
    "urban sports",
    "urbansports",
    "hussle",
    "movegb",
    "gymflex",
    "mygym",
    "onepass",
    "one pass",
    "active&fit",
    "active & fit",
    "silversneakers",
    "renew active",
    "fitreserve",
    "peerfit",
    "deskpass",
    "liquidspace",
    "resortpass",
    "expedia",
    "booking.com",
    "viator",
    "getyourguide",
    "groupon",
    "fever",
    "eventbrite",
    "third party",
    "third-party",
    "3rd party",
    "aggregator",
    "marketplace",
    "ota",
    "partner network",
)

_COMPLIMENTARY_KEYWORDS: Tuple[str, ...] = (
    "trainer pass",
    "coach pass",
    "instructor pass",
    "host pass",
    "staff pass",
    "guest pass",
    "member guest",
    "complimentary",
    "comp pass",
    "ambassador",
    "influencer",
    "unpaid",
    "(free)",
    "free pass",
    "free class",
    "migration pass",
    "internal",
    "vip comp",
)

_DIRECT_MEMBERSHIP_KEYWORDS: Tuple[str, ...] = (
    "membership",
    "unlimited",
    "monthly",
    "annual",
    "quarterly",
    "subscription",
    "recurring",
    "retainer",
    "all access",
    "all-access",
    "dedicated desk",
    "resident",
    "founding",
    "autopay",
    "auto-pay",
    "direct debit",
    "club tier",
    "patron",
    "fellow",
)

_DIRECT_PACK_KEYWORDS: Tuple[str, ...] = (
    "pack",
    "block",
    "bundle",
    "credit",
    "drop in",
    "drop-in",
    "single",
    "intro",
    "trial",
    "starter",
    "newcomer",
    "day pass",
    "court booking",
    "tee time",
    "workshop",
    "cohort",
    "course",
    "series",
    "retreat",
    "clinic",
    "private",
    "payg",
    "pay as you go",
    "ticket",
)

_DIRECT_SOURCE_KEYWORDS: Tuple[str, ...] = (
    "direct",
    "website",
    "web",
    "app",
    "mobile app",
    "member portal",
    "portal",
    "front desk",
    "reception",
    "in-house",
    "in house",
    "pos",
    "studio",
    "club",
    "venue",
    "operator",
    "bsport",
    "mindbody",
    "glofox",
    "momence",
    "mariana",
)


def _norm(val: Any) -> str:
    if val is None:
        return ""
    s = str(val).strip()
    return "" if s.lower() in {"nan", "none", "null", "unknown", "unattributed"} else s


def classify_booking_origin(
    pass_name: Optional[str] = None,
    booking_source: Optional[str] = None,
    channel: Optional[str] = None,
    amount_paid: Optional[float] = None,
) -> BookingOrigin:
    """
    Deterministically classify a booking row into a universal BookingOrigin.

    Precedence order prevents third-party aggregator visits or complimentary
    staff/guest passes from being misclassified as direct paying memberships,
    while allowing operator-sold transition packs (e.g. 'ClassPass 4-Pack
    Transition Offer' sold directly via studio checkout) to count as direct.
    """
    p_raw = _norm(pass_name)
    s_raw = _norm(booking_source) or _norm(channel)
    p_low = p_raw.lower()
    s_low = s_raw.lower()
    combined = f"{s_low} {p_low}".strip()

    if not combined:
        return BookingOrigin.UNKNOWN

    # 1. Explicit third-party aggregator / marketplace source or pass
    src_is_agg = any(k in s_low for k in _AGGREGATOR_KEYWORDS)
    pass_is_agg = any(k in p_low for k in _AGGREGATOR_KEYWORDS)
    if src_is_agg:
        return BookingOrigin.THIRD_PARTY_AGGREGATOR
    if pass_is_agg:
        # Handle operator-sold direct conversion packs marketed to aggregator guests
        is_direct_transition = (
            any(k in p_low for k in ("block", "pack", "transition", "convert", "conversion", "direct"))
            and (any(k in s_low for k in _DIRECT_SOURCE_KEYWORDS) or (amount_paid is not None and amount_paid > 0))
        )
        if is_direct_transition:
            return BookingOrigin.DIRECT_PACK_OR_PASS
        return BookingOrigin.THIRD_PARTY_AGGREGATOR

    # 2. Complimentary / internal / guest passes
    if any(k in combined for k in _COMPLIMENTARY_KEYWORDS):
        return BookingOrigin.COMPLIMENTARY_OR_INTERNAL

    # 3. Direct recurring memberships / subscriptions
    if any(k in p_low for k in _DIRECT_MEMBERSHIP_KEYWORDS) or any(
        k in s_low for k in ("membership", "subscription", "recurring")
    ):
        return BookingOrigin.DIRECT_MEMBERSHIP

    # 4. Direct packs, single passes, intro offers, workshops, cohorts
    if any(k in p_low for k in _DIRECT_PACK_KEYWORDS):
        return BookingOrigin.DIRECT_PACK_OR_PASS

    # 5. Explicit direct operator channel fallback
    if any(k in s_low for k in _DIRECT_SOURCE_KEYWORDS):
        return BookingOrigin.DIRECT_PACK_OR_PASS

    return BookingOrigin.UNKNOWN


@dataclass
class SourceTransition:
    from_origin: str
    to_origin: str
    transition_dt: str
    evidence: str


@dataclass
class MemberProvenance:
    member_id: str
    source_classification: str  # Direct | Third-party | Mixed | Complimentary | Unknown
    latest_origin: str
    dominant_origin: str
    direct_visits: int
    third_party_visits: int
    complimentary_visits: int
    unknown_visits: int
    converted_from_third_party: bool
    direct_outreach_blocked: bool
    outreach_block_reason: Optional[str] = None
    channel_disruption_exposed: bool = False
    source_transitions: List[SourceTransition] = field(default_factory=list)

    def to_dict(self) -> Dict[str, Any]:
        return {
            "member_id": self.member_id,
            "source_classification": self.source_classification,
            "latest_origin": self.latest_origin,
            "dominant_origin": self.dominant_origin,
            "direct_visits": self.direct_visits,
            "third_party_visits": self.third_party_visits,
            "complimentary_visits": self.complimentary_visits,
            "unknown_visits": self.unknown_visits,
            "converted_from_third_party": self.converted_from_third_party,
            "direct_outreach_blocked": self.direct_outreach_blocked,
            "outreach_block_reason": self.outreach_block_reason,
            "channel_disruption_exposed": self.channel_disruption_exposed,
            "source_transitions": [asdict(t) for t in self.source_transitions],
        }


@dataclass
class ChannelDisruptionEpisode:
    episode_id: str
    channel: str
    start_week: str
    end_week: str
    baseline_weekly_visits: float
    min_weekly_visits: int
    max_drop_pct: float
    direct_control_drop_pct: float
    relative_decoupling_pct: float
    status: str = "AGGREGATOR_CHANNEL_DISRUPTION"
    summary: str = ""

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


@dataclass
class ChannelHealthReport:
    provenance_available: bool
    total_classified_visits: int
    direct_visits: int
    third_party_visits: int
    complimentary_visits: int
    unknown_visits: int
    direct_visits_share_pct: float
    third_party_visits_share_pct: float
    member_source_counts: Dict[str, int]
    converted_third_party_to_direct_count: int
    third_party_to_direct_conversion_pct: float
    direct_outreach_blocked_count: int
    channel_disruption_active: bool
    disruption_episodes: List[ChannelDisruptionEpisode] = field(default_factory=list)
    affected_member_ids: Set[str] = field(default_factory=set)

    def to_dict(self) -> Dict[str, Any]:
        return {
            "provenance_available": self.provenance_available,
            "total_classified_visits": self.total_classified_visits,
            "direct_visits": self.direct_visits,
            "third_party_visits": self.third_party_visits,
            "complimentary_visits": self.complimentary_visits,
            "unknown_visits": self.unknown_visits,
            "direct_visits_share_pct": self.direct_visits_share_pct,
            "third_party_visits_share_pct": self.third_party_visits_share_pct,
            "member_source_counts": dict(self.member_source_counts),
            "converted_third_party_to_direct_count": self.converted_third_party_to_direct_count,
            "third_party_to_direct_conversion_pct": self.third_party_to_direct_conversion_pct,
            "direct_outreach_blocked_count": self.direct_outreach_blocked_count,
            "channel_disruption_active": self.channel_disruption_active,
            "disruption_episodes": [ep.to_dict() for ep in self.disruption_episodes],
            "disruption_affected_members_count": len(self.affected_member_ids),
        }


def _median(vals: Sequence[float]) -> float:
    if not vals:
        return 0.0
    s = sorted(vals)
    n = len(s)
    mid = n // 2
    if n % 2 == 1:
        return float(s[mid])
    return 0.5 * (float(s[mid - 1]) + float(s[mid]))


def _week_start_iso(dt: datetime) -> str:
    monday = dt.date() - timedelta(days=dt.weekday())
    return monday.isoformat()


def _is_attended_event(ev: Dict[str, Any]) -> bool:
    ek = str(ev.get("event_kind") or "attendance").lower()
    st = str(ev.get("status") or "").lower()
    if ek == EventKind.CANCELLATION.value:
        return False
    if any(bad in st for bad in ("cancel", "no_show", "noshow", "no-show", "absent")):
        return False
    return True


def detect_channel_disruptions(
    events: Iterable[Dict[str, Any]],
    *,
    as_of: Optional[datetime] = None,
    min_baseline_weekly_visits: float = 3.0,
    drop_threshold: float = 0.40,
    relative_decoupling_threshold: float = 0.25,
) -> Tuple[List[ChannelDisruptionEpisode], bool]:
    """
    Compare weekly THIRD_PARTY_AGGREGATOR attendance against concurrent DIRECT
    member/pack control volume. Detects sustained (>=2 week) or trailing-window
    aggregator supply drops (>=40% drop and >=25pp worse than direct controls)
    so channel/inventory changes never trigger false individual churn alerts.
    """
    week_counts: Dict[Tuple[str, str], int] = defaultdict(int)
    week_days: Dict[str, Set[str]] = defaultdict(set)
    all_dts: List[datetime] = []

    for ev in events:
        if not _is_attended_event(ev):
            continue
        dt = ensure_utc(ev.get("parsed_dt"))
        if dt is None:
            continue
        all_dts.append(dt)
        origin = classify_booking_origin(
            pass_name=ev.get("pass_name"),
            booking_source=ev.get("booking_source"),
            amount_paid=ev.get("amount_paid"),
        )
        wk = _week_start_iso(dt)
        week_days[wk].add(dt.date().isoformat())
        if origin in AGGREGATOR_ORIGINS:
            week_counts[(wk, "THIRD_PARTY_AGGREGATOR")] += 1
        elif origin in DIRECT_ORIGINS:
            week_counts[(wk, "DIRECT")] += 1

    if not all_dts:
        return [], False

    min_wk_dt = min(all_dts)
    max_wk_dt = ensure_utc(as_of) if as_of is not None else max(all_dts)
    assert max_wk_dt is not None

    # Build contiguous weekly timeline from first observed week through as_of week
    cur_monday = min_wk_dt.date() - timedelta(days=min_wk_dt.weekday())
    end_monday = max_wk_dt.date() - timedelta(days=max_wk_dt.weekday())
    all_weeks: List[str] = []
    while cur_monday <= end_monday:
        all_weeks.append(cur_monday.isoformat())
        cur_monday += timedelta(days=7)

    if len(all_weeks) < 5:
        return [], False

    agg_series = [float(week_counts.get((w, "THIRD_PARTY_AGGREGATOR"), 0)) for w in all_weeks]
    dir_series = [float(week_counts.get((w, "DIRECT"), 0)) for w in all_weeks]

    if max(agg_series) < min_baseline_weekly_visits:
        return [], False

    active_days_per_week = [float(len(week_days.get(w, set()))) for w in all_weeks if len(week_days.get(w, set())) > 0]
    median_days_per_week = _median(active_days_per_week) if active_days_per_week else 1.0
    min_active_days_gate = max(1, int(round(0.6 * median_days_per_week)))

    flagged: List[Dict[str, Any]] = []
    normal_indices: List[int] = []

    for i, w in enumerate(all_weeks):
        n_days = len(week_days.get(w, set()))
        hist_idx = [j for j in normal_indices if i - 8 <= j < i]
        if len(hist_idx) < 3:
            hist_idx = list(range(max(0, i - 8), i))
        if len(hist_idx) < 3:
            normal_indices.append(i)
            continue

        agg_base = _median([agg_series[j] for j in hist_idx])
        dir_base = _median([dir_series[j] for j in hist_idx])

        agg_v = agg_series[i]
        dir_v = dir_series[i]

        if agg_base < min_baseline_weekly_visits:
            normal_indices.append(i)
            continue

        agg_drop = (agg_base - agg_v) / agg_base
        dir_drop = ((dir_base - dir_v) / dir_base) if dir_base > 0 else 0.0
        rel_gap = agg_drop - dir_drop

        week_has_normal_activity = (n_days >= min_active_days_gate) or (dir_base > 0 and dir_v >= 0.5 * dir_base)
        if week_has_normal_activity and agg_drop >= drop_threshold and rel_gap >= relative_decoupling_threshold:
            flagged.append({
                "idx": i,
                "week": w,
                "agg_v": int(agg_v),
                "agg_base": agg_base,
                "agg_drop_pct": agg_drop * 100.0,
                "dir_drop_pct": dir_drop * 100.0,
                "rel_gap_pct": rel_gap * 100.0,
            })
        else:
            normal_indices.append(i)

    # Coalesce consecutive or <=1-week-gapped flagged weeks into episodes (must persist >=2 weeks)
    episodes: List[ChannelDisruptionEpisode] = []
    if flagged:
        clusters: List[List[Dict[str, Any]]] = [[flagged[0]]]
        for rec in flagged[1:]:
            if rec["idx"] - clusters[-1][-1]["idx"] <= 2:
                clusters[-1].append(rec)
            else:
                clusters.append([rec])

        ep_num = 1
        for cl in clusters:
            if len(cl) < 2:
                continue
            max_drop = max(r["agg_drop_pct"] for r in cl)
            max_rel = max(r["rel_gap_pct"] for r in cl)
            min_v = min(r["agg_v"] for r in cl)
            base_v = round(cl[0]["agg_base"], 1)
            dir_drop_0 = round(cl[0]["dir_drop_pct"], 1)
            episodes.append(
                ChannelDisruptionEpisode(
                    episode_id=f"CDISC-AGG-{ep_num:02d}",
                    channel="THIRD_PARTY_AGGREGATOR",
                    start_week=cl[0]["week"],
                    end_week=cl[-1]["week"],
                    baseline_weekly_visits=base_v,
                    min_weekly_visits=min_v,
                    max_drop_pct=round(max_drop, 1),
                    direct_control_drop_pct=dir_drop_0,
                    relative_decoupling_pct=round(max_rel, 1),
                    status="AGGREGATOR_CHANNEL_DISRUPTION",
                    summary=(
                        f"Third-party aggregator visits dropped up to -{max_drop:.1f}% vs {base_v:.1f}/wk baseline "
                        f"({max_rel:.1f} pp worse than concurrent direct-member volume) spanning "
                        f"{cl[0]['week']}..{cl[-1]['week']}. Probable aggregator inventory, pricing, or "
                        f"integration change—not verified member-level churn."
                    ),
                )
            )
            ep_num += 1

    # Check if any episode overlaps the trailing 3 weeks up to as_of
    recent_cutoff_week = (end_monday - timedelta(days=21)).isoformat()
    active_disruption = any(ep.end_week >= recent_cutoff_week for ep in episodes)
    return episodes, active_disruption


def analyze_dataset_provenance(
    events: Iterable[Dict[str, Any]],
    *,
    as_of: Optional[datetime] = None,
) -> Tuple[Dict[str, MemberProvenance], ChannelHealthReport]:
    """
    Compute per-member provenance profiles and dataset-wide channel health
    from canonical events (pure Python, zero PII).
    """
    ev_list = list(events)
    episodes, active_disruption = detect_channel_disruptions(ev_list, as_of=as_of)

    member_records: Dict[str, List[Tuple[datetime, BookingOrigin, str]]] = defaultdict(list)
    total_direct = 0
    total_agg = 0
    total_comp = 0
    total_unk = 0

    for ev in ev_list:
        if not _is_attended_event(ev):
            continue
        pid = ev.get("principal_id")
        dt = ensure_utc(ev.get("parsed_dt"))
        if not pid or dt is None:
            continue
        p_name = _norm(ev.get("pass_name"))
        b_src = _norm(ev.get("booking_source"))
        origin = classify_booking_origin(
            pass_name=p_name,
            booking_source=b_src,
            amount_paid=ev.get("amount_paid"),
        )
        evidence = p_name or b_src or origin.value
        member_records[str(pid)].append((dt, origin, evidence))

        if origin in DIRECT_ORIGINS:
            total_direct += 1
        elif origin in AGGREGATOR_ORIGINS:
            total_agg += 1
        elif origin == BookingOrigin.COMPLIMENTARY_OR_INTERNAL:
            total_comp += 1
        else:
            total_unk += 1

    total_classified = total_direct + total_agg + total_comp
    provenance_available = total_classified > 0
    total_all = total_classified + total_unk

    profiles: Dict[str, MemberProvenance] = {}
    source_counts: Counter = Counter()
    converted_count = 0
    ever_third_party_count = 0
    blocked_count = 0
    affected_members: Set[str] = set()

    for mid, recs in sorted(member_records.items()):
        recs.sort(key=lambda r: r[0])
        dir_v = sum(1 for _, o, _ in recs if o in DIRECT_ORIGINS)
        agg_v = sum(1 for _, o, _ in recs if o in AGGREGATOR_ORIGINS)
        comp_v = sum(1 for _, o, _ in recs if o == BookingOrigin.COMPLIMENTARY_OR_INTERNAL)
        unk_v = sum(1 for _, o, _ in recs if o == BookingOrigin.UNKNOWN)

        counts: Counter = Counter(o for _, o, _ in recs)
        dominant_origin = max(counts.items(), key=lambda kv: (kv[1], kv[0] in DIRECT_ORIGINS))[0]
        latest_dt, latest_origin, _ = recs[-1]

        # Chronological transitions
        transitions: List[SourceTransition] = []
        prev_o: Optional[BookingOrigin] = None
        converted_from_agg = False
        seen_agg = False
        for dt, o, ev_txt in recs:
            if o in AGGREGATOR_ORIGINS:
                seen_agg = True
            elif seen_agg and o in DIRECT_ORIGINS:
                converted_from_agg = True
            if prev_o is not None and o != prev_o:
                transitions.append(
                    SourceTransition(
                        from_origin=prev_o.value,
                        to_origin=o.value,
                        transition_dt=dt.isoformat(),
                        evidence=ev_txt,
                    )
                )
            prev_o = o

        if agg_v > 0:
            ever_third_party_count += 1
        if converted_from_agg:
            converted_count += 1

        if dir_v > 0 and agg_v > 0:
            src_class = "Mixed"
        elif agg_v > 0:
            src_class = "Third-party"
        elif dir_v > 0:
            src_class = "Direct"
        elif comp_v > 0:
            src_class = "Complimentary"
        else:
            src_class = "Unknown"

        # Direct outreach rights guard:
        # Block third-party-only visitors (or mixed users whose latest channel is still
        # third-party without any direct membership/pack conversion) and complimentary-only rows.
        direct_outreach_blocked = False
        block_reason: Optional[str] = None
        if src_class == "Third-party":
            direct_outreach_blocked = True
            block_reason = "BLOCK_THIRD_PARTY_AGGREGATOR_RIGHTS"
        elif src_class == "Mixed" and latest_origin in AGGREGATOR_ORIGINS and not converted_from_agg:
            direct_outreach_blocked = True
            block_reason = "BLOCK_THIRD_PARTY_AGGREGATOR_RIGHTS"
        elif src_class == "Complimentary":
            direct_outreach_blocked = True
            block_reason = "BLOCK_COMPLIMENTARY_INTERNAL_ONLY"

        if direct_outreach_blocked:
            blocked_count += 1

        # Disruption exposure: third-party-only or latest-third-party member whose last
        # visit falls near or during a verified aggregator channel disruption episode.
        disruption_exposed = False
        if episodes and (src_class == "Third-party" or latest_origin in AGGREGATOR_ORIGINS):
            last_d = latest_dt.date()
            for ep in episodes:
                ep_s = datetime.strptime(ep.start_week, "%Y-%m-%d").date() - timedelta(days=14)
                ep_e = datetime.strptime(ep.end_week, "%Y-%m-%d").date() + timedelta(days=21)
                if ep_s <= last_d <= ep_e:
                    disruption_exposed = True
                    affected_members.add(mid)
                    break

        source_counts[src_class] += 1
        profiles[mid] = MemberProvenance(
            member_id=mid,
            source_classification=src_class,
            latest_origin=latest_origin.value,
            dominant_origin=dominant_origin.value,
            direct_visits=dir_v,
            third_party_visits=agg_v,
            complimentary_visits=comp_v,
            unknown_visits=unk_v,
            converted_from_third_party=converted_from_agg,
            direct_outreach_blocked=direct_outreach_blocked,
            outreach_block_reason=block_reason,
            channel_disruption_exposed=disruption_exposed,
            source_transitions=transitions,
        )

    def _pct(num: int, den: int) -> float:
        return round(100.0 * num / den, 1) if den > 0 else 0.0

    report = ChannelHealthReport(
        provenance_available=provenance_available,
        total_classified_visits=total_classified,
        direct_visits=total_direct,
        third_party_visits=total_agg,
        complimentary_visits=total_comp,
        unknown_visits=total_unk,
        direct_visits_share_pct=_pct(total_direct, total_all),
        third_party_visits_share_pct=_pct(total_agg, total_all),
        member_source_counts=dict(sorted(source_counts.items())),
        converted_third_party_to_direct_count=converted_count,
        third_party_to_direct_conversion_pct=_pct(converted_count, ever_third_party_count),
        direct_outreach_blocked_count=blocked_count,
        channel_disruption_active=active_disruption,
        disruption_episodes=episodes,
        affected_member_ids=affected_members,
    )
    return profiles, report
