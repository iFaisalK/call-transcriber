"""Measure how fast this computer transcribes with different numbers of CPU cores.

Core count alone predicts badly: on an Apple M5, 8 threads were no faster than 4, because
the work is limited by memory speed. So the check simply times a real 60-second call at a
few core counts and recommends the fewest cores that come within 10% of the fastest
(leaving the rest free keeps the computer responsive).
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from pathlib import Path
from typing import Callable

RESOURCES = Path(__file__).resolve().parents[1] / "resources"
SPEED_SAMPLE = RESOURCES / "speedcheck" / "call-60s.flac"
WARMUP_SAMPLE = RESOURCES / "selftest" / "sample.wav"
GOOD_ENOUGH = 1.10  # within 10% of the fastest counts as just as good
FIVE_MINUTES = 300.0


class SpeedCheckCancelled(Exception):
    pass


@dataclass(frozen=True)
class SpeedResult:
    threads: int
    seconds: float  # time to transcribe the sample
    audio_seconds: float  # length of the sample

    @property
    def times_real_time(self) -> float:
        return self.audio_seconds / self.seconds

    @property
    def seconds_per_five_minutes(self) -> float:
        return self.seconds * FIVE_MINUTES / self.audio_seconds


def format_duration(seconds: float) -> str:
    seconds = round(seconds)
    return f"{seconds} s" if seconds < 90 else f"{seconds // 60} min {seconds % 60} s"


def candidate_threads(cpu_count: int | None) -> list[int]:
    """Even core counts up to 8, never more than the computer has (about 1 to 3 minutes in all)."""
    cpus = cpu_count or 4
    if cpus <= 2:
        return sorted({1, cpus})
    counts = [n for n in (2, 4, 6, 8) if n <= cpus]
    if cpus < 8 and cpus not in counts:
        counts.append(cpus)
    return counts


def recommend(results: list[SpeedResult]) -> int:
    fastest = min(r.seconds for r in results)
    return min(r.threads for r in results if r.seconds <= fastest * GOOD_ENOUGH)


def _default_engine(model_dir, model_name, cpu_threads):
    from .engine import SubprocessTranscriber

    return SubprocessTranscriber(model_dir, model_name, cpu_threads=cpu_threads)


def run_speed_check(
    model_dir: Path,
    model_name: str,
    thread_counts: list[int],
    *,
    sample: Path = SPEED_SAMPLE,
    warmup: Path = WARMUP_SAMPLE,
    engine_factory=_default_engine,
    progress: Callable[[int, int, int], None] | None = None,
    should_cancel: Callable[[], bool] = lambda: False,
    clock: Callable[[], float] = time.monotonic,
) -> list[SpeedResult]:
    """Time `sample` at each core count, using the same engine process as real work."""
    from .engine import StopRequested

    results = []
    for index, threads in enumerate(thread_counts, start=1):
        if should_cancel():
            raise SpeedCheckCancelled()
        if progress:
            progress(index, len(thread_counts), threads)
        engine = engine_factory(model_dir, model_name, threads)
        try:
            engine.transcribe(warmup, should_cancel)  # first run after loading is not typical
            started = clock()
            result = engine.transcribe(sample, should_cancel)
            results.append(SpeedResult(threads, clock() - started, result.duration))
        except StopRequested:
            raise SpeedCheckCancelled() from None
        finally:
            engine.close()
    return results
