"""Score detected events against injected ground truth: precision and recall per fault type."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import timedelta
from typing import Iterable

from .model import FAULT_TYPES, Event

# How far apart a detection and a label may be and still count as the same fault.
TOLERANCE = {"gap": timedelta(0), "flatline": timedelta(hours=1), "spike": timedelta(0),
             "rollback": timedelta(0), "sustained_drop": timedelta(days=2)}


@dataclass
class Score:
    kind: str
    labels: int
    detections: int
    true_positives: int
    matched_labels: int

    @property
    def precision(self) -> float:
        return self.true_positives / self.detections if self.detections else 1.0

    @property
    def recall(self) -> float:
        return self.matched_labels / self.labels if self.labels else 1.0


def _overlaps(a: Event, b: Event, slack: timedelta) -> bool:
    return a.meter == b.meter and a.kind == b.kind and a.start <= b.end + slack and b.start <= a.end + slack


def evaluate(labels: Iterable[Event], detections: Iterable[Event]) -> list[Score]:
    labels, detections = list(labels), list(detections)
    scores = []
    for kind in FAULT_TYPES:
        ls = [e for e in labels if e.kind == kind]
        ds = [e for e in detections if e.kind == kind]
        slack = TOLERANCE[kind]
        tp = sum(1 for d in ds if any(_overlaps(d, l, slack) for l in ls))
        matched = sum(1 for l in ls if any(_overlaps(d, l, slack) for d in ds))
        scores.append(Score(kind, len(ls), len(ds), tp, matched))
    return scores


def benign_flags(labels: Iterable[Event], detections: Iterable[Event]) -> int:
    """Detections that coincide with a benign event (e.g. a vacation) on the same meter: false alarms with a story."""
    benign = [l for l in labels if l.kind == "vacation"]
    return sum(1 for d in detections if any(
        d.meter == b.meter and d.start <= b.end + timedelta(days=2) and b.start <= d.end for b in benign))


def table(scores: list[Score]) -> str:
    lines = ["| Fault | Injected | Detected | Precision | Recall |", "|---|---|---|---|---|"]
    for s in scores:
        lines.append(f"| {s.kind} | {s.labels} | {s.detections} | {s.precision:.0%} | {s.recall:.0%} |")
    return "\n".join(lines)


def run_benchmark(seeds, meters: int = 60, thresholds=None):
    """Totals over several fleets, plus how vacations were treated.

    Returns (scores, vacations, vacations_flagged_as_tamper, vacations_reported_as_vacancy).
    A vacation only counts as a false tamper alarm on a meter with no real tamper injected.
    """
    from .detect import Thresholds, detect
    from .generate import FleetSpec, generate

    th = thresholds or Thresholds()
    totals = {k: Score(k, 0, 0, 0, 0) for k in FAULT_TYPES}
    vacations = wrong = recognised = 0
    for seed in seeds:
        reads, labels = generate(FleetSpec(meters=meters, seed=seed))
        detections = detect(reads, th)
        tamper_meters = {e.meter for e in labels if e.kind == "sustained_drop"}
        vacations += sum(1 for e in labels if e.kind == "vacation")
        wrong += benign_flags(labels, [d for d in detections
                                       if d.kind == "sustained_drop" and d.meter not in tamper_meters])
        recognised += benign_flags(labels, [d for d in detections if d.kind == "vacancy"])
        for sc in evaluate(labels, detections):
            t = totals[sc.kind]
            t.labels += sc.labels
            t.detections += sc.detections
            t.true_positives += sc.true_positives
            t.matched_labels += sc.matched_labels
    return list(totals.values()), vacations, wrong, recognised
