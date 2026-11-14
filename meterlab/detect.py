"""Explainable, rule-based detectors for common smart-meter data faults.

Each detector works per meter on the ordered register reads, and every event carries a
human-readable reason. Rules over learned models, on purpose: field teams and billing
need to know *why* a meter was flagged.
"""

from __future__ import annotations

import statistics
from collections import defaultdict
from dataclasses import dataclass
from datetime import timedelta
from typing import Iterable

from .model import INTERVAL, Event, Read


@dataclass(frozen=True)
class Thresholds:
    flatline_min_intervals: int = 24  # 6 hours with no consumption
    spike_factor: float = 8.0  # interval usage this many times the meter's typical peak
    drop_ratio: float = 0.65  # 7-day average falls below this share of the previous 7 days
    drop_window_days: int = 7
    persist_days: int = 5  # the drop must still hold over the last N clean days of data
    min_shape_similarity: float = 0.6  # below this, a drop is reported as "vacancy", not tamper (0 disables)


def by_meter(reads: Iterable[Read]) -> dict[str, list[Read]]:
    grouped: dict[str, list[Read]] = defaultdict(list)
    for r in reads:
        grouped[r.meter].append(r)
    for rows in grouped.values():
        rows.sort(key=lambda r: r.at)
    return grouped


def detect(reads: Iterable[Read], th: Thresholds = Thresholds()) -> list[Event]:
    events: list[Event] = []
    for meter, rows in sorted(by_meter(reads).items()):
        events += gaps(meter, rows)
        events += rollbacks(meter, rows)
        events += flatlines(meter, rows, th)
        events += spikes(meter, rows, th)
        events += sustained_drops(meter, rows, th)
    return events


def gaps(meter: str, rows: list[Read]) -> list[Event]:
    out = []
    for a, b in zip(rows, rows[1:]):
        missing = round((b.at - a.at) / INTERVAL) - 1
        if missing > 0:
            out.append(Event(meter, "gap", a.at + INTERVAL, b.at - INTERVAL, f"{missing} reads missing"))
    return out


def rollbacks(meter: str, rows: list[Read]) -> list[Event]:
    return [Event(meter, "rollback", b.at, b.at, f"register fell {a.kwh - b.kwh:.1f} kWh "
                                                   f"({a.kwh:.1f} -> {b.kwh:.1f}); reset, swap or tamper")
            for a, b in zip(rows, rows[1:]) if b.kwh < a.kwh]


def _usage(rows: list[Read]) -> list[tuple[Read, float]]:
    """Per-interval consumption, skipping pairs across a gap (their delta spans several intervals)."""
    return [(b, b.kwh - a.kwh) for a, b in zip(rows, rows[1:]) if b.at - a.at == INTERVAL]


def flatlines(meter: str, rows: list[Read], th: Thresholds) -> list[Event]:
    out, run = [], []
    for read, used in _usage(rows) + [(None, None)]:  # sentinel flushes the last run
        if used is not None and abs(used) < 1e-9:
            run.append(read)
            continue
        if len(run) >= th.flatline_min_intervals:
            hours = len(run) * INTERVAL / timedelta(hours=1)
            out.append(Event(meter, "flatline", run[0].at, run[-1].at,
                             f"no consumption for {hours:g} h; stuck register, outage, bypass or vacancy"))
        run = []
    return out


def spikes(meter: str, rows: list[Read], th: Thresholds) -> list[Event]:
    """Compare each interval with the meter's own typical use at that hour of day.

    A single meter-wide threshold misses night-time spikes: 30x a small night reading
    can still be below the afternoon peak. Per-hour baselines catch both.
    """
    usage = [(r, u) for r, u in _usage(rows) if u > 0]
    if len(usage) < 96:
        return []
    by_hour: dict[int, list[float]] = defaultdict(list)
    for r, u in usage:
        by_hour[r.at.hour].append(u)
    # 90th percentile per hour: robust, since one spike among ~100 samples can't move it.
    typical = {h: sorted(v)[int(len(v) * 0.9)] for h, v in by_hour.items() if len(v) >= 8}
    out = []
    for r, u in usage:
        base = typical.get(r.at.hour)
        if base and u > base * th.spike_factor:
            out.append(Event(meter, "spike", r.at, r.at, f"{u:.1f} kWh in 15 min, {u / base:.0f}x this meter's "
                                                         f"typical use at {r.at.hour:02d}:00 ({base:.2f} kWh)"))
    return out


def sustained_drops(meter: str, rows: list[Read], th: Thresholds) -> list[Event]:
    """Compare each day's following-week average with the previous week's. Report the first sharp fall
    that persists to the end of the data.

    Persistence separates likely tampering from temporary drops such as a household
    travelling: a bypass doesn't switch itself off after a week.

    Whole weeks on both sides cancel out weekday/weekend patterns. Days with a gap,
    rollback or an hour or more of zero use (part of a flatline) are excluded, so other
    faults don't masquerade as drops.
    """
    daily: dict = defaultdict(float)
    zeros: dict = defaultdict(int)
    clean: dict = defaultdict(lambda: True)
    for r, u in _usage(rows):
        day = r.at.date()
        daily[day] += u
        if u < 0:
            clean[day] = False
        if abs(u) < 1e-9:
            zeros[day] += 1
    for day, n in zeros.items():
        if n >= 4:
            clean[day] = False
    # Mark days touched by gaps as unreliable.
    for a, b in zip(rows, rows[1:]):
        if b.at - a.at != INTERVAL:
            clean[a.at.date()] = clean[b.at.date()] = False

    days = sorted(daily)
    w = th.drop_window_days
    for i in range(w, len(days) - w + 1):
        before = [daily[d] for d in days[i - w:i] if clean[d]]
        after = [daily[d] for d in days[i:i + w] if clean[d]]
        if len(before) < w - 2 or len(after) < w - 2:
            continue
        b, a = statistics.median(before), statistics.median(after)
        recent = [daily[d] for d in days[-th.persist_days * 2:] if clean[d]][-th.persist_days:]
        if th.persist_days == 0:  # persistence check disabled
            persists = True
        else:
            persists = b > 0 and len(recent) >= 3 and statistics.median(recent) / b < th.drop_ratio
        if b > 0 and a / b < th.drop_ratio and persists:
            # Refine: the first day in the window that is itself low marks the change.
            start = next((d for d in days[i:i + w] if clean[d] and daily[d] / b < th.drop_ratio), days[i])
            span = (_midnight(start), _midnight(days[-1]) + timedelta(days=1) - INTERVAL)
            low_days = {d for d in days if d >= start and clean[d] and daily[d] / b < th.drop_ratio}
            shape = _shape_similarity(rows, low_days, set(days[i - w:i]))
            if th.min_shape_similarity and shape is not None and shape < th.min_shape_similarity:
                # The daily curve flattened: the premises look empty, not tampered with.
                return [Event(meter, "vacancy", *span, f"use fell to {a / b:.0%} and the daily profile flattened "
                                                      f"(shape similarity {shape:.2f}); likely unoccupied")]
            return [Event(meter, "sustained_drop", *span,
                          f"daily use fell to {a / b:.0%} of the previous week ({b:.0f} -> {a:.0f} kWh/day) "
                          f"with the same daily shape (similarity {shape:.2f}); possible tamper or bypass")]
    return []


def _shape_similarity(rows: list[Read], after_days: set, before_days: set) -> "float | None":
    """Pearson correlation of the average hourly profile before the change vs. on the low days after it.

    Only the low days are used for "after": a household back from a trip shouldn't make the
    vacant period look normal.

    A bypass or partial tamper scales the whole profile down, so the shape survives (close to 1).
    An empty home keeps only flat base load, so the shape disappears (close to 0).
    """
    before, after = [[0.0, 0] for _ in range(24)], [[0.0, 0] for _ in range(24)]
    for r, u in _usage(rows):
        if u <= 0:
            continue
        target = after if r.at.date() in after_days else before if r.at.date() in before_days else None
        if target is not None:
            target[r.at.hour][0] += u
            target[r.at.hour][1] += 1
    x = [s / n for s, n in before if n]
    y = [s / n for s, n in after if n]
    if len(x) != 24 or len(y) != 24:
        return None
    try:
        return statistics.correlation(x, y)
    except (statistics.StatisticsError, AttributeError):  # flat series, or Python < 3.10
        return _pearson(x, y)


def _pearson(x: list[float], y: list[float]) -> float:
    mx, my = sum(x) / len(x), sum(y) / len(y)
    sxy = sum((a - mx) * (b - my) for a, b in zip(x, y))
    sx = sum((a - mx) ** 2 for a in x) ** 0.5
    sy = sum((b - my) ** 2 for b in y) ** 0.5
    return sxy / (sx * sy) if sx and sy else 0.0


def _midnight(day):
    from datetime import datetime
    return datetime(day.year, day.month, day.day)
