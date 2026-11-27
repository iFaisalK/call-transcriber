from pathlib import Path

import pytest

from call_transcriber.core.paths import (
    alternate_transcript_path,
    folder_problem,
    is_audio_file,
    primary_transcript_path,
)


# --- which files count as recordings -------------------------------------------------

@pytest.mark.parametrize("name", ["call.wav", "call.mp3", "call.m4a", "call.ogg", "call.flac"])
def test_supported_audio_extensions_are_recordings(name):
    assert is_audio_file(name)


def test_extension_check_ignores_case():
    assert is_audio_file("CALL-0001.WAV")
    assert is_audio_file("Call.Mp3")


@pytest.mark.parametrize("name", ["notes.txt", "call.wav.txt", "call.aac", "call", "call.wav.part"])
def test_other_files_are_not_recordings(name):
    assert not is_audio_file(name)


@pytest.mark.parametrize("name", ["._call.wav", ".hidden.mp3", "~$call.wav"])
def test_hidden_and_system_helper_files_are_not_recordings(name):
    # "._call.wav" is a macOS AppleDouble file that appears on network shares.
    assert not is_audio_file(name)


# --- path mirroring --------------------------------------------------------------------

def test_transcript_mirrors_a_top_level_recording(tmp_path):
    rec, out = tmp_path / "rec", tmp_path / "out"
    assert primary_transcript_path(rec, out, rec / "call.wav") == out / "call.txt"


def test_transcript_mirrors_the_subfolder_layout(tmp_path):
    rec, out = tmp_path / "rec", tmp_path / "out"
    recording = rec / "2026" / "11" / "agent-7" / "call 42.m4a"
    assert primary_transcript_path(rec, out, recording) == out / "2026" / "11" / "agent-7" / "call 42.txt"


def test_transcript_keeps_dots_in_the_base_name(tmp_path):
    rec, out = tmp_path / "rec", tmp_path / "out"
    recording = rec / "call.2026.11.27.mp3"
    assert primary_transcript_path(rec, out, recording) == out / "call.2026.11.27.txt"


def test_alternate_name_keeps_the_audio_extension(tmp_path):
    rec, out = tmp_path / "rec", tmp_path / "out"
    recording = rec / "sub" / "call.mp3"
    assert alternate_transcript_path(rec, out, recording) == out / "sub" / "call.mp3.txt"


def test_recording_outside_the_recordings_folder_is_rejected(tmp_path):
    with pytest.raises(ValueError):
        primary_transcript_path(tmp_path / "rec", tmp_path / "out", tmp_path / "elsewhere" / "x.wav")


# --- refusing folders that would feed on their own output ------------------------------

def test_separate_folders_are_accepted(tmp_path):
    (tmp_path / "rec").mkdir()
    assert folder_problem(tmp_path / "rec", tmp_path / "out") is None


def test_missing_choices_are_reported(tmp_path):
    assert "recordings" in folder_problem(None, tmp_path / "out").lower()
    assert "transcripts" in folder_problem(tmp_path, None).lower()


def test_recordings_folder_must_exist(tmp_path):
    assert "recordings" in folder_problem(tmp_path / "missing", tmp_path / "out").lower()


def test_same_folder_is_refused(tmp_path):
    assert folder_problem(tmp_path, tmp_path) is not None


def test_transcripts_inside_recordings_is_refused(tmp_path):
    assert folder_problem(tmp_path, tmp_path / "transcripts") is not None


def test_recordings_inside_transcripts_is_refused(tmp_path):
    (tmp_path / "out" / "rec").mkdir(parents=True)
    assert folder_problem(tmp_path / "out" / "rec", tmp_path / "out") is not None


def test_sibling_with_shared_name_prefix_is_not_nested(tmp_path):
    # "/x/rec" and "/x/rec-transcripts" share a prefix but are not nested.
    (tmp_path / "rec").mkdir()
    assert folder_problem(tmp_path / "rec", tmp_path / "rec-transcripts") is None


def test_nesting_through_a_symlink_is_refused(tmp_path):
    (tmp_path / "rec").mkdir()
    (tmp_path / "rec" / "out").mkdir()
    link = tmp_path / "link-to-out"
    try:
        link.symlink_to(tmp_path / "rec" / "out")
    except OSError:
        pytest.skip("this account cannot create symbolic links")
    assert folder_problem(tmp_path / "rec", link) is not None


def test_nesting_check_ignores_case_on_case_insensitive_systems(tmp_path):
    (tmp_path / "Rec").mkdir()
    if not (tmp_path / "rec").exists():
        pytest.skip("file system is case-sensitive")
    assert folder_problem(tmp_path / "Rec", tmp_path / "rec" / "out") is not None
