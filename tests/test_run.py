import os
import time
"""tinyclean run as a command on a small library, the way the workers run it."""
import csv
import subprocess

import pytest

from conftest import make_video, needs_ffmpeg, probe, run_cli

pytestmark = needs_ffmpeg

CONVERT = ["--encoder", "x265", "--x265-preset", "ultrafast", "--profile", "live", "--jobs", "1",
           "--min-age", "0", "--min-free-gb", "0"]


@pytest.fixture
def home(tmp_path):
    h = tmp_path / "home"
    h.mkdir()
    return h


@pytest.fixture
def movies(tmp_path):
    lib = tmp_path / "Movies"
    make_video(lib / "Film A (2001)" / "Film.A.2001.mkv", seconds=6, channels=6,
               subs=[("eng", "English"), ("spa", "Spanish")])
    return lib


def ledger_rows(home):
    with open(home / ".tinyclean" / "ledger.csv", newline="") as f:
        return list(csv.DictReader(f))


def test_convert_makes_a_clean_copy_and_leaves_the_original(tc, movies, home):
    original = movies / "Film A (2001)" / "Film.A.2001.mkv"
    before = original.stat().st_size
    out = run_cli(movies, *CONVERT, home=home).stdout
    copy = movies / "Film A (2001)" / "Clean" / "Film.A.2001-noidea.mkv"
    assert copy.is_file(), out
    assert original.stat().st_size == before
    info = probe(copy)
    streams = info["streams"]
    assert [s["codec_name"] for s in streams if s["codec_type"] == "video"] == ["hevc"]
    assert [s["channels"] for s in streams if s["codec_type"] == "audio"] == [2]
    assert [s["tags"]["language"] for s in streams if s["codec_type"] == "subtitle"] == ["eng"]
    assert tc.has_tag(info)
    assert [r["result"] for r in ledger_rows(home)] == ["done"]


def test_check_reports_and_changes_nothing(movies, home):
    run_cli(movies, *CONVERT, home=home)
    out = run_cli(movies, "--check", home=home).stdout
    assert "1 passed the checks" in out and "Check only: nothing changed." in out
    assert (movies / "Film A (2001)" / "Film.A.2001.mkv").is_file()


def test_replace_swaps_in_the_copy_and_removes_the_empty_clean_folder(movies, home):
    run_cli(movies, *CONVERT, home=home)
    out = run_cli(movies, "--replace", "--yes", home=home).stdout
    folder = movies / "Film A (2001)"
    assert "Replaced 1 file(s)" in out
    assert not (folder / "Film.A.2001.mkv").exists()
    assert (folder / "Film.A.2001-noidea.mkv").is_file()
    assert not (folder / "Clean").exists()


def test_a_second_run_finds_nothing_to_do(movies, home):
    run_cli(movies, *CONVERT, home=home)
    run_cli(movies, "--replace", "--yes", home=home)
    out = run_cli(movies, *CONVERT, home=home).stdout
    assert "0 file(s) to look at" in out


def test_replace_needs_confirmation_when_not_interactive(movies, home):
    run_cli(movies, *CONVERT, home=home)
    result = run_cli(movies, "--replace", home=home, check=False)
    assert result.returncode != 0 and "add --yes" in result.stderr
    assert (movies / "Film A (2001)" / "Film.A.2001.mkv").is_file()


def test_a_short_copy_is_never_used_to_replace(movies, home):
    folder = movies / "Film A (2001)"
    (folder / "Clean").mkdir()
    subprocess.run(["ffmpeg", "-v", "error", "-i", str(folder / "Film.A.2001.mkv"), "-t", "2", "-c", "copy",
                    str(folder / "Clean" / "Film.A.2001-noidea.mkv")], check=True)
    out = run_cli(movies, "--replace", "--yes", home=home).stdout
    assert "PROBLEM" in out and "length differs" in out and "Nothing to replace." in out
    assert (folder / "Film.A.2001.mkv").is_file()
    assert (folder / "Clean" / "Film.A.2001-noidea.mkv").is_file()


def test_a_clean_folder_holding_something_else_is_kept(movies, home):
    run_cli(movies, *CONVERT, home=home)
    note = movies / "Film A (2001)" / "Clean" / "my notes.txt"
    note.write_text("keep me")
    run_cli(movies, "--replace", "--yes", home=home)
    assert note.read_text() == "keep me"


def test_a_failed_move_keeps_the_original(tc, cfg, movies, home, monkeypatch):
    run_cli(movies, *CONVERT, home=home)

    def refuse(*args):
        raise OSError("NAS went away")
    monkeypatch.setattr(tc.os, "replace", refuse)
    tc.replace_originals([str(movies)], cfg, yes=True)
    folder = movies / "Film A (2001)"
    assert (folder / "Film.A.2001.mkv").is_file()
    assert (folder / "Clean" / "Film.A.2001-noidea.mkv").is_file()


def test_a_damaged_original_fails_with_a_reason_and_leaves_no_copy(tmp_path, home):
    lib = tmp_path / "Movies"
    good = make_video(tmp_path / "good.mkv", seconds=40)
    folder = lib / "Broken (2002)"
    folder.mkdir(parents=True)
    data = good.read_bytes()
    (folder / "Broken.mkv").write_bytes(data[:len(data) // 2] + b"\0" * (len(data) - len(data) // 2))
    run_cli(lib, *CONVERT, home=home)
    rows = ledger_rows(home)
    assert rows[-1]["result"] == "failed" and "damaged or incomplete" in rows[-1]["notes"]
    assert not (folder / "Clean").exists()


def test_rename_suffix_restores_the_tag_only_on_tinyclean_files(tmp_path, home):
    lib = tmp_path / "Movies"
    made = make_video(lib / "Film C (2003) {tmdb-3}" / "Film C (2003).mkv", metadata=[("TINYCLEAN", "v8.0")])
    fresh = make_video(lib / "Film D (2004) {tmdb-4}" / "Film D (2004).mkv")
    out = run_cli(lib, "--rename-suffix", "--yes", home=home).stdout
    assert "Renamed 1 file(s)" in out
    assert not made.exists() and made.with_name("Film C (2003)-noidea.mkv").is_file()
    assert fresh.is_file()


def test_already_efficient_hevc_is_remuxed_not_re_encoded(tmp_path, home):
    lib = tmp_path / "Episodes"
    make_video(lib / "Show" / "S01" / "Show - S01E01.mkv", vcodec="libx265", audio=False, extra=["-b:v", "20k"])
    out = run_cli(lib, *CONVERT, home=home).stdout
    assert "already efficient" in out
    copy = lib / "Show" / "S01" / "Clean" / "Show - S01E01-noidea.mkv"
    assert [s["codec_name"] for s in probe(copy)["streams"] if s["codec_type"] == "video"] == ["hevc"]
    assert [r["result"] for r in ledger_rows(home)] == ["done"]


def test_progress_lines_and_folder_limit(tmp_path, home):
    import json
    lib = tmp_path / "Movies"
    make_video(lib / "A (2001)" / "A.mkv")
    make_video(lib / "B (2002)" / "B.mkv")
    out = run_cli(lib, *CONVERT, "--folders", "1", "--progress-lines", home=home).stdout
    assert "Only the first 1 show/movie folder(s) this run." in out
    records = [json.loads(l[len("@progress "):]) for l in out.splitlines() if l.startswith("@progress ")]
    assert records and records[-1]["files_total"] == 1 and records[-1]["files_finished"] == 1
    assert records[-1]["converted"] == 1 and records[-1]["active"] == []
    assert (lib / "A (2001)" / "Clean").is_dir() and not (lib / "B (2002)" / "Clean").exists()


def test_shows_are_listed_and_their_profiles_saved(tc, tmp_path, home):
    """The dashboard's per-show choice: list shows with their saved profile, save new ones."""
    import json
    lib = tmp_path / "Episodes"
    make_video(lib / "Recess" / "S01" / "Recess - S01E01.mkv", seconds=2)
    make_video(lib / "The Wire" / "Season 1" / "The Wire - S01E01.mkv", seconds=2)
    shows = json.loads(run_cli("--list-shows", "--min-age", "0", "--", lib, home=home).stdout)
    assert [(s["name"], s["files"], s["profile"]) for s in shows] == [("Recess", 1, None), ("The Wire", 1, None)]
    saved = run_cli("--set-profiles", json.dumps({shows[0]["show"]: "animated"}), home=home).stdout
    assert json.loads(saved) == {"saved": 1}
    again = json.loads(run_cli("--list-shows", "--min-age", "0", "--", lib, home=home).stdout)
    assert [s["profile"] for s in again] == ["animated", None]
    bad = run_cli("--set-profiles", json.dumps({"x": "cartoon"}), home=home, check=False)
    assert bad.returncode != 0


def test_a_file_stopped_for_memory_next_to_others_is_retried_alone(tc, tmp_path, home, monkeypatch, capsys):
    lib = tmp_path / "Movies"
    for name in ("Film A (2001)", "Film B (2002)"):
        make_video(lib / name / f"{name}.mkv", seconds=4)
    real = tc.run_ffmpeg
    stopped = set()

    def first_try_runs_out_of_memory(cmd, total, label, progress, src_fps=None):
        src = cmd[cmd.index("-i") + 1]
        if src not in stopped:                      # each file's first try: memory runs low
            stopped.add(src)
            return tc.LOW_MEMORY, ["stopped: memory ran low (100 MB free, floor 256 MB)"]
        return real(cmd, total, label, progress, src_fps)

    monkeypatch.setattr(tc, "run_ffmpeg", first_try_runs_out_of_memory)
    monkeypatch.setenv("HOME", str(home))
    args = [a if a != "1" else "2" for a in CONVERT]          # --jobs 2
    monkeypatch.setattr("sys.argv", ["tinyclean", str(lib), *args])
    tc.main()
    out = capsys.readouterr().out
    assert out.count("[later] memory ran low") == 2, out
    assert "Trying 2 file(s) again on their own" in out
    assert "Converted 2, failed/skipped 0." in out
    for name in ("Film A (2001)", "Film B (2002)"):
        assert (lib / name / "Clean" / f"{name}-noidea.mkv").is_file()
    assert [r["result"] for r in ledger_rows(home)] == ["done", "done"]


def test_with_one_job_a_memory_stop_fails_the_file(tc, tmp_path, home, monkeypatch, capsys):
    lib = tmp_path / "Movies"
    make_video(lib / "Film A (2001)" / "Film A (2001).mkv", seconds=4)
    monkeypatch.setattr(tc, "run_ffmpeg", lambda *a, **k: (tc.LOW_MEMORY, ["stopped: memory ran low (1 MB free)"]))
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setattr("sys.argv", ["tinyclean", str(lib), *CONVERT])
    tc.main()
    out = capsys.readouterr().out
    assert "needs more memory than the container has" in out and "[later]" not in out


def test_progress_lines_never_run_into_other_output(tc, tmp_path, home, monkeypatch, capsys):
    lib = tmp_path / "Movies"
    for name in ("Film A (2001)", "Film B (2002)"):
        make_video(lib / name / f"{name}.mkv", seconds=4)
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setattr("sys.argv", ["tinyclean", str(lib), *CONVERT, "--progress-lines"])
    real = tc.run_ffmpeg

    def slow(*a, **k):                         # give the progress ticker time to write while files run
        time.sleep(2.5)
        return real(*a, **k)

    monkeypatch.setattr(tc, "run_ffmpeg", slow)
    tc.main()
    lines = capsys.readouterr().out.splitlines()
    assert any(l.startswith("@progress ") for l in lines)
    assert not [l for l in lines if "@progress" in l and not l.startswith("@progress ")]


def test_a_deleted_clean_copy_is_made_again(tc, movies, home):
    """You delete a bad Clean copy and run Convert on the file again: it is converted again,
    not skipped because the state still says done."""
    run_cli(movies, *CONVERT, home=home)
    clean = next(movies.rglob("Clean/*-noidea.mkv"))
    clean.unlink()
    out = run_cli(movies, *CONVERT, home=home).stdout
    assert "0 file(s) to look at" not in out, out
    assert clean.is_file()


def test_files_that_failed_before_are_named_when_skipped(tc, tmp_path, home):
    lib = tmp_path / "Movies"
    bad = lib / "Broken (2001)" / "Broken (2001).mp4"
    bad.parent.mkdir(parents=True)
    bad.write_bytes(b"not a video" * 1000)
    old = time.time() - 3600
    os.utime(bad, (old, old))
    run_cli(lib, *CONVERT, home=home)
    out = run_cli(lib, *CONVERT, home=home).stdout
    assert "failed in an earlier run and are skipped" in out and "Broken (2001).mp4" in out, out


def test_check_does_not_call_split_parts_duplicates(tmp_path, home):
    """Danny Phantom 'Reign Storm - pt1' and '- pt2' are one episode in two files, not two copies."""
    d = tmp_path / "Episodes" / "Danny Phantom (2003)" / "Season 02"
    d.mkdir(parents=True)
    for n in ("pt1", "pt2"):
        (d / f"Danny Phantom (2003) - S02E04 - Reign Storm - {n}-noidea.mkv").write_bytes(b"x")
    (d / "Danny Phantom (2003) - S02E08-E09-noidea.mkv").write_bytes(b"x")
    (d / "Danny Phantom (2003) - S02E08 - The Fright Before Christmas-noidea.mkv").write_bytes(b"x")
    out = run_cli(tmp_path / "Episodes", "--check", home=home).stdout
    assert "S02E08" in out and "Reign Storm" not in out


def test_a_claim_lets_only_one_worker_take_a_file(tc, tmp_path):
    """Two workers on one folder: the first claim wins, a stale claim from a dead worker is taken over."""
    film = tmp_path / "Film (2001)" / "Film.mkv"
    film.parent.mkdir(parents=True)
    film.write_bytes(b"x")
    (film.parent / tc.CLEAN_DIR).mkdir()
    temp = film.parent / tc.CLEAN_DIR / f"{tc.TEMP_PREFIX}Film{tc.SUFFIX}.mkv"
    assert tc.take_claim(film, temp)
    assert not tc.take_claim(film, temp)            # the other worker skips it
    old = time.time() - 2 * tc.CLAIM_STALE_SECONDS
    os.utime(tc.claim_file(film), (old, old))
    assert tc.take_claim(film, temp)                # nobody is writing: stale, taken over
    assert tc.original_for_temp(tc.claim_file(film)) == film
    assert tc.find_unfinished([tmp_path]) == []      # a claim alone is not an unfinished conversion


@needs_ffmpeg
def test_convert_skips_a_file_another_worker_claimed(movies, home, tc):
    film = movies / "Film A (2001)" / "Film.A.2001.mkv"
    (film.parent / tc.CLEAN_DIR).mkdir()
    tc.claim_file(film).write_text("other-worker 1\n")
    out = run_cli(movies, *CONVERT, home=home).stdout
    assert "another worker is converting it" in out
    assert not tc.has_clean_copy(film)
    tc.claim_file(film).unlink()
    out = run_cli(movies, *CONVERT, home=home).stdout
    assert tc.has_clean_copy(film) and not tc.claim_file(film).exists()   # released when done


@needs_ffmpeg
def test_two_workers_on_one_folder_convert_each_film_once(tmp_path, tc):
    import sys as _sys
    from conftest import SCRIPT
    lib = tmp_path / "Movies"
    films = [lib / f"Film {c} (200{i})" / f"Film.{c}.mkv" for i, c in enumerate("ABCD")]
    for f in films:
        make_video(f, seconds=8, size="640x360")
    procs = []
    for w in ("w1", "w2"):
        h = tmp_path / w
        h.mkdir()
        procs.append(subprocess.Popen([_sys.executable, str(SCRIPT), str(lib), *CONVERT],
                                      stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True,
                                      env={"HOME": str(h), "PATH": "/usr/local/bin:/usr/bin:/bin"}))
    outs = [p.communicate(timeout=600)[0] for p in procs]
    assert all(p.returncode == 0 for p in procs), outs
    for f in films:
        clean = f.parent / tc.CLEAN_DIR
        made = [x for x in clean.iterdir() if x.suffix == ".mkv"]
        assert len(made) == 1 and made[0].name.endswith(f"{tc.SUFFIX}.mkv"), (f, list(clean.iterdir()))
        assert not [x for x in clean.iterdir() if x.name.startswith(tc.TEMP_PREFIX)]
    assert sum(o.count("[done]") for o in outs) == len(films), outs
