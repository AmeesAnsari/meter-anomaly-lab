import math
from datetime import datetime, timedelta

import pytest

from meterlab import FleetSpec, Thresholds, detect, evaluate, generate
from meterlab.model import INTERVAL, Event, Read, read_events, read_reads, write_events, write_reads

T0 = datetime(2026, 7, 1)
DAY = 96


def profile(hour: float) -> float:
    """A daily curve with clear peaks, like a cooled home."""
    return 0.3 + 0.6 * math.exp(-((hour - 15) / 3) ** 2) + 0.4 * math.exp(-((hour - 20.5) / 2) ** 2)


def series(days=28, usage=None, skip=(), jumps=None, meter="M1"):
    """Build register reads from a usage function f(step, time) -> kWh per interval."""
    usage = usage or (lambda i, t: profile(t.hour + t.minute / 60))
    reads, reg = [], 1000.0
    for i in range(days * DAY):
        t = T0 + i * INTERVAL
        reg += usage(i, t) + (jumps or {}).get(i, 0.0)
        if i not in skip:
            reads.append(Read(meter, t, round(reg, 3)))
    return reads


def kinds(events):
    return sorted(e.kind for e in events)


def test_clean_meter_has_no_events():
    assert detect(series()) == []


def test_gap():
    events = detect(series(skip=range(500, 510)))
    assert kinds(events) == ["gap"] and events[0].detail == "10 reads missing"
    assert events[0].start == T0 + 500 * INTERVAL


def test_rollback():
    events = detect(series(jumps={700: -120}))
    assert kinds(events) == ["rollback"] and "fell" in events[0].detail


def test_flatline_needs_six_hours():
    short = series(usage=lambda i, t: 0.0 if 300 <= i < 320 else profile(t.hour))  # 5 h
    long = series(usage=lambda i, t: 0.0 if 300 <= i < 330 else profile(t.hour))  # 7.5 h
    assert detect(short) == []
    assert kinds(detect(long)) == ["flatline"]


def test_night_spike_is_caught():
    night = 10 * DAY + 4  # 01:00
    events = detect(series(usage=lambda i, t: profile(t.hour) * (30 if i == night else 1)))
    assert kinds(events) == ["spike"] and "01:00" in events[0].detail


def test_sustained_drop_with_same_shape_is_tamper():
    events = detect(series(usage=lambda i, t: profile(t.hour) * (0.4 if i >= 14 * DAY else 1)))
    assert kinds(events) == ["sustained_drop"] and events[0].start == T0 + timedelta(days=14)
    assert "possible tamper" in events[0].detail


def test_flat_drop_is_vacancy_not_tamper():
    events = detect(series(usage=lambda i, t: 0.12 if i >= 14 * DAY else profile(t.hour)))
    assert kinds(events) == ["vacancy"]


def test_drop_that_recovers_is_not_flagged():
    events = detect(series(usage=lambda i, t: profile(t.hour) * (0.4 if 10 * DAY <= i < 18 * DAY else 1)))
    assert events == []
    # ...unless persistence is switched off.
    assert kinds(detect(series(usage=lambda i, t: profile(t.hour) * (0.4 if 10 * DAY <= i < 18 * DAY else 1)),
                        Thresholds(persist_days=0))) == ["sustained_drop"]


def test_flatline_is_not_mistaken_for_a_drop():
    events = detect(series(usage=lambda i, t: 0.0 if 12 * DAY <= i < 16 * DAY else profile(t.hour)))
    assert kinds(events) == ["flatline"]


def test_generator_is_deterministic_and_labelled():
    a, la = generate(FleetSpec(meters=10, seed=3))
    b, lb = generate(FleetSpec(meters=10, seed=3))
    assert a == b and la == lb
    assert {e.kind for e in la} <= {"gap", "flatline", "spike", "rollback", "sustained_drop", "vacation"}
    assert len({r.meter for r in a}) == 10


def test_benchmark_matching():
    label = Event("M1", "spike", T0, T0)
    assert evaluate([label], [Event("M1", "spike", T0, T0)])[2].precision == 1.0
    wrong_meter = evaluate([label], [Event("M2", "spike", T0, T0)])[2]
    assert wrong_meter.precision == 0.0 and wrong_meter.recall == 0.0


def test_csv_round_trip(tmp_path):
    reads = series(days=1)
    write_reads(tmp_path / "r.csv", reads)
    assert list(read_reads(tmp_path / "r.csv")) == reads
    events = [Event("M1", "gap", T0, T0 + INTERVAL, "x")]
    write_events(tmp_path / "e.csv", events)
    assert read_events(tmp_path / "e.csv") == events


def test_detectors_on_a_generated_fleet():
    reads, labels = generate(FleetSpec(meters=30, seed=11))
    scores = {s.kind: s for s in evaluate(labels, detect(reads))}
    assert scores["gap"].recall == 1.0 and scores["rollback"].precision == 1.0
    assert scores["sustained_drop"].precision >= 0.8
