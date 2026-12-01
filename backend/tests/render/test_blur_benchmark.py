"""Smoke test for the blur benchmark script (``vibe.benchmark.blur``): it measures, and the
measurement is sane. The real timings come from running the script, not from this test."""

import numpy as np

from vibe.benchmark.blur import Case, measure, old_blur, render_table, run_cases
from vibe.render.effects import _blur


def test_measure_returns_ordered_percentiles() -> None:
    p50, p95 = measure(lambda: np.zeros(10), iterations=2, warmup=0)
    assert 0 <= p50 <= p95


def test_old_and_new_blur_agree_on_the_benchmark_region() -> None:
    region = np.random.default_rng(1).integers(0, 256, (120, 160, 3), dtype=np.uint8)
    old = old_blur(region, 0.5).astype(np.int16)
    new = _blur(region, 0.5).astype(np.int16)
    assert old.shape == new.shape
    assert np.abs(old - new).mean() < 10  # noise is blurred away by both; they stay close


def test_run_cases_reports_each_case_and_prints() -> None:
    cases = [Case("tiny", "box", (120, 160), (60, 80)), Case("tiny", "wide", (120, 160), (40, 100))]
    rows = run_cases(cases, iterations=2, warmup=0)
    assert [(r.frame, r.box) for r in rows] == [("tiny", "box"), ("tiny", "wide")]
    assert all(r.old_p50_ms >= 0 and r.new_p50_ms >= 0 for r in rows)
    hw = {"cpu": "test cpu", "os": "test", "python": "3", "numpy": "2"}
    text = render_table(rows, hw)
    assert "test cpu" in text and "box (60x80)" in text
