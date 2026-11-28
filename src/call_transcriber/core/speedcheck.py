"""Measure how fast this computer transcribes with different numbers of CPU cores.

Core count alone predicts badly: on an Apple M5, 8 threads on one recording were no faster than
4, because the work is limited by memory speed. So the check times real work the way the app
does it: for each core count, the recordings at once that those cores are split into (see
parallel.py) each transcribe a real 60-second call together. It recommends the fastest.
"""

from __future__ import annotations

import threading
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Callable

RESOURCES = Path(__file__).resolve().parents[1] / "resources"
SPEED_SAMPLE = RESOURCES / "speedcheck" / "call-60s.flac"
WARMUP_SAMPLE = RESOURCES / "selftest" / "sample.wav"
FIVE_MINUTES = 300.0


class SpeedCheckCancelled(Exception):
    pass


@dataclass(frozen=True)
class SpeedResult:
    threads: int  # CPU cores in all
    seconds: float  # time per copy of the sample (the time for all of them, divided by how many ran at once)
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
    """A few core counts up to all of them: 2, 4, half, all but two, and all."""
    cpus = cpu_count or 4
    if cpus <= 3:
        return list(range(1, cpus + 1))
    return sorted(n for n in {2, 4, cpus // 2, cpus - 2, cpus} if 1 <= n <= cpus)


def recommend(results: list[SpeedResult]) -> int:
    """The fastest; a tie goes to fewer cores."""
    return min(results, key=lambda r: (r.seconds, r.threads)).threads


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
    split: Callable[[int], tuple[int, int]] = lambda cores: (1, cores),
) -> list[SpeedResult]:
    """Time `sample` at each core count, using the same engine processes as real work."""
    from .engine import StopRequested

    results = []
    for index, cores in enumerate(thread_counts, start=1):
        if should_cancel():
            raise SpeedCheckCancelled()
        if progress:
            progress(index, len(thread_counts), cores)
        at_once, each = split(cores)
        engines = []
        try:
            for _ in range(at_once):
                engines.append(engine_factory(model_dir, model_name, each))
            for engine in engines:
                engine.transcribe(warmup, should_cancel)  # first run after loading is not typical
            started = clock()
            durations = _together(engines, sample, should_cancel)
            results.append(SpeedResult(cores, (clock() - started) / at_once, durations[0]))
        except StopRequested:
            raise SpeedCheckCancelled() from None
        finally:
            for engine in engines:
                engine.close()
    return results


def _together(engines, sample: Path, should_cancel) -> list[float]:
    """Each engine transcribes the sample at the same time; their audio lengths."""
    if len(engines) == 1:
        return [engines[0].transcribe(sample, should_cancel).duration]
    outcomes: list = [None] * len(engines)

    def work(i, engine):
        try:
            outcomes[i] = engine.transcribe(sample, should_cancel)
        except BaseException as exc:
            outcomes[i] = exc

    threads = [threading.Thread(target=work, args=(i, e), daemon=True) for i, e in enumerate(engines)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    for outcome in outcomes:
        if isinstance(outcome, BaseException):
            raise outcome
    return [o.duration for o in outcomes]
