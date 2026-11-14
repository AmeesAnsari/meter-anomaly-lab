"""Synthetic 15-minute register reads for a fleet of meters, with labelled faults.

Load shapes are modelled loosely on a hot-climate city: residential demand peaks in the
afternoon (cooling) and evening; commercial demand follows business hours, with a
Saturday-Sunday weekend. Every fault injected is returned as a labelled Event, so
detectors can be scored against ground truth.
"""

from __future__ import annotations

import math
import random
from dataclasses import dataclass
from datetime import datetime, timedelta

from .model import INTERVAL, Event, Read

STEPS_PER_DAY = 96


@dataclass(frozen=True)
class FleetSpec:
    meters: int = 60
    days: int = 28
    start: datetime = datetime(2026, 7, 1)
    commercial_share: float = 0.3
    fault_rate: float = 0.5  # chance that a meter gets each fault type, scaled per type below
    vacation_rate: float = 0.25  # residential meters whose household travels: a legitimate drop, not a fault
    noisy_share: float = 0.2  # meters with much noisier usage (shared supply, erratic loads)
    seed: int = 7


# Relative chance per fault type (multiplied by fault_rate).
FAULT_WEIGHTS = {"gap": 0.6, "flatline": 0.3, "spike": 0.4, "rollback": 0.15, "sustained_drop": 0.2}


def _residential(hour: float, weekend: bool) -> float:
    cooling = 0.55 * math.exp(-((hour - 15.0) / 3.5) ** 2)  # afternoon AC load
    evening = 0.45 * math.exp(-((hour - 20.5) / 2.2) ** 2)
    morning = 0.20 * math.exp(-((hour - 7.0) / 1.2) ** 2)
    return 0.30 + cooling + evening + morning + (0.08 if weekend else 0.0)


def _commercial(hour: float, weekend: bool) -> float:
    open_hours = 1.0 / (1 + math.exp(-(hour - 7.5) * 2)) * 1.0 / (1 + math.exp((hour - 18.5) * 2))
    return 0.35 + (0.25 if weekend else 1.0) * 1.4 * open_hours


def generate(spec: FleetSpec = FleetSpec()) -> tuple[list[Read], list[Event]]:
    """Return (reads, labels). Labels include benign "vacation" events, which are not faults:
    they exist so the benchmark can show how often detectors mistake normal life for a fault."""
    rng = random.Random(spec.seed)
    reads: list[Read] = []
    labels: list[Event] = []
    steps = spec.days * STEPS_PER_DAY

    for m in range(spec.meters):
        meter = f"M{m + 1:04d}"
        commercial = rng.random() < spec.commercial_share
        shape = _commercial if commercial else _residential
        scale = (2.5 if commercial else 0.38) * rng.lognormvariate(0, 0.35)  # kWh per 15 min at shape=1
        noise = 0.30 if rng.random() < spec.noisy_share else 0.12

        # Interval consumption before faults.
        times = [spec.start + i * INTERVAL for i in range(steps)]
        usage = []
        for t in times:
            hour = t.hour + t.minute / 60
            weekend = t.weekday() >= 5  # Saturday, Sunday
            usage.append(max(scale * shape(hour, weekend) * rng.gauss(1.0, noise), 0.001))

        if not commercial and rng.random() < spec.vacation_rate:
            # Household away for 7-14 days: only fridge, standby and some cooling remain.
            day, length = rng.randint(3, spec.days - 8), rng.randint(7, 14)
            s, e = day * STEPS_PER_DAY, min((day + length) * STEPS_PER_DAY, steps)
            base = scale * 0.25
            for i in range(s, e):
                usage[i] = max(base * rng.gauss(1.0, 0.1), 0.001)
            labels.append(Event(meter, "vacation", times[s], times[e - 1], f"{length} days away (benign)"))

        missing: set[int] = set()
        jumps: dict[int, float] = {}  # register offset applied from this step on

        def pick(kind: str) -> bool:
            return rng.random() < spec.fault_rate * FAULT_WEIGHTS[kind]

        if pick("sustained_drop"):
            day = rng.randint(10, spec.days - 9)
            factor = rng.uniform(0.3, 0.5)
            for i in range(day * STEPS_PER_DAY, steps):
                usage[i] *= factor
            labels.append(Event(meter, "sustained_drop", times[day * STEPS_PER_DAY], times[-1],
                                f"consumption x{factor:.2f}"))
        if pick("flatline"):
            length = rng.randint(24, 4 * STEPS_PER_DAY)  # 6 h to 4 days of no consumption
            s = rng.randint(STEPS_PER_DAY, steps - length - 1)
            for i in range(s, s + length):
                usage[i] = 0.0
            labels.append(Event(meter, "flatline", times[s], times[s + length - 1], f"{length} intervals"))
        if pick("spike"):
            s = rng.randint(STEPS_PER_DAY, steps - 2)
            usage[s] *= rng.uniform(25, 60)
            labels.append(Event(meter, "spike", times[s], times[s], "single interval"))
        if pick("rollback"):
            s = rng.randint(STEPS_PER_DAY, steps - 2)
            jumps[s] = -rng.uniform(50, 500)
            labels.append(Event(meter, "rollback", times[s], times[s], "register decreased"))
        if pick("gap"):
            length = rng.randint(4, 48)  # 1 to 12 hours of missing reads
            s = rng.randint(STEPS_PER_DAY, steps - length - 1)
            missing.update(range(s, s + length))
            labels.append(Event(meter, "gap", times[s], times[s + length - 1], f"{length} reads missing"))

        register = rng.uniform(1_000, 40_000)
        for i, t in enumerate(times):
            register += usage[i] + jumps.get(i, 0.0)
            if i not in missing:
                reads.append(Read(meter, t, round(register, 3)))

    return reads, labels
