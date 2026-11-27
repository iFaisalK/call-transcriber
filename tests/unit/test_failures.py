from datetime import datetime

from call_transcriber.core.failures import FailureStore


def store(tmp_path):
    return FailureStore(tmp_path / "failures.json")


def test_a_recorded_failure_matches_the_unchanged_file(tmp_path):
    s = store(tmp_path)
    s.record("/rec/bad.wav", name="bad.wav", reason="Not a valid audio file", size=10, mtime_ns=5)
    assert s.is_failed("/rec/bad.wav", size=10, mtime_ns=5)


def test_a_changed_file_no_longer_counts_as_failed(tmp_path):
    s = store(tmp_path)
    s.record("/rec/bad.wav", "bad.wav", "corrupt", size=10, mtime_ns=5)
    assert not s.is_failed("/rec/bad.wav", size=11, mtime_ns=5)
    assert not s.is_failed("/rec/bad.wav", size=10, mtime_ns=6)


def test_other_files_are_not_failed(tmp_path):
    s = store(tmp_path)
    s.record("/rec/bad.wav", "bad.wav", "corrupt", 10, 5)
    assert not s.is_failed("/rec/good.wav", 10, 5)


def test_the_list_survives_a_restart(tmp_path):
    store(tmp_path).record("/rec/bad.wav", "bad.wav", "corrupt", 10, 5)
    again = store(tmp_path)
    assert again.is_failed("/rec/bad.wav", 10, 5)
    assert [(f.name, f.reason) for f in again.all()] == [("bad.wav", "corrupt")]


def test_failing_again_updates_the_entry_instead_of_adding_one(tmp_path):
    s = store(tmp_path)
    s.record("/rec/bad.wav", "bad.wav", "first", 10, 5)
    s.record("/rec/bad.wav", "bad.wav", "second", 12, 6)
    assert [f.reason for f in s.all()] == ["second"]
    assert len(s) == 1


def test_remove_clears_an_entry_and_saves(tmp_path):
    s = store(tmp_path)
    s.record("/rec/bad.wav", "bad.wav", "corrupt", 10, 5)
    s.remove("/rec/bad.wav")
    assert len(store(tmp_path)) == 0


def test_removing_an_unknown_path_is_harmless(tmp_path):
    store(tmp_path).remove("/rec/never.wav")


def test_prune_keeps_only_entries_the_caller_wants(tmp_path):
    s = store(tmp_path)
    s.record("/rec/a.wav", "a.wav", "x", 1, 1)
    s.record("/rec/b.wav", "b.wav", "x", 1, 1)
    s.prune(keep=lambda path: path == "/rec/b.wav")
    assert [f.name for f in store(tmp_path).all()] == ["b.wav"]


def test_list_shows_the_newest_failure_first(tmp_path):
    s = store(tmp_path)
    s.record("/rec/old.wav", "old.wav", "x", 1, 1, when=datetime(2026, 1, 1, 9, 0))
    s.record("/rec/new.wav", "new.wav", "x", 1, 1, when=datetime(2026, 1, 2, 9, 0))
    assert [f.name for f in s.all()] == ["new.wav", "old.wav"]


def test_a_damaged_list_file_starts_empty_instead_of_crashing(tmp_path):
    (tmp_path / "failures.json").write_text("{ not json", encoding="utf-8")
    assert len(store(tmp_path)) == 0
