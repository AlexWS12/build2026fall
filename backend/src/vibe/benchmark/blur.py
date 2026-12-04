"""Blur speed (F-53): the renderer's blur before and after the reduced-resolution change.

    uv run python -m vibe.benchmark.blur [--iterations 20] [--warmup 2] [--out results.json]

Synthetic frames (random noise, so the picture can't make the blur faster or slower) at 720p and
1080p. Each case blurs one rectangle at strength 0.5 (the default): with the old algorithm (a
private copy below: float64, full resolution, three box passes) and with the current
``vibe.render.effects._blur``. Times are wall-clock per call, p50 and p95 over ``--iterations``
calls after ``--warmup`` untimed ones. Blur runs on the CPU, so the CPU and the other hardware
details are printed with the numbers (CLAUDE.md, "Honesty").
"""

import argparse
import json
import platform
import sys
import time
from collections.abc import Callable
from dataclasses import asdict, dataclass
from functools import partial
from pathlib import Path

import numpy as np

from vibe.modules import doctor
from vibe.render.effects import BLUR_PASSES, BLUR_RADIUS, DEFAULT_STRENGTH, _blur

FRAMES = {"720p": (720, 1280), "1080p": (1080, 1920)}
"""Frame sizes as (height, width)."""

BOXES: list[tuple[str, tuple[int, int] | None]] = [
    ("200x300", (200, 300)),
    ("400x600", (400, 600)),
    ("quarter frame", None),
]
"""Box sizes as (height, width) in pixels. ``None`` is a quarter of the frame: half its height
and half its width."""


def old_blur(region: np.ndarray, strength: float) -> np.ndarray:
    """The blur as it was before F-53: float64, full resolution, ``BLUR_PASSES`` box passes.
    A private copy so the benchmark keeps comparing against the same algorithm."""

    def box_rows(a: np.ndarray, radius: int) -> np.ndarray:
        padded = np.pad(a, ((radius + 1, radius), (0, 0), (0, 0)), mode="edge")
        sums = np.cumsum(padded, axis=0)
        width = 2 * radius + 1
        return (sums[width:] - sums[:-width]) / width

    h, w = region.shape[:2]
    lo, hi = BLUR_RADIUS
    radius = max(2, round(min(h, w) * (lo + (hi - lo) * strength)))
    out = region.astype(np.float64)
    for _ in range(BLUR_PASSES):
        out = box_rows(out, radius)
        out = box_rows(out.transpose(1, 0, 2), radius).transpose(1, 0, 2)
    return np.clip(np.rint(out), 0, 255).astype(region.dtype)


def new_blur(region: np.ndarray, strength: float) -> np.ndarray:
    return _blur(region, strength)


@dataclass(frozen=True)
class Case:
    frame: str
    box: str
    frame_size: tuple[int, int]
    box_size: tuple[int, int]


@dataclass(frozen=True)
class Row:
    frame: str
    box: str
    box_size: tuple[int, int]
    old_p50_ms: float
    old_p95_ms: float
    new_p50_ms: float
    new_p95_ms: float

    @property
    def speedup(self) -> float:
        return self.old_p50_ms / self.new_p50_ms if self.new_p50_ms else float("inf")


def default_cases() -> list[Case]:
    cases = []
    for frame_name, (fh, fw) in FRAMES.items():
        for box_name, size in BOXES:
            bh, bw = (fh // 2, fw // 2) if size is None else size
            cases.append(Case(frame_name, box_name, (fh, fw), (bh, bw)))
    return cases


def measure(
    fn: Callable[[], np.ndarray], *, iterations: int, warmup: int = 2
) -> tuple[float, float]:
    """Time ``fn`` over ``iterations`` calls and return its (p50, p95) in milliseconds."""
    for _ in range(warmup):
        fn()
    times = []
    for _ in range(iterations):
        start = time.perf_counter()
        fn()
        times.append((time.perf_counter() - start) * 1000)
    a = np.asarray(times)
    return round(float(np.percentile(a, 50)), 2), round(float(np.percentile(a, 95)), 2)


def run_cases(cases: list[Case], *, iterations: int, warmup: int = 2) -> list[Row]:
    """Time the old and the new blur on one synthetic frame per case, blurring a centred box."""
    rng = np.random.default_rng(0)
    rows = []
    for case in cases:
        fh, fw = case.frame_size
        bh, bw = case.box_size
        frame = rng.integers(0, 256, (fh, fw, 3), dtype=np.uint8)
        y, x = (fh - bh) // 2, (fw - bw) // 2
        region = frame[y : y + bh, x : x + bw]
        old_p50, old_p95 = measure(
            partial(old_blur, region, DEFAULT_STRENGTH), iterations=iterations, warmup=warmup
        )
        new_p50, new_p95 = measure(
            partial(new_blur, region, DEFAULT_STRENGTH), iterations=iterations, warmup=warmup
        )
        rows.append(Row(case.frame, case.box, case.box_size, old_p50, old_p95, new_p50, new_p95))
    return rows


def hardware() -> dict[str, object]:
    """The machine the numbers were taken on."""
    return {
        "cpu": _cpu_name(),
        "os": f"{platform.system()} {platform.release()}",
        "python": platform.python_version(),
        "numpy": np.__version__,
    }


def _cpu_name() -> str:
    """The marketing name, e.g. "12th Gen Intel(R) Core(TM) i5-12450H"."""
    if sys.platform == "win32":
        import winreg

        try:
            with winreg.OpenKey(
                winreg.HKEY_LOCAL_MACHINE,
                r"HARDWARE\DESCRIPTION\System\CentralProcessor\0",
            ) as key:
                name, _ = winreg.QueryValueEx(key, "ProcessorNameString")
                return str(name).strip()
        except OSError:
            pass
    return doctor.probe().cpu


def render_table(rows: list[Row], hw: dict[str, object]) -> str:
    lines = [
        f"hardware: CPU {hw['cpu']}; {hw['os']}; "
        f"Python {hw['python']}; numpy {hw['numpy']}; blur on the CPU",
        f"strength {DEFAULT_STRENGTH}; times are ms per call (p50 / p95)",
        "",
        f"{'frame':<6} {'box (h x w)':<15} {'old float64':>22} {'new (reduced)':>22}"
        f" {'speedup':>8}",
    ]
    for r in rows:
        old = f"{r.old_p50_ms:8.2f} / {r.old_p95_ms:8.2f}"
        new = f"{r.new_p50_ms:8.2f} / {r.new_p95_ms:8.2f}"
        lines.append(
            f"{r.frame:<6} {r.box + ' (' + str(r.box_size[0]) + 'x' + str(r.box_size[1]) + ')':<15}"
            f" {old:>22} {new:>22} {r.speedup:7.1f}x"
        )
    return "\n".join(lines) + "\n"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m vibe.benchmark.blur", description=__doc__)
    parser.add_argument("--iterations", type=int, default=20, help="timed calls per case")
    parser.add_argument("--warmup", type=int, default=2, help="untimed calls per case")
    parser.add_argument("--out", type=Path, help="also write the results as JSON here")
    args = parser.parse_args(argv)
    if args.iterations < 1 or args.warmup < 0:
        parser.error("--iterations must be at least 1 and --warmup at least 0")

    hw = hardware()
    rows = run_cases(default_cases(), iterations=args.iterations, warmup=args.warmup)
    print(render_table(rows, hw), end="")
    if args.out:
        data = {"hardware": hw, "rows": [{**asdict(r), "speedup": r.speedup} for r in rows]}
        args.out.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")
        print(f"wrote {args.out}", file=sys.stderr)
    return 0


if __name__ == "__main__":
    sys.exit(main())
