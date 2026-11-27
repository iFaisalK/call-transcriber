from datetime import date

from call_transcriber.core.stats import DailyCounter


class Today:
    def __init__(self, d):
        self.d = d

    def __call__(self):
        return self.d


def test_starts_at_zero(tmp_path):
    assert DailyCounter(tmp_path / "stats.json").value == 0


def test_counts_up(tmp_path):
    c = DailyCounter(tmp_path / "stats.json")
    c.increment()
    c.increment()
    assert c.value == 2


def test_count_survives_a_restart_on_the_same_day(tmp_path):
    today = Today(date(2026, 11, 27))
    DailyCounter(tmp_path / "stats.json", today=today).increment()
    assert DailyCounter(tmp_path / "stats.json", today=today).value == 1


def test_count_resets_on_a_new_day(tmp_path):
    today = Today(date(2026, 11, 27))
    c = DailyCounter(tmp_path / "stats.json", today=today)
    c.increment()
    today.d = date(2026, 11, 28)
    assert c.value == 0
    c.increment()
    assert c.value == 1


def test_a_damaged_file_starts_at_zero(tmp_path):
    (tmp_path / "stats.json").write_text("garbage", encoding="utf-8")
    assert DailyCounter(tmp_path / "stats.json").value == 0
