"""Command line.

    python -m meterlab generate data/            # reads.csv + labels.csv
    python -m meterlab detect data/reads.csv     # events to stdout (or --out events.csv)
    python -m meterlab bench --seeds 5           # precision / recall over several synthetic fleets
"""

from __future__ import annotations

import argparse
import sys
from collections import Counter
from pathlib import Path

from .benchmark import run_benchmark, table
from .detect import detect
from .generate import FleetSpec, generate
from .model import read_reads, write_events, write_reads


def main(argv=None) -> int:
    p = argparse.ArgumentParser(prog="meterlab", description="Smart-meter data faults: generate, detect, benchmark.")
    sub = p.add_subparsers(dest="cmd", required=True)

    g = sub.add_parser("generate", help="write a synthetic fleet with labelled faults")
    g.add_argument("out", type=Path)
    g.add_argument("--meters", type=int, default=60)
    g.add_argument("--days", type=int, default=28)
    g.add_argument("--seed", type=int, default=7)

    d = sub.add_parser("detect", help="find faults in a reads CSV (meter,timestamp,register_kwh)")
    d.add_argument("reads", type=Path)
    d.add_argument("--out", type=Path)

    b = sub.add_parser("bench", help="precision and recall against injected faults")
    b.add_argument("--seeds", type=int, default=5)
    b.add_argument("--meters", type=int, default=60)

    a = p.parse_args(argv)

    if a.cmd == "generate":
        a.out.mkdir(parents=True, exist_ok=True)
        reads, labels = generate(FleetSpec(meters=a.meters, days=a.days, seed=a.seed))
        n = write_reads(a.out / "reads.csv", reads)
        write_events(a.out / "labels.csv", labels)
        print(f"{n:,} reads for {a.meters} meters over {a.days} days -> {a.out / 'reads.csv'}")
        print(f"{len(labels)} injected faults -> {a.out / 'labels.csv'}: "
              + ", ".join(f"{k} {v}" for k, v in sorted(Counter(e.kind for e in labels).items())))

    elif a.cmd == "detect":
        events = detect(read_reads(a.reads))
        if a.out:
            write_events(a.out, events)
            print(f"{len(events)} events -> {a.out}")
        else:
            for e in events:
                span = e.start.strftime("%Y-%m-%d %H:%M") + ("" if e.end == e.start else f" .. {e.end:%Y-%m-%d %H:%M}")
                print(f"{e.meter}  {e.kind:<15} {span:<36} {e.detail}")
            print(f"\n{len(events)} events: " + ", ".join(f"{k} {v}" for k, v in
                                                        sorted(Counter(e.kind for e in events).items())))

    elif a.cmd == "bench":
        from .detect import Thresholds
        # Seeds 1-5 and 100-119 were used while developing the detectors; the benchmark uses fresh ones.
        seeds = range(1000, 1000 + a.seeds)
        scores, vac, wrong, recognised = run_benchmark(seeds, a.meters)
        print(f"{a.seeds} fleets x {a.meters} meters x 28 days\n")
        print(table(scores))
        print(f"\nVacations (benign drops): {vac}. Wrongly flagged as tamper: {wrong}. Reported as vacancy: {recognised}.")
        print("\nTamper detection, one rule at a time:\n")
        print("| Rules | Precision | Recall | Vacations flagged as tamper |\n|---|---|---|---|")
        for name, th in [("weekly drop only", Thresholds(persist_days=0, min_shape_similarity=0)),
                         ("+ must persist", Thresholds(min_shape_similarity=0)),
                         ("+ daily shape preserved", Thresholds())]:
            sc, v, w, _ = run_benchmark(seeds, a.meters, th)
            sd = next(s for s in sc if s.kind == "sustained_drop")
            print(f"| {name} | {sd.precision:.0%} | {sd.recall:.0%} | {w} / {v} |")
    return 0


if __name__ == "__main__":
    sys.exit(main())
