import os
import re
from datetime import datetime
from pathlib import Path

import pytest

from call_transcriber.core.combined import COMBINED_PDF, COMBINED_TXT, CombinedTranscripts
from call_transcriber.core.transcript import Segment, format_transcript

WHEN = datetime(2026, 11, 28, 9, 30)


def transcript(rel, words="Hello there.", model="base.en"):
    return format_transcript(rel, 65, WHEN, model, [Segment(0, 2, words)])


def write(out: Path, name: str, text: str) -> Path:
    path = out / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    return path


class Clock:
    def __init__(self):
        self.now = 1000.0

    def __call__(self):
        return self.now


@pytest.fixture
def out(tmp_path):
    folder = tmp_path / "out"
    folder.mkdir()
    return folder


def combined_text(out):
    return (out / COMBINED_TXT).read_text(encoding="utf-8")


# --- the combined text file ------------------------------------------------------------------

def test_each_new_transcript_is_appended_with_a_divider(out):
    c = CombinedTranscripts(out)
    c.add("a.wav", transcript("a.wav", "First call."))
    c.add("sub/b.mp3", transcript("sub/b.mp3", "Second call."))
    text = combined_text(out)
    assert text.index("Recording: a.wav") < text.index("First call.") < text.index("Recording: sub/b.mp3")
    assert text.count("=" * 60) == 2


def test_a_recording_is_only_included_once(out):
    c = CombinedTranscripts(out)
    c.add("a.wav", transcript("a.wav"))
    c.add("A.WAV", transcript("A.WAV"))
    assert combined_text(out).count("Recording:") == 1


def test_what_is_already_in_the_file_is_remembered_after_a_restart(out):
    CombinedTranscripts(out).add("a.wav", transcript("a.wav"))
    again = CombinedTranscripts(out)
    again.add("a.wav", transcript("a.wav"))
    assert combined_text(out).count("Recording:") == 1


def test_catch_up_adds_existing_transcripts_in_the_order_given(out):
    old = write(out, "old.txt", transcript("old.wav", "Old one."))
    new = write(out, "sub/new.txt", transcript("sub/new.wav", "New one."))
    c = CombinedTranscripts(out)
    assert c.sync([("old.wav", old), ("sub/new.wav", new)]) == 2
    text = combined_text(out)
    assert text.index("Old one.") < text.index("New one.")
    assert c.sync([("old.wav", old), ("sub/new.wav", new)]) == 0


def test_catch_up_skips_files_that_are_not_transcripts_and_files_it_cannot_read(out):
    notes = write(out, "notes.txt", "Some notes someone left here.\n")
    good = write(out, "good.txt", transcript("good.wav"))
    c = CombinedTranscripts(out)
    assert c.sync([("notes.wav", notes), ("gone.wav", out / "gone.txt"), ("good.wav", good)]) == 1
    assert "Some notes" not in combined_text(out)


def test_catch_up_stops_when_asked(out):
    files = [(f"c{i}.wav", write(out, f"c{i}.txt", transcript(f"c{i}.wav"))) for i in range(5)]
    c = CombinedTranscripts(out)
    asked = iter([False, False, True])
    c.sync(files, should_stop=lambda: next(asked, True))
    assert combined_text(out).count("Recording:") == 2


def test_a_deleted_combined_file_is_rebuilt(out):
    a = write(out, "a.txt", transcript("a.wav"))
    c = CombinedTranscripts(out)
    c.sync([("a.wav", a)])
    (out / COMBINED_TXT).unlink()
    assert c.sync([("a.wav", a)]) == 1
    assert combined_text(out).count("Recording: a.wav") == 1


def test_a_failed_write_is_retried_by_the_next_catch_up(out, monkeypatch):
    a = write(out, "a.txt", transcript("a.wav"))
    c = CombinedTranscripts(out)
    real_open = open

    def broken_open(path, *args, **kwargs):
        if str(path).endswith(COMBINED_TXT):
            raise PermissionError(13, "Permission denied")
        return real_open(path, *args, **kwargs)

    monkeypatch.setattr("builtins.open", broken_open)
    c.add("a.wav", transcript("a.wav"))  # logged, not raised
    monkeypatch.setattr("builtins.open", real_open)
    assert c.sync([("a.wav", a)]) == 1


# --- a redone transcript replaces its entry ----------------------------------------------------

def test_a_redone_transcript_replaces_its_entry_in_place(out):
    c = CombinedTranscripts(out)
    for rel in ("a.wav", "b.wav", "c.wav"):
        c.add(rel, transcript(rel, f"Old words of {rel}."))
    c.replace("b.wav", transcript("b.wav", "New words of b.wav."))
    assert "New words" not in combined_text(out)  # gathered, then written in one go
    assert c.rewrite_due(idle=True)
    assert c.rewrite() is True
    text = combined_text(out)
    assert "Old words of b.wav." not in text
    assert text.count("Recording: b.wav") == 1
    assert text.index("Old words of a.wav.") < text.index("New words of b.wav.") < text.index("Old words of c.wav.")
    assert text.startswith("All transcripts")
    assert not c.rewrite_due(idle=True)
    assert list(out.iterdir()) == [out / COMBINED_TXT]  # no temporary file left


def test_while_busy_redone_entries_are_written_at_most_every_interval(out):
    clock = Clock()
    c = CombinedTranscripts(out, clock=clock, pdf_interval=600)
    c.add("a.wav", transcript("a.wav"))
    c.replace("a.wav", transcript("a.wav", "Redone."))
    assert c.rewrite_due(idle=False)  # the first one at once
    c.rewrite()
    c.replace("a.wav", transcript("a.wav", "Redone again."))
    assert not c.rewrite_due(idle=False)
    clock.now += 600
    assert c.rewrite_due(idle=False)


def test_rewriting_makes_the_pdf_due(out):
    c = CombinedTranscripts(out)
    c.add("a.wav", transcript("a.wav"))
    c.write_pdf()
    assert not c.pdf_due(idle=True)
    c.replace("a.wav", transcript("a.wav", "Redone."))
    c.rewrite()
    assert c.pdf_due(idle=True)


def test_a_redone_transcript_not_in_the_file_is_added(out):
    c = CombinedTranscripts(out)
    c.add("a.wav", transcript("a.wav"))
    c.replace("b.wav", transcript("b.wav", "Only now."))
    c.rewrite()
    assert combined_text(out).count("Recording:") == 2
    assert "Only now." in combined_text(out)


def test_a_failed_rewrite_keeps_the_file_and_tries_again(out, monkeypatch):
    c = CombinedTranscripts(out)
    c.add("a.wav", transcript("a.wav", "Old."))
    c.replace("a.wav", transcript("a.wav", "New."))
    real_replace = os.replace

    def locked(src, dst):
        raise PermissionError("open in an editor")

    monkeypatch.setattr(os, "replace", locked)
    assert c.rewrite() is False
    assert "Old." in combined_text(out) and not (out / (COMBINED_TXT + ".partial")).exists()
    monkeypatch.setattr(os, "replace", real_replace)
    assert c.rewrite() is True
    assert "New." in combined_text(out) and "Old." not in combined_text(out)


def test_nothing_to_rewrite_if_the_combined_file_was_deleted(out):
    c = CombinedTranscripts(out)
    c.add("a.wav", transcript("a.wav"))
    c.replace("a.wav", transcript("a.wav", "New."))
    (out / COMBINED_TXT).unlink()
    assert c.rewrite() is False
    assert not (out / COMBINED_TXT).exists()  # the next scan rebuilds it from the transcripts
    assert not c.rewrite_due(idle=True)


# --- the PDF -------------------------------------------------------------------------------------

def pdf_words(path: Path) -> str:
    """The text drawn in an uncompressed PDF (good enough to check what is in it)."""
    return path.read_bytes().decode("latin-1")


def test_the_pdf_holds_every_transcript(out):
    c = CombinedTranscripts(out, compress_pdf=False)
    c.add("a.wav", transcript("a.wav", "First call."))
    c.add("b.wav", transcript("b.wav", "Second call."))
    assert c.write_pdf() is True
    data = (out / COMBINED_PDF).read_bytes()
    assert data.startswith(b"%PDF-") and data.rstrip().endswith(b"%%EOF")
    words = pdf_words(out / COMBINED_PDF)
    assert "Recording: a.wav" in words and "First call." in words and "Second call." in words


def test_long_lines_wrap_and_long_files_span_pages(out):
    c = CombinedTranscripts(out, compress_pdf=False)
    for i in range(40):
        c.add(f"c{i}.wav", transcript(f"c{i}.wav", "word " * 120))
    assert c.write_pdf()
    pages = max(int(n) for n in re.findall(r"/Count (\d+)", pdf_words(out / COMBINED_PDF)))
    assert pages > 5


def test_characters_outside_the_pdf_font_do_not_break_it(out):
    c = CombinedTranscripts(out)
    c.add("a.wav", transcript("a.wav", "Café “quoted” 你好 \U0001f600 done."))
    assert c.write_pdf()


def test_stopping_mid_pdf_keeps_the_previous_pdf_and_leaves_no_temp_file(out):
    c = CombinedTranscripts(out)
    c.add("a.wav", transcript("a.wav"))
    c.write_pdf()
    before = (out / COMBINED_PDF).read_bytes()
    for i in range(30):
        c.add(f"c{i}.wav", transcript(f"c{i}.wav", "word " * 200))
    assert c.write_pdf(should_stop=lambda: True) is False
    assert (out / COMBINED_PDF).read_bytes() == before
    assert sorted(p.name for p in out.iterdir()) == [COMBINED_PDF, COMBINED_TXT]


def test_no_pdf_without_any_transcripts(out):
    c = CombinedTranscripts(out)
    assert c.write_pdf() is False
    assert not (out / COMBINED_PDF).exists()


# --- when the PDF is brought up to date -------------------------------------------------------------

def test_pdf_is_due_once_something_was_added_and_the_queue_is_idle(out):
    clock = Clock()
    c = CombinedTranscripts(out, clock=clock, pdf_interval=600)
    assert not c.pdf_due(idle=True)
    c.add("a.wav", transcript("a.wav"))
    assert c.pdf_due(idle=True)
    c.write_pdf()
    assert not c.pdf_due(idle=True)


def test_while_busy_the_pdf_is_updated_at_most_every_interval(out):
    clock = Clock()
    c = CombinedTranscripts(out, clock=clock, pdf_interval=600)
    c.add("a.wav", transcript("a.wav"))
    assert c.pdf_due(idle=False)  # no PDF yet: make the first one straight away
    c.write_pdf()
    c.add("b.wav", transcript("b.wav"))
    assert not c.pdf_due(idle=False)
    clock.now += 600
    assert c.pdf_due(idle=False)


def test_an_out_of_date_pdf_from_last_time_is_due(out):
    c = CombinedTranscripts(out)
    c.add("a.wav", transcript("a.wav"))
    c.write_pdf()
    c.add("b.wav", transcript("b.wav"))
    os.utime(out / COMBINED_PDF, (1, 1))
    assert CombinedTranscripts(out).pdf_due(idle=True)
    c2 = CombinedTranscripts(out)
    c2.write_pdf()
    assert not CombinedTranscripts(out).pdf_due(idle=True)


def test_a_pdf_that_cannot_be_replaced_is_tried_again_later(out, monkeypatch):
    clock = Clock()
    c = CombinedTranscripts(out, clock=clock, pdf_interval=600)
    c.add("a.wav", transcript("a.wav"))

    def locked(src, dst):  # e.g. open in a PDF reader on Windows
        raise PermissionError(13, "The file is in use")

    monkeypatch.setattr("os.replace", locked)
    assert c.write_pdf() is False
    assert not list(out.glob("*.partial"))
    monkeypatch.undo()
    clock.now += 600
    assert c.pdf_due(idle=False)
