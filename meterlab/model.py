"""Data shapes: register reads, labelled faults and detected events."""

from __future__ import annotations

import csv
from dataclasses import dataclass
from datetime import datetime, timedelta
from pathlib import Path
from typing import Iterable, Iterator

INTERVAL = timedelta(minutes=15)
FAULT_TYPES = ("gap", "flatline", "spike", "rollback", "sustained_drop")


@dataclass(frozen=True)
class Read:
    """One cumulative register read, as an AMI head-end system delivers it."""

    meter: str
    at: datetime
    kwh: float  # cumulative register value


@dataclass(frozen=True)
class Event:
    """A fault: either injected (ground truth) or found by a detector."""

    meter: str
    kind: str  # one of FAULT_TYPES
    start: datetime
    end: datetime
    detail: str = ""


def write_reads(path: Path, reads: Iterable[Read]) -> int:
    n = 0
    with open(path, "w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(["meter", "timestamp", "register_kwh"])
        for r in reads:
            w.writerow([r.meter, r.at.isoformat(), f"{r.kwh:.3f}"])
            n += 1
    return n


def read_reads(path: Path) -> Iterator[Read]:
    with open(path, newline="", encoding="utf-8") as f:
        for row in csv.DictReader(f):
            yield Read(row["meter"], datetime.fromisoformat(row["timestamp"]), float(row["register_kwh"]))


def write_events(path: Path, events: Iterable[Event]) -> None:
    with open(path, "w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(["meter", "kind", "start", "end", "detail"])
        for e in events:
            w.writerow([e.meter, e.kind, e.start.isoformat(), e.end.isoformat(), e.detail])


def read_events(path: Path) -> list[Event]:
    with open(path, newline="", encoding="utf-8") as f:
        return [Event(r["meter"], r["kind"], datetime.fromisoformat(r["start"]), datetime.fromisoformat(r["end"]),
                      r.get("detail", "")) for r in csv.DictReader(f)]
