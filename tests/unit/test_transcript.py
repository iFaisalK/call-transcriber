from datetime import datetime

import pytest

from call_transcriber import __version__
from call_transcriber.core import transcript as tr
from call_transcriber.core.transcript import (
    Segment,
    cleanup_partial_files,
    format_timestamp,
    format_transcript,
    read_header,
    replace_transcript_atomically,
    transcript_owner,
    write_transcript_atomically,
)

WHEN = datetime(2026, 11, 27, 14, 5, 9)


# --- timestamps ------------------------------------------------------------------------

@pytest.mark.parametrize(
    "seconds, expected",
    [(0, "00:00"), (5.2, "00:05"), (59.999, "00:59"), (65.4, "01:05"), (600, "10:00"), (3605, "60:05")],
)
def test_timestamps_are_minutes_and_seconds(seconds, expected):
    assert format_timestamp(seconds) == expected


# --- transcript text -------------------------------------------------------------------

def test_header_then_one_line_per_segment():
    text = format_transcript(
        recording_name="sub/call-1.wav",
        duration=295.4,
        transcribed_at=WHEN,
        model="small.en",
        segments=[Segment(0.0, 4.2, " Hello, thank you for calling."), Segment(64.9, 70.0, "How can I help? ")],
    )
    assert text.splitlines() == [
        "Recording: sub/call-1.wav",
        "Length: 04:55",
        "Transcribed: 2026-11-27 14:05:09",
        "Model: small.en",
        f"App version: {__version__}",
        "",
        "[00:00] Hello, thank you for calling.",
        "[01:04] How can I help?",
    ]


def test_the_app_version_can_be_given():
    text = format_transcript("call.wav", 1, WHEN, "small.en", [], app_version="9.8.7")
    assert "App version: 9.8.7" in text.splitlines()


def test_recording_name_uses_forward_slashes():
    text = format_transcript("sub\\deeper\\call.wav", 1, WHEN, "small.en", [])
    assert text.splitlines()[0] == "Recording: sub/deeper/call.wav"


def test_no_speech_is_stated_rather_than_left_blank():
    text = format_transcript("call.wav", 12, WHEN, "small.en", [])
    assert text.splitlines()[-1] == "(No speech detected.)"


def test_blank_segments_are_left_out():
    text = format_transcript("call.wav", 12, WHEN, "small.en", [Segment(1, 2, "  "), Segment(3, 4, "Yes.")])
    assert text.splitlines()[6:] == ["[00:03] Yes."]


def test_transcript_ends_with_a_newline():
    assert format_transcript("call.wav", 1, WHEN, "small.en", [Segment(0, 1, "Hi.")]).endswith("\n")


# --- whose transcript is this ------------------------------------------------------------

def test_owner_is_read_from_the_header(tmp_path):
    f = tmp_path / "call.txt"
    f.write_text(format_transcript("sub/call.wav", 1, WHEN, "small.en", []), encoding="utf-8")
    assert transcript_owner(f) == "sub/call.wav"


def test_owner_of_a_file_without_our_header_is_unknown(tmp_path):
    f = tmp_path / "notes.txt"
    f.write_text("some notes\n", encoding="utf-8")
    assert transcript_owner(f) is None


def test_owner_of_a_missing_file_is_unknown(tmp_path):
    assert transcript_owner(tmp_path / "missing.txt") is None


def test_header_fields_are_read_up_to_the_blank_line(tmp_path):
    f = tmp_path / "call.txt"
    f.write_text(format_transcript("sub/call.wav", 65, WHEN, "base.en", [Segment(0, 1, "Model: not a header.")],
                                   app_version="1.2.1"), encoding="utf-8")
    assert read_header(f) == {"Recording": "sub/call.wav", "Length": "01:05", "Transcribed": "2026-11-27 14:05:09",
                              "Model": "base.en", "App version": "1.2.1"}


def test_header_of_a_transcript_from_before_version_lines_has_none(tmp_path):
    f = tmp_path / "call.txt"
    f.write_text("Recording: call.wav\nLength: 00:01\nTranscribed: 2026-11-01 09:00:00\nModel: base.en\n\n[00:00] Hi.\n",
                 encoding="utf-8")
    assert "App version" not in read_header(f)


def test_header_of_a_file_this_app_did_not_write_is_unknown(tmp_path):
    f = tmp_path / "notes.txt"
    f.write_text("Model: something\n", encoding="utf-8")
    assert read_header(f) is None
    assert read_header(tmp_path / "missing.txt") is None


# --- writing without ever leaving a half-written transcript ------------------------------

def test_write_creates_folders_and_the_complete_file(tmp_path):
    target = tmp_path / "a" / "b" / "call.txt"
    write_transcript_atomically(target, "Recording: call.wav\n")
    assert target.read_text(encoding="utf-8") == "Recording: call.wav\n"
    assert list(target.parent.iterdir()) == [target]


def test_write_keeps_unicode(tmp_path):
    target = tmp_path / "call.txt"
    write_transcript_atomically(target, "café £200\n")
    assert target.read_text(encoding="utf-8") == "café £200\n"


def test_write_never_overwrites_an_existing_transcript(tmp_path):
    target = tmp_path / "call.txt"
    target.write_text("original", encoding="utf-8")
    with pytest.raises(FileExistsError):
        write_transcript_atomically(target, "new")
    assert target.read_text(encoding="utf-8") == "original"
    assert list(tmp_path.iterdir()) == [target]


def test_a_failed_rename_leaves_neither_transcript_nor_temp_file(tmp_path, monkeypatch):
    def broken_rename(src, dst):
        raise OSError("network share went away")

    monkeypatch.setattr(tr.os, "rename", broken_rename)
    target = tmp_path / "call.txt"
    with pytest.raises(OSError):
        write_transcript_atomically(target, "text")
    assert list(tmp_path.iterdir()) == []


def test_the_temp_file_is_what_cleanup_looks_for(tmp_path, monkeypatch):
    seen = []

    def spy_rename(src, dst):
        seen.append(str(src))
        raise OSError("stop here")

    monkeypatch.setattr(tr.os, "rename", spy_rename)
    with pytest.raises(OSError):
        write_transcript_atomically(tmp_path / "call.txt", "text")
    assert seen == [str(tmp_path / "call.txt.partial")]


# --- replacing a transcript with a redone one ------------------------------------------------

def test_replace_swaps_in_the_complete_new_transcript(tmp_path):
    target = tmp_path / "call.txt"
    target.write_text("old", encoding="utf-8")
    replace_transcript_atomically(target, "new")
    assert target.read_text(encoding="utf-8") == "new"
    assert list(tmp_path.iterdir()) == [target]


def test_a_failed_replace_keeps_the_old_transcript_and_no_temp_file(tmp_path, monkeypatch):
    def broken_replace(src, dst):
        raise OSError("network share went away")

    monkeypatch.setattr(tr.os, "replace", broken_replace)
    target = tmp_path / "call.txt"
    target.write_text("old", encoding="utf-8")
    with pytest.raises(OSError):
        replace_transcript_atomically(target, "new")
    assert target.read_text(encoding="utf-8") == "old"
    assert list(tmp_path.iterdir()) == [target]


# --- cleaning up leftovers from a crash or power cut --------------------------------------

def test_cleanup_removes_leftover_temp_files_in_all_subfolders(tmp_path):
    (tmp_path / "sub").mkdir()
    (tmp_path / "a.txt.partial").write_text("half")
    (tmp_path / "sub" / "b.txt.partial").write_text("half")
    assert cleanup_partial_files(tmp_path) == 2
    assert not (tmp_path / "a.txt.partial").exists()
    assert not (tmp_path / "sub" / "b.txt.partial").exists()


def test_cleanup_keeps_transcripts_and_unrelated_files(tmp_path):
    keep = [tmp_path / "a.txt", tmp_path / "notes.partial", tmp_path / "b.docx"]
    for f in keep:
        f.write_text("keep")
    assert cleanup_partial_files(tmp_path) == 0
    assert all(f.exists() for f in keep)


def test_cleanup_of_a_missing_folder_does_nothing(tmp_path):
    assert cleanup_partial_files(tmp_path / "missing") == 0
