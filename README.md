# meter-anomaly-lab

[![CI](https://github.com/AmeesAnsari/meter-anomaly-lab/actions/workflows/ci.yml/badge.svg)](https://github.com/AmeesAnsari/meter-anomaly-lab/actions/workflows/ci.yml) ![Python 3.9+](https://img.shields.io/badge/python-3.9%2B-blue) [![License](https://img.shields.io/badge/license-MIT-green)](LICENSE)

Find the faults hiding in smart-meter data, and measure how well you find them.

AMI head-end systems deliver millions of 15-minute register reads, and some of them are wrong: communication gaps, stuck registers, glitch spikes, register rollbacks, and drops in consumption that might be tampering. This repo has three parts:

1. **A generator** for realistic synthetic fleets (residential and commercial load shapes for a hot-climate city), with **labelled** faults and **benign confounders** such as households away on summer holiday.
2. **Explainable detectors**, one per fault type. Every flag carries a reason a field team can act on.
3. **A benchmark** that scores the detectors against ground truth, rule by rule.

Standard library only, Python 3.9+.

```
$ python -m meterlab detect data/reads.csv
M0006  spike           2026-07-25 11:45      74.9 kWh in 15 min, 12x this meter's typical use at 11:00 (6.48 kWh)
M0010  vacancy         2026-07-19 .. 07-28   use fell to 47% and the daily profile flattened (shape similarity -0.07); likely unoccupied
M0011  rollback        2026-07-04 03:00      register fell 151.9 kWh (38311.0 -> 38159.1); reset, swap or tamper
M0001  flatline        2026-07-08 .. 07-09   no consumption for 24.5 h; stuck register, outage, bypass or vacancy
...
```

## The interesting problem: tamper or holiday?

A meter whose consumption suddenly falls by half might be bypassed, or the family might be abroad for the summer. A naive "weekly use dropped" rule can't tell the difference, and every false tamper flag costs an inspection visit and a customer's goodwill.

Two explainable rules fix most of it:

- **The drop must persist.** A bypass doesn't switch itself off after a week; a holiday does.
- **The daily shape must survive.** A bypass or partial tamper scales the whole daily curve down, so the afternoon cooling peak and the evening peak are still there, just smaller. An empty home loses its shape and flattens to base load. The detector correlates the hourly profile before the drop with the profile on the low days after it.

Measured on 20 synthetic fleets that were never used while developing the rules (1,200 meters, 124 injected tampers, 253 holidays):

| Rules | Tamper precision | Tamper recall | Holidays flagged as tamper |
|---|---|---|---|
| Weekly drop only | 36% | 98% | 214 / 253 |
| + must persist | 66% | 98% | 62 / 253 |
| + daily shape preserved | **100%** | 97% | **0 / 253** |

Drops whose shape flattened are reported separately as `vacancy`, so nothing is silently discarded.

**Read this table as a demonstration of the method, not a promise.** The synthetic holidays are perfectly flat; real empty homes often keep scheduled cooling or a pool pump running, so on real data the shape check will help a lot but won't be perfect. Use the generator's knobs to make the confounders harder, then re-measure.

## All detectors

Full benchmark on the same 20 unseen fleets (`python -m meterlab bench --seeds 20`):

| Fault | Injected | Detected | Precision | Recall |
|---|---|---|---|---|
| gap | 348 | 348 | 100% | 100% |
| flatline | 177 | 178 | 100% | 100% |
| spike | 245 | 236 | 100% | 96% |
| rollback | 97 | 97 | 100% | 100% |
| sustained_drop | 124 | 120 | 100% | 97% |

Gaps, flatlines and rollbacks are unambiguous in clean synthetic data, so perfect scores there are expected and prove little. Spikes and drops are where the rules matter.

| Detector | Rule | Why this way |
|---|---|---|
| `gap` | Missing 15-minute timestamps | Reported as a range with a count |
| `rollback` | Register value decreases | Meter reset, swap or tamper; always worth a look |
| `flatline` | 6+ hours with zero consumption | Stuck register, outage, bypass or vacancy; ambiguous by nature, so said so in the reason |
| `spike` | Interval > 8x this meter's 90th percentile **for that hour of day** | A single meter-wide limit missed every night-time spike in testing: 30x a small night read is still under the afternoon peak |
| `sustained_drop` | Next week's median daily use < 65% of the previous week's, persisting, with the daily shape preserved | Whole-week windows cancel weekday/weekend patterns; days with gaps, rollbacks or flatlines are excluded so one fault can't masquerade as another |

## How it was tuned

Each improvement came from a measured failure, not from intuition:

1. The first version raised **14 false tamper flags, all on meters that also had a flatline**: days of zero use dragged the weekly median down. Fix: exclude those days.
2. It **missed 4 spikes, all between 00:00 and 01:00**. Fix: per-hour baselines.
3. With holidays added to the generator, precision fell to **36%**. Persistence raised it to 66%.
4. The remaining false flags were **trips still under way when the data ended**. The shape check handles those, once the "after" profile uses only the low days. An earlier version included the day the family came home, which made the empty period look normal.

## Use it

```bash
python -m meterlab generate data/                  # data/reads.csv + data/labels.csv
python -m meterlab detect data/reads.csv           # human-readable events
python -m meterlab detect data/reads.csv --out events.csv
python -m meterlab bench --seeds 20                # the tables above
```

Bring your own data as CSV: `meter,timestamp,register_kwh` (ISO timestamps, cumulative kWh, 15-minute reads). Thresholds are in `meterlab.Thresholds`.

```python
from meterlab import detect, Thresholds
from meterlab.model import read_reads

events = detect(read_reads("reads.csv"), Thresholds(spike_factor=10))
```

## Tests

```bash
pip install pytest && pytest -q
```

13 tests on hand-built series, one per rule: a 5-hour zero run isn't a flatline but a 7.5-hour run is; a night-time spike is caught; a scaled-down drop is tamper but a flattened one is vacancy; a drop that recovers isn't flagged unless persistence is off; a flatline isn't mistaken for a drop. Plus generator determinism, CSV round trips and benchmark matching.

## Background

I work on AMI meter onboarding and analytics across 1M+ meters. This is a clean-room, synthetic-data version of the kind of data-quality rules that sit between the head-end system and billing. No real meter data is included.

## License

MIT
