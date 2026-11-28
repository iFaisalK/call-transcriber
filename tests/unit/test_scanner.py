import os
from datetime import datetime

import pytest

from call_transcriber.core.scanner import ListingCache, scan_recordings, transcript_status
from call_transcriber.core.transcript import format_transcript


def make_file(path, mtime=None, data=b"x"):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)
    if mtime is not None:
        os.utime(path, (mtime, mtime))
    return path


def our_transcript(path, owner):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(format_transcript(owner, 1, datetime(2026, 1, 1), "small.en", []), encoding="utf-8")


@pytest.fixture
def folders(tmp_path):
    rec, out = tmp_path / "rec", tmp_path / "out"
    rec.mkdir()
    out.mkdir()
    return rec, out


# --- scanning --------------------------------------------------------------------------

def test_finds_recordings_in_all_subfolders(folders):
    rec, _ = folders
    make_file(rec / "a.wav")
    make_file(rec / "sub" / "b.mp3")
    make_file(rec / "sub" / "deeper" / "c.flac")
    assert sorted(r.rel for r in scan_recordings(rec)) == ["a.wav", "sub/b.mp3", "sub/deeper/c.flac"]


def test_lists_the_oldest_recording_first(folders):
    rec, _ = folders
    make_file(rec / "new.wav", mtime=3_000)
    make_file(rec / "sub" / "old.wav", mtime=1_000)
    make_file(rec / "mid.wav", mtime=2_000)
    assert [r.rel for r in scan_recordings(rec)] == ["sub/old.wav", "mid.wav", "new.wav"]


def test_reports_size_and_modified_time(folders):
    rec, _ = folders
    make_file(rec / "a.wav", mtime=1_000, data=b"12345")
    (r,) = scan_recordings(rec)
    assert (r.size, r.mtime_ns, r.path) == (5, 1_000 * 10**9, rec / "a.wav")


def test_ignores_non_audio_and_hidden_files(folders):
    rec, _ = folders
    make_file(rec / "notes.txt")
    make_file(rec / "._a.wav")
    make_file(rec / "a.wav")
    assert [r.rel for r in scan_recordings(rec)] == ["a.wav"]


@pytest.mark.parametrize("folder", [".snapshot", "$RECYCLE.BIN", "@eaDir", "#recycle", "System Volume Information"])
def test_ignores_system_and_recycle_folders(folders, folder):
    rec, _ = folders
    make_file(rec / folder / "a.wav")
    assert scan_recordings(rec) == []


def test_an_unreachable_recordings_folder_raises(tmp_path):
    with pytest.raises(OSError):
        scan_recordings(tmp_path / "share-is-down")


def test_flags_recordings_that_share_a_base_name_in_one_folder(folders):
    rec, _ = folders
    make_file(rec / "call.wav")
    make_file(rec / "Call.MP3")
    make_file(rec / "other.wav")
    make_file(rec / "sub" / "call.ogg")  # different folder: no clash
    clash = {r.rel: r.clash for r in scan_recordings(rec)}
    assert clash == {"call.wav": True, "Call.MP3": True, "other.wav": False, "sub/call.ogg": False}


# --- skip if done ----------------------------------------------------------------------

def test_a_recording_without_a_transcript_is_not_done(folders):
    rec, out = folders
    make_file(rec / "sub" / "a.wav")
    (r,) = scan_recordings(rec)
    status = transcript_status(rec, out, r)
    assert not status.done
    assert status.target == out / "sub" / "a.txt"


def test_a_recording_with_a_transcript_is_done(folders):
    rec, out = folders
    make_file(rec / "sub" / "a.wav")
    make_file(out / "sub" / "a.txt")
    (r,) = scan_recordings(rec)
    assert transcript_status(rec, out, r).done


def test_a_leftover_partial_file_does_not_count_as_done(folders):
    rec, out = folders
    make_file(rec / "a.wav")
    make_file(out / "a.txt.partial")
    (r,) = scan_recordings(rec)
    assert not transcript_status(rec, out, r).done


# --- two recordings with the same base name ----------------------------------------------

def test_with_a_clash_the_first_one_gets_the_plain_name(folders):
    rec, out = folders
    make_file(rec / "call.wav")
    make_file(rec / "call.mp3")
    for r in scan_recordings(rec):
        assert transcript_status(rec, out, r).target == out / "call.txt"


def test_with_a_clash_the_second_one_gets_its_own_name(folders):
    rec, out = folders
    make_file(rec / "call.wav")
    make_file(rec / "call.mp3")
    our_transcript(out / "call.txt", "call.wav")
    status = {r.rel: transcript_status(rec, out, r) for r in scan_recordings(rec)}
    assert status["call.wav"].done and status["call.wav"].target == out / "call.txt"
    assert not status["call.mp3"].done and status["call.mp3"].target == out / "call.mp3.txt"


def test_with_a_clash_both_are_done_once_both_transcripts_exist(folders):
    rec, out = folders
    make_file(rec / "call.wav")
    make_file(rec / "call.mp3")
    our_transcript(out / "call.txt", "call.wav")
    our_transcript(out / "call.mp3.txt", "call.mp3")
    assert all(transcript_status(rec, out, r).done for r in scan_recordings(rec))


def test_a_clash_arising_later_keeps_the_existing_transcript_with_its_owner(folders):
    rec, out = folders
    make_file(rec / "sub" / "call.wav")
    (first,) = scan_recordings(rec)
    our_transcript(out / "sub" / "call.txt", "sub/call.wav")
    make_file(rec / "sub" / "call.m4a")  # arrives later
    status = {r.rel: transcript_status(rec, out, r) for r in scan_recordings(rec)}
    assert status["sub/call.wav"].done
    assert status["sub/call.m4a"].target == out / "sub" / "call.m4a.txt"


# --- checking many transcripts with one folder listing each ------------------------------

def test_listing_cache_answers_like_the_file_system(folders):
    _, out = folders
    make_file(out / "sub" / "a.txt")
    cache = ListingCache()
    assert cache.exists(out / "sub" / "a.txt")
    assert not cache.exists(out / "sub" / "b.txt")
    assert not cache.exists(out / "missing" / "a.txt")


def test_listing_cache_ignores_case_like_windows_and_macos(folders):
    _, out = folders
    make_file(out / "Call.txt")
    assert ListingCache().exists(out / "call.txt")


def test_listing_cache_lists_each_folder_once(folders, monkeypatch):
    _, out = folders
    make_file(out / "a.txt")
    calls = []
    real = os.listdir
    monkeypatch.setattr(os, "listdir", lambda p: calls.append(p) or real(p))
    cache = ListingCache()
    for name in ["a.txt", "b.txt", "c.txt"]:
        cache.exists(out / name)
    assert len(calls) == 1


def test_status_can_use_the_listing_cache(folders):
    rec, out = folders
    make_file(rec / "a.wav")
    make_file(out / "a.txt")
    (r,) = scan_recordings(rec)
    assert transcript_status(rec, out, r, exists=ListingCache().exists).done


@pytest.mark.parametrize("folder", ["#2024", "@team", "$archive"])
def test_ordinary_folders_with_symbol_names_are_scanned(folders, folder):
    rec, _ = folders
    make_file(rec / folder / "a.wav")
    assert [r.rel for r in scan_recordings(rec)] == [f"{folder}/a.wav"]


def test_folders_that_cannot_be_listed_are_reported(folders):
    rec, _ = folders
    make_file(rec / "sub" / "a.wav")
    if os.name == "nt" or os.geteuid() == 0:
        pytest.skip("needs POSIX permissions, not root")
    (rec / "sub").chmod(0)
    try:
        problems = []
        assert scan_recordings(rec, problems=problems) == []
        assert problems == [rec / "sub"]
    finally:
        (rec / "sub").chmod(0o700)


def test_a_recording_named_like_the_combined_file_gets_its_own_transcript_name(folders):
    rec, out = folders
    make_file(rec / "All Transcripts.wav")
    (out / "All transcripts.txt").write_text("All transcripts...\n", encoding="utf-8")
    (r,) = scan_recordings(rec)
    status = transcript_status(rec, out, r)
    assert not status.done
    assert status.target == out / "All Transcripts.wav.txt"


def test_the_combined_name_is_only_reserved_at_the_top_of_the_transcripts_folder(folders):
    rec, out = folders
    make_file(rec / "team" / "All transcripts.wav")
    (r,) = scan_recordings(rec)
    assert transcript_status(rec, out, r).target == out / "team" / "All transcripts.txt"
