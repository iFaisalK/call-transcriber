from datetime import datetime
from pathlib import Path

from call_transcriber import __version__
from call_transcriber.core.engine import SETTINGS_SINCE
from call_transcriber.core.redo import RedoFinder, made_with_older_settings, version_tuple
from call_transcriber.core.scanner import Recording
from call_transcriber.core.transcript import format_transcript

WHEN = datetime(2026, 11, 1, 9, 0, 0)


def transcript(path: Path, version: str | None) -> Path:
    text = format_transcript(path.stem + ".wav", 30, WHEN, "base.en", [], app_version=version or "x")
    if version is None:  # written before transcripts had a version line
        text = text.replace("App version: x\n", "")
    path.write_text(text, encoding="utf-8")
    return path


def done(tmp_path, names_and_versions):
    out = []
    for name, version in names_and_versions:
        target = transcript(tmp_path / f"{name}.txt", version)
        out.append((Recording(tmp_path / f"{name}.wav", f"{name}.wav", 10, 1), target))
    return out


# --- which transcripts count as older -----------------------------------------------------------

def test_this_version_writes_transcripts_that_are_not_redone():
    # Otherwise every transcript it writes would at once be "older" and be redone forever.
    assert version_tuple(__version__) >= version_tuple(SETTINGS_SINCE)


def test_a_transcript_without_a_version_line_was_made_with_older_settings(tmp_path):
    assert made_with_older_settings(transcript(tmp_path / "a.txt", None)) is True


def test_versions_before_the_settings_changed_are_older(tmp_path):
    assert made_with_older_settings(transcript(tmp_path / "a.txt", "1.2.0"), since="1.2.1") is True
    assert made_with_older_settings(transcript(tmp_path / "b.txt", "1.2.1"), since="1.2.1") is False
    assert made_with_older_settings(transcript(tmp_path / "c.txt", "1.10.0"), since="1.2.1") is False


def test_files_this_app_did_not_write_are_never_redone(tmp_path):
    notes = tmp_path / "notes.txt"
    notes.write_text("typed by hand\n", encoding="utf-8")
    assert made_with_older_settings(notes) is None
    assert made_with_older_settings(tmp_path / "missing.txt") is None


def test_an_unreadable_version_is_left_alone(tmp_path):
    assert made_with_older_settings(transcript(tmp_path / "a.txt", "edited by hand")) is None


# --- finding them a little at a time ----------------------------------------------------------------

def test_finds_older_transcripts_in_order(tmp_path):
    finder = RedoFinder(since="1.2.1")
    entries = done(tmp_path, [("a", None), ("b", "1.2.1"), ("c", "1.1.0")])
    found = finder.update(entries)
    assert [rec.rel for rec, _ in found.older] == ["a.wav", "c.wav"]
    assert found.unchecked == 0


def test_reads_at_most_the_budget_of_headers_per_scan(tmp_path):
    reads = []

    def counting(path, since):
        reads.append(path.name)
        return made_with_older_settings(path, since)

    finder = RedoFinder(budget=2, since="1.2.1", check=counting)
    entries = done(tmp_path, [("a", None), ("b", None), ("c", None)])
    first = finder.update(entries)
    assert (len(first.older), first.unchecked, len(reads)) == (2, 1, 2)
    second = finder.update(entries)
    assert (len(second.older), second.unchecked, len(reads)) == (3, 0, 3)
    finder.update(entries)
    assert len(reads) == 3  # nothing is read twice


def test_a_redone_transcript_is_not_found_again(tmp_path):
    finder = RedoFinder(since="1.2.1")
    entries = done(tmp_path, [("a", None), ("b", None)])
    finder.update(entries)
    finder.mark_current(entries[0][1])
    assert [rec.rel for rec, _ in finder.update(entries).older] == ["b.wav"]


def test_transcripts_no_longer_there_are_forgotten(tmp_path):
    finder = RedoFinder(since="1.2.1")
    entries = done(tmp_path, [("a", None), ("b", None)])
    finder.update(entries)
    assert [rec.rel for rec, _ in finder.update(entries[1:]).older] == ["b.wav"]
    assert finder.known == 1
