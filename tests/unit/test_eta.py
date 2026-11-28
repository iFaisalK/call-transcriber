import pytest

from call_transcriber.core.eta import TimeLeftEstimator, format_time_left


def test_no_estimate_until_a_few_recordings_are_done():
    eta = TimeLeftEstimator(min_files=3)
    assert eta.estimate([(".mp3", 1000)]) is None
    eta.record(".mp3", 1000, 2.0)
    eta.record(".mp3", 1000, 2.0)
    assert eta.estimate([(".mp3", 1000)]) is None
    eta.record(".mp3", 1000, 2.0)
    assert eta.estimate([(".mp3", 1000)]) == pytest.approx(2.0)


def test_estimate_scales_with_the_size_of_what_is_waiting():
    eta = TimeLeftEstimator(min_files=2)
    eta.record(".mp3", 1000, 2.0)
    eta.record(".mp3", 3000, 6.0)  # 2 ms per byte
    assert eta.estimate([(".mp3", 500), (".mp3", 4500)]) == pytest.approx(10.0)


def test_nothing_waiting_means_no_time_left():
    eta = TimeLeftEstimator(min_files=1)
    eta.record(".mp3", 1000, 2.0)
    assert eta.estimate([]) == 0


def test_only_recent_recordings_count_so_a_new_core_count_shows_quickly():
    eta = TimeLeftEstimator(window=2, min_files=1)
    eta.record(".mp3", 1000, 100.0)  # before the change: slow
    eta.record(".mp3", 1000, 1.0)
    eta.record(".mp3", 1000, 1.0)
    assert eta.estimate([(".mp3", 1000)]) == pytest.approx(1.0)


def test_each_file_type_has_its_own_rate():
    # A second of WAV takes far more bytes than a second of MP3.
    eta = TimeLeftEstimator(min_files=1)
    eta.record(".wav", 10_000, 1.0)
    eta.record(".mp3", 1_000, 1.0)
    assert eta.estimate([(".wav", 10_000), (".mp3", 1_000)]) == pytest.approx(2.0)


def test_file_types_are_matched_without_regard_to_case():
    eta = TimeLeftEstimator(min_files=1)
    eta.record(".MP3", 1000, 4.0)
    eta.record(".wav", 1000, 1.0)
    assert eta.estimate([(".mp3", 1000)]) == pytest.approx(4.0)


def test_a_file_type_not_seen_yet_uses_the_overall_rate():
    eta = TimeLeftEstimator(min_files=2)
    eta.record(".mp3", 1000, 1.0)
    eta.record(".wav", 1000, 3.0)  # overall: 2 ms per byte
    assert eta.estimate([(".m4a", 1000)]) == pytest.approx(2.0)


def test_empty_files_give_no_rate():
    eta = TimeLeftEstimator(min_files=1)
    eta.record(".mp3", 0, 1.0)
    assert eta.estimate([(".mp3", 1000)]) is None


@pytest.mark.parametrize("seconds, text", [
    (0, "less than a minute"),
    (59, "less than a minute"),
    (60, "about 1 minute"),
    (12 * 60 + 20, "about 12 minutes"),
    (59 * 60 + 50, "about 1 hour"),
    (2.5 * 3600, "about 2 hours 30 minutes"),
    (3600 + 4 * 60, "about 1 hour"),
    (3 * 3600 + 58 * 60, "about 4 hours"),
    (26.3 * 3600, "about 26 hours"),
    (72 * 3600, "about 3 days"),
    (4.4 * 86400, "about 4 days"),
])
def test_time_left_reads_naturally(seconds, text):
    assert format_time_left(seconds) == text
