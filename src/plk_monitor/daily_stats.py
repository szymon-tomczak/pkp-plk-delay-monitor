"""Daily punctuality aggregator (23:15 Europe/Warsaw), Pillow PNG card, and tweet generator."""

from __future__ import annotations

import json
import logging
from collections import defaultdict
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from datetime import UTC, date, datetime, time
from pathlib import Path
from typing import TYPE_CHECKING, Any
from zoneinfo import ZoneInfo

from PIL import Image, ImageDraw, ImageFont

from plk_monitor.config import Settings
from plk_monitor.models import (
    DailyNetworkStats,
    DailyStats,
    QuotaStatus,
    RouteDelaySummary,
    TrainSnapshot,
    TrainStatus,
)
from plk_monitor.quota import DualWindowBudgeter, RequestPurpose
from plk_monitor.storage import StorageProtocol

if TYPE_CHECKING:
    from plk_monitor.api_contract import TrainDataProvider

logger = logging.getLogger(__name__)

CARD_WIDTH = 1200
CARD_HEIGHT = 675
MAX_TWEET_LENGTH = 280

# Dark-slate & rail-amber palette
_BG_COLOR = (15, 23, 42)  # #0F172A slate-900
_SURFACE_COLOR = (30, 41, 59)  # #1E293B slate-800
_BORDER_COLOR = (51, 65, 85)  # #334155 slate-700
_ACCENT_AMBER = (245, 158, 11)  # #F59E0B amber-500
_ACCENT_GREEN = (34, 197, 94)  # #22C55E green-500
_ACCENT_RED = (239, 68, 68)  # #EF4444 red-500
_TEXT_PRIMARY = (248, 250, 252)  # #F8FAFC slate-50
_TEXT_MUTED = (148, 163, 184)  # #94A3B8 slate-400
_BAR_TRACK = (51, 65, 85)  # #334155 slate-700


def _ensure_utc(dt: datetime | None) -> datetime:
    if dt is None:
        return datetime.now(tz=UTC)
    if dt.tzinfo is None:
        return dt.replace(tzinfo=UTC)
    return dt.astimezone(UTC)


def _load_font(size: int) -> ImageFont.FreeTypeFont | ImageFont.ImageFont:
    """Load Pillow default scalable font cleanly across Linux containers and Windows."""
    try:
        return ImageFont.load_default(size=size)
    except TypeError:
        return ImageFont.load_default()


def _truncate_text(text: str, max_chars: int) -> str:
    if len(text) <= max_chars:
        return text
    if max_chars <= 3:
        return text[:max_chars]
    return text[: max_chars - 3] + "..."


def parse_schedule_time(schedule_time: str) -> time:
    """Parse HH:MM schedule string into a naive time object."""
    hour_str, minute_str = schedule_time.split(":", 1)
    return time(hour=int(hour_str), minute=int(minute_str))


def is_daily_report_due(
    now_utc: datetime,
    *,
    timezone_name: str,
    schedule_time: str,
    last_generated_date: str | None,
) -> str | None:
    """Return local operating_date (YYYY-MM-DD) if daily report is due now, else None."""
    local_dt = _ensure_utc(now_utc).astimezone(ZoneInfo(timezone_name))
    today_str = local_dt.date().isoformat()
    if last_generated_date == today_str:
        return None
    target_time = parse_schedule_time(schedule_time)
    if local_dt.time() >= target_time:
        return today_str
    return None


def aggregate_daily_stats(
    snapshots: Sequence[TrainSnapshot],
    *,
    operating_date: str,
    on_time_threshold_minutes: int = 5,
    quota_used_today: int = 0,
    quota_cap_daily: int = 900,
    network_stats: DailyNetworkStats | None = None,
    generated_at_utc: datetime | None = None,
) -> DailyStats:
    """Aggregate delay_snapshots for operating_date into a DailyStats model."""
    total_runs = len(snapshots)
    on_time_runs = 0
    delayed_runs = 0
    cancelled_runs = 0
    non_cancelled_delays: list[int] = []
    grouped: dict[str, list[TrainSnapshot]] = defaultdict(list)

    for snap in snapshots:
        grouped[snap.route_key].append(snap)
        if snap.train_status == TrainStatus.CANCELLED:
            cancelled_runs += 1
        else:
            non_cancelled_delays.append(snap.effective_delay_minutes)
            if snap.effective_delay_minutes <= on_time_threshold_minutes:
                on_time_runs += 1
            else:
                delayed_runs += 1

    punctuality_percent = round((on_time_runs / total_runs) * 100.0, 1) if total_runs > 0 else 0.0
    mean_delay_minutes = (
        round(sum(non_cancelled_delays) / len(non_cancelled_delays), 2)
        if non_cancelled_delays
        else 0.0
    )
    max_delay_minutes = max((s.effective_delay_minutes for s in snapshots), default=0)

    route_summaries: list[RouteDelaySummary] = []
    for route_key, group in grouped.items():
        latest = group[-1]
        group_non_cancelled = [
            s.effective_delay_minutes for s in group if s.train_status != TrainStatus.CANCELLED
        ]
        route_mean = (
            round(sum(group_non_cancelled) / len(group_non_cancelled), 2)
            if group_non_cancelled
            else 0.0
        )
        route_max = max(s.effective_delay_minutes for s in group)
        route_cancelled = sum(1 for s in group if s.train_status == TrainStatus.CANCELLED)
        route_summaries.append(
            RouteDelaySummary(
                route_key=route_key,
                train_number=latest.train_number,
                station_name=latest.station_name,
                max_delay_minutes=route_max,
                mean_delay_minutes=route_mean,
                cancelled_count=route_cancelled,
            )
        )

    route_summaries.sort(
        key=lambda r: (
            -r.max_delay_minutes,
            -r.cancelled_count,
            -r.mean_delay_minutes,
            r.route_key,
        )
    )

    utc_dt = _ensure_utc(generated_at_utc)
    return DailyStats(
        operating_date=operating_date,
        total_runs=total_runs,
        on_time_runs=on_time_runs,
        delayed_runs=delayed_runs,
        cancelled_runs=cancelled_runs,
        punctuality_percent=punctuality_percent,
        mean_delay_minutes=mean_delay_minutes,
        max_delay_minutes=max_delay_minutes,
        quota_used_today=quota_used_today,
        quota_cap_daily=max(1, quota_cap_daily),
        top_delayed_routes=route_summaries[:3],
        network_stats=network_stats,
        generated_at_utc=utc_dt.strftime("%Y-%m-%dT%H:%M:%SZ"),
    )


def format_tweet(stats: DailyStats) -> str:
    """Format a <= 280-character UTF-8 summary post for X/Twitter (local file only)."""
    if stats.total_runs == 0:
        base = (
            f"PKP PLK Monitor ({stats.operating_date}): 0 tracked runs recorded. "
            f"Quota: {stats.quota_used_today}/{stats.quota_cap_daily}. "
            "#PKPPLK #RailDelay #Poland"
        )
        return _truncate_text(base, MAX_TWEET_LENGTH)

    worst_part = ""
    if stats.top_delayed_routes:
        worst = stats.top_delayed_routes[0]
        if worst.max_delay_minutes > 0:
            worst_part = f" | Worst: {worst.train_number} (+{worst.max_delay_minutes}m)"
        elif worst.cancelled_count > 0:
            worst_part = f" | Cancelled: {worst.train_number}"

    network_part = ""
    if stats.network_stats is not None:
        network_part = f" | PLK net: {stats.network_stats.total_trains} trains"

    hashtags = " #PKPPLK #RailDelay #Poland"
    core = (
        f"PKP PLK ({stats.operating_date}): {stats.punctuality_percent:.1f}% on-time "
        f"({stats.on_time_runs}/{stats.total_runs} runs, {stats.delayed_runs} delayed, "
        f"{stats.cancelled_runs} cancelled). Mean {stats.mean_delay_minutes:.1f}m, "
        f"Max {stats.max_delay_minutes}m"
    )

    candidate = f"{core}{worst_part}{network_part}.{hashtags}"
    if len(candidate) <= MAX_TWEET_LENGTH:
        return candidate

    candidate = f"{core}{worst_part}.{hashtags}"
    if len(candidate) <= MAX_TWEET_LENGTH:
        return candidate

    candidate = f"{core}.{hashtags}"
    if len(candidate) <= MAX_TWEET_LENGTH:
        return candidate

    return _truncate_text(f"{core}. #PKPPLK", MAX_TWEET_LENGTH)


def render_summary_card(stats: DailyStats, output_path: Path) -> Path:
    """Render a 1200x675 RGB PNG punctuality summary card using Pillow."""
    image = Image.new("RGB", (CARD_WIDTH, CARD_HEIGHT), _BG_COLOR)
    draw = ImageDraw.Draw(image)

    font_title = _load_font(34)
    font_subtitle = _load_font(18)
    font_kpi_label = _load_font(16)
    font_kpi_value = _load_font(40)
    font_section = _load_font(22)
    font_row = _load_font(18)
    font_footer = _load_font(15)

    # Top accent rail stripe
    draw.rectangle([(0, 0), (CARD_WIDTH, 8)], fill=_ACCENT_AMBER)

    # Header
    draw.text(
        (48, 32),
        "PKP PLK Train Delay & Punctuality Monitor",
        fill=_TEXT_PRIMARY,
        font=font_title,
    )
    subtitle = f"Daily Summary  |  Operating Date: {stats.operating_date} (Europe/Warsaw)"
    if stats.network_stats is not None:
        subtitle += f"  |  Network: {stats.network_stats.total_trains} trains"
    draw.text((48, 80), subtitle, fill=_TEXT_MUTED, font=font_subtitle)

    # 4 KPI cards
    punctuality_color = (
        _ACCENT_GREEN
        if stats.punctuality_percent >= 80.0
        else (_ACCENT_AMBER if stats.punctuality_percent >= 50.0 else _ACCENT_RED)
    )
    max_delay_color = _ACCENT_RED if stats.max_delay_minutes >= 15 else _TEXT_PRIMARY
    kpis: list[tuple[str, str, tuple[int, int, int]]] = [
        ("ON-TIME RATE", f"{stats.punctuality_percent:.1f}%", punctuality_color),
        ("TRACKED RUNS", f"{stats.total_runs}", _TEXT_PRIMARY),
        ("MEAN DELAY", f"{stats.mean_delay_minutes:.1f}m", _ACCENT_AMBER),
        ("MAX DELAY", f"{stats.max_delay_minutes}m", max_delay_color),
    ]
    card_w = 258
    card_h = 128
    card_y = 124
    gap = 24
    start_x = 48

    for idx, (label, value, color) in enumerate(kpis):
        x0 = start_x + idx * (card_w + gap)
        x1 = x0 + card_w
        y1 = card_y + card_h
        draw.rounded_rectangle(
            [(x0, card_y), (x1, y1)],
            radius=12,
            fill=_SURFACE_COLOR,
            outline=_BORDER_COLOR,
            width=2,
        )
        draw.text((x0 + 20, card_y + 18), label, fill=_TEXT_MUTED, font=font_kpi_label)
        draw.text((x0 + 20, card_y + 54), value, fill=color, font=font_kpi_value)

    # Breakdown line
    breakdown = (
        f"On-Time: {stats.on_time_runs}    |    "
        f"Delayed: {stats.delayed_runs}    |    "
        f"Cancelled: {stats.cancelled_runs}"
    )
    draw.text((48, 272), breakdown, fill=_TEXT_MUTED, font=font_subtitle)

    # Top-3 Delayed Routes section
    panel_x0, panel_y0 = 48, 312
    panel_x1, panel_y1 = CARD_WIDTH - 48, 594
    draw.rounded_rectangle(
        [(panel_x0, panel_y0), (panel_x1, panel_y1)],
        radius=14,
        fill=_SURFACE_COLOR,
        outline=_BORDER_COLOR,
        width=2,
    )
    draw.text(
        (panel_x0 + 24, panel_y0 + 18),
        "Top Delayed Routes",
        fill=_TEXT_PRIMARY,
        font=font_section,
    )

    if not stats.top_delayed_routes:
        draw.text(
            (panel_x0 + 24, panel_y0 + 84),
            "No route delay observations recorded for this operating date.",
            fill=_TEXT_MUTED,
            font=font_row,
        )
    else:
        max_bar_ref = max(
            15,
            max(route.max_delay_minutes for route in stats.top_delayed_routes),
        )
        bar_x0 = panel_x0 + 440
        bar_x1 = panel_x1 - 220
        bar_max_w = max(80, bar_x1 - bar_x0)

        for idx, route in enumerate(stats.top_delayed_routes[:3]):
            row_y = panel_y0 + 68 + idx * 68
            route_label = _truncate_text(f"{route.train_number}  {route.station_name}", 36)
            draw.text((panel_x0 + 24, row_y + 6), route_label, fill=_TEXT_PRIMARY, font=font_row)

            # Bar background track
            draw.rounded_rectangle(
                [(bar_x0, row_y + 6), (bar_x1, row_y + 30)],
                radius=6,
                fill=_BAR_TRACK,
            )
            fill_ratio = min(1.0, max(0.0, route.max_delay_minutes / max_bar_ref))
            fill_w = max(8 if route.max_delay_minutes > 0 else 0, int(bar_max_w * fill_ratio))
            bar_color = (
                _ACCENT_RED
                if route.max_delay_minutes >= 15 or route.cancelled_count > 0
                else _ACCENT_AMBER
            )
            if fill_w > 0:
                draw.rounded_rectangle(
                    [(bar_x0, row_y + 6), (bar_x0 + fill_w, row_y + 30)],
                    radius=6,
                    fill=bar_color,
                )

            metric_text = (
                f"+{route.max_delay_minutes}m (avg {route.mean_delay_minutes:.1f}m)"
                if route.cancelled_count == 0
                else f"CANCELLED (+{route.max_delay_minutes}m)"
            )
            draw.text((bar_x1 + 16, row_y + 6), metric_text, fill=_TEXT_PRIMARY, font=font_footer)

    # Footer
    draw.line([(48, 618), (CARD_WIDTH - 48, 618)], fill=_BORDER_COLOR, width=1)
    draw.text(
        (48, 632),
        f"Generated UTC: {stats.generated_at_utc}",
        fill=_TEXT_MUTED,
        font=font_footer,
    )
    quota_text = f"Daily Quota Usage: {stats.quota_used_today}/{stats.quota_cap_daily}"
    draw.text((CARD_WIDTH - 320, 632), quota_text, fill=_ACCENT_AMBER, font=font_footer)

    output_path.parent.mkdir(parents=True, exist_ok=True)
    image.save(output_path, format="PNG")
    return output_path


@dataclass(frozen=True, slots=True)
class DailyReportArtifacts:
    """Paths and content produced by DailyReportGenerator."""

    stats: DailyStats
    output_dir: Path
    stats_path: Path
    tweet_path: Path
    card_path: Path
    tweet_text: str


class DailyReportGenerator:
    """Generates daily summary_card.png, tweet.txt, and stats.json without X OAuth."""

    def __init__(
        self,
        settings: Settings,
        storage: StorageProtocol,
        *,
        budgeter: DualWindowBudgeter | None = None,
        provider: TrainDataProvider | None = None,
        now_fn: Callable[[], datetime] | None = None,
    ) -> None:
        self._settings = settings
        self._storage = storage
        self._budgeter = budgeter
        self._provider = provider
        self._now_fn = now_fn or (lambda: datetime.now(tz=UTC))

    async def generate(
        self,
        *,
        operating_date: str | date | None = None,
        include_network_stats: bool = True,
    ) -> DailyReportArtifacts:
        """Aggregate snapshots for operating_date and write local daily artifacts."""
        now_utc = _ensure_utc(self._now_fn())
        app_tz = ZoneInfo(self._settings.TIMEZONE)

        if operating_date is None:
            target_date_str = now_utc.astimezone(app_tz).date().isoformat()
        elif isinstance(operating_date, date):
            target_date_str = operating_date.isoformat()
        else:
            target_date_str = date.fromisoformat(operating_date).isoformat()

        snapshots = self._storage.get_snapshots_for_date(target_date_str)

        network_stats: DailyNetworkStats | None = None
        if include_network_stats and self._provider is not None:
            can_fetch = self._budgeter is None or self._budgeter.can_acquire(
                RequestPurpose.STATISTICS,
                now_utc=now_utc,
            )
            if can_fetch:
                try:
                    network_stats = await self._provider.fetch_daily_statistics(
                        date.fromisoformat(target_date_str)
                    )
                except Exception as exc:
                    logger.warning(
                        "Optional /operations/statistics enrichment failed; using local DB",
                        extra={"operating_date": target_date_str, "error_type": type(exc).__name__},
                    )

        quota_status: QuotaStatus | None = (
            self._budgeter.get_status(now_utc=now_utc) if self._budgeter is not None else None
        )
        quota_used = quota_status.daily_used if quota_status is not None else 0
        quota_cap = (
            quota_status.daily_cap
            if quota_status is not None
            else self._settings.effective_daily_cap
        )

        stats = aggregate_daily_stats(
            snapshots,
            operating_date=target_date_str,
            on_time_threshold_minutes=self._settings.DAILY_ON_TIME_THRESHOLD_MINUTES,
            quota_used_today=quota_used,
            quota_cap_daily=quota_cap,
            network_stats=network_stats,
            generated_at_utc=now_utc,
        )

        day_dir = Path(self._settings.DAILY_STATS_OUTPUT_DIR) / target_date_str
        day_dir.mkdir(parents=True, exist_ok=True)

        stats_path = day_dir / "stats.json"
        tweet_path = day_dir / "tweet.txt"
        card_path = day_dir / "summary_card.png"

        stats_payload: dict[str, Any] = stats.model_dump(mode="json")
        stats_path.write_text(
            json.dumps(stats_payload, indent=2, ensure_ascii=False) + "\n",
            encoding="utf-8",
        )

        tweet_text = format_tweet(stats)
        tweet_path.write_text(tweet_text + "\n", encoding="utf-8")

        render_summary_card(stats, card_path)

        logger.info(
            "Daily summary artifacts generated",
            extra={
                "operating_date": target_date_str,
                "total_runs": stats.total_runs,
                "punctuality_percent": stats.punctuality_percent,
                "output_dir": str(day_dir),
            },
        )
        return DailyReportArtifacts(
            stats=stats,
            output_dir=day_dir,
            stats_path=stats_path,
            tweet_path=tweet_path,
            card_path=card_path,
            tweet_text=tweet_text,
        )


__all__ = [
    "CARD_HEIGHT",
    "CARD_WIDTH",
    "DailyReportArtifacts",
    "DailyReportGenerator",
    "MAX_TWEET_LENGTH",
    "aggregate_daily_stats",
    "format_tweet",
    "is_daily_report_due",
    "parse_schedule_time",
    "render_summary_card",
]
