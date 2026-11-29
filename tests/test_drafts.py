import json
import os
import stat
import threading
from pathlib import Path

import pytest

from bp.drafts import DraftError, Drafts, drafts_dir, new_id, open_drafts, text_size, title_of

ORIGIN = {"host": "box", "folder": "f", "path": "/f", "repo": None, "branch": "main"}
OWN = "own-aaaaaaaa"


def make(folder, own=OWN):
    return Drafts(folder, own, ORIGIN)


def put(folder, draft_id, text, updated, origin=ORIGIN):
    (folder / f"{draft_id}.json").write_text(
        json.dumps({"v": 1, "text": text, "updated": updated, "origin": origin}), encoding="utf-8")


def test_drafts_dir_uses_xdg_state_home_then_home():
    assert drafts_dir({"XDG_STATE_HOME": "/s"}) == Path("/s/beautiful-prompter/drafts")
    assert drafts_dir({"HOME": "/h"}) == Path("/h/.local/state/beautiful-prompter/drafts")


def test_new_ids_are_ids_and_differ():
    from bp.drafts import ID_RE
    assert ID_RE.fullmatch(new_id()) and new_id() != new_id()


def test_open_drafts_creates_a_private_folder(tmp_path):
    d = open_drafts({"XDG_STATE_HOME": str(tmp_path)}, OWN, ORIGIN)
    folder = tmp_path / "beautiful-prompter" / "drafts"
    assert d is not None and d.folder == folder and d.own_id == OWN
    assert stat.S_IMODE(folder.stat().st_mode) == 0o700
    assert list(folder.iterdir()) == []      # the writability check leaves nothing behind


def test_open_drafts_leaves_an_existing_folder_as_it_is(tmp_path):
    folder = tmp_path / "beautiful-prompter" / "drafts"
    folder.mkdir(parents=True)
    os.chmod(folder, 0o755)
    assert open_drafts({"XDG_STATE_HOME": str(tmp_path)}, OWN, ORIGIN) is not None
    assert stat.S_IMODE(folder.stat().st_mode) == 0o755


def test_open_drafts_is_none_when_the_folder_cannot_be_used(tmp_path, monkeypatch):
    blocker = tmp_path / "file"
    blocker.write_text("x")
    assert open_drafts({"XDG_STATE_HOME": str(blocker)}, OWN, ORIGIN) is None

    def no_home():
        raise RuntimeError("Could not determine home directory.")
    monkeypatch.setattr(Path, "home", staticmethod(no_home))
    assert open_drafts({}, OWN, ORIGIN) is None


def test_save_writes_one_private_complete_file(tmp_path):
    d = make(tmp_path)
    d.save("# Hi\nbody")
    path = tmp_path / f"{OWN}.json"
    data = json.loads(path.read_text(encoding="utf-8"))
    assert set(data) == {"v", "text", "updated", "origin"}
    assert (data["v"], data["text"], data["origin"]) == (1, "# Hi\nbody", ORIGIN)
    assert isinstance(data["updated"], int) and data["updated"] > 1_700_000_000_000
    assert stat.S_IMODE(path.stat().st_mode) == 0o600
    assert [p.name for p in tmp_path.iterdir()] == [f"{OWN}.json"]      # no temp file left
    assert d.own() == {"text": "# Hi\nbody", "updated": data["updated"]}


@pytest.mark.parametrize("blank", ["", "   ", "\n\t \n"])
def test_blank_text_removes_the_file(tmp_path, blank):
    d = make(tmp_path)
    d.save("x")
    d.save(blank)
    assert d.own() is None and list(tmp_path.iterdir()) == []
    d.save(blank)                                                      # nothing to remove: still fine


def test_others_lists_everything_but_the_own_file_newest_first(tmp_path):
    d = make(tmp_path)
    d.save("mine")
    put(tmp_path, "row-22222222", "## Second\nx", 2000)
    put(tmp_path, "row-11111111", "First", 3000, origin={"host": "other"})
    put(tmp_path, "row-33333333", "Third", 2000)
    assert d.others() == [
        {"id": "row-11111111", "title": "First", "size": 5, "updated": 3000, "origin": {"host": "other"}, "held": False},
        {"id": "row-22222222", "title": "Second", "size": 11, "updated": 2000, "origin": ORIGIN, "held": False},
        {"id": "row-33333333", "title": "Third", "size": 5, "updated": 2000, "origin": ORIGIN, "held": False},
    ]


def test_title_and_size():
    assert title_of("# Hi\nbody") == "Hi"
    assert title_of("\n\n> - 1. Deep\nx") == "Deep"
    assert title_of("###\nnext") == "###"          # no space after the marks: not a marker
    assert title_of("- ") == "-"                   # only markers: the raw line, trimmed
    assert title_of("a\r\nb") == "a"
    assert title_of("") == ""
    assert title_of("x" * 300) == "x" * 200
    assert title_of("\U0001F600" * 201) == "\U0001F600" * 200
    assert text_size("abc") == 3 and text_size("a\U0001F600") == 3 and text_size("") == 0


def test_junk_is_skipped_and_never_touched(tmp_path):
    elsewhere = tmp_path / "elsewhere"
    elsewhere.mkdir()
    put(elsewhere, "real-0000000", "outside", 1)
    folder = tmp_path / "drafts"
    folder.mkdir()
    junk = {
        "notes.txt": b"hello",
        "short.json": b'{"v": 1, "text": "x", "updated": 1}',
        "row-bbbbbbbb.json": b"[]",
        "row-cccccccc.json": b'{"v": 2, "text": "x", "updated": 1}',
        "row-dddddddd.json": b'{"v": 1, "text": 5, "updated": 1}',
        "row-eeeeeeee.json": b"",
        "row-ffffffff.json": b'{"v": 1, "text": "x", "updated": "soon"}',
        ".row-gggggggg.1.tmp": b'{"v": 1, "text": "x", "updated": 1}',
    }
    for name, body in junk.items():
        (folder / name).write_bytes(body)
    (folder / "row-hhhhhhhh.json").symlink_to(elsewhere / "real-0000000.json")
    (folder / "row-iiiiiiii.json").mkdir()
    before = sorted(p.name for p in folder.iterdir())
    assert make(folder).others() == []
    assert sorted(p.name for p in folder.iterdir()) == before
    for name, body in junk.items():
        assert (folder / name).read_bytes() == body


def test_an_entry_without_an_origin_is_listed(tmp_path):
    (tmp_path / "row-11111111.json").write_text('{"v": 1, "text": "x", "updated": 1}')
    assert make(tmp_path).others()[0]["origin"] == {}


def test_save_reports_io_and_recovers(tmp_path):
    folder = tmp_path / "drafts"
    folder.mkdir()
    d = make(folder)
    os.chmod(folder, 0o500)
    try:
        with pytest.raises(DraftError) as err:
            d.save("x")
        assert err.value.code == "io" and err.value.reason
    finally:
        os.chmod(folder, 0o700)
    d.save("x")                                    # writable again: no restart needed
    assert d.own()["text"] == "x"
    folder.joinpath(f"{OWN}.json").unlink()
    folder.rmdir()
    d.save("y")                                    # a deleted folder is created again
    assert d.own()["text"] == "y"


def test_concurrent_saves_leave_a_complete_file(tmp_path):
    d = make(tmp_path)
    texts = [f"text {i} " + "x" * 2000 for i in range(40)]
    threads = [threading.Thread(target=d.save, args=(t,)) for t in texts]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert d.own()["text"] in texts
    assert [p.name for p in tmp_path.iterdir()] == [f"{OWN}.json"]


def test_half_a_surrogate_pair_is_saved_and_listed(tmp_path):
    # A page can send half of an emoji: JSON carries it, UTF-8 cannot.
    d = make(tmp_path)
    d.save("a\ud83d")
    assert d.own()["text"] == "a\ud83d"
    row = make(tmp_path, "peer-0000000").others()[0]
    assert (row["title"], row["size"]) == ("a\ud83d", 2)


import time

import bp.drafts as drafts_mod


def mark(folder, draft_id, age=0.0):
    path = folder / f"{draft_id}.open"
    path.touch()
    stamp = time.time() - age
    os.utime(path, (stamp, stamp))
    return path


def texts_in(folder):
    return sorted(json.loads(p.read_text())["text"] for p in folder.glob("*.json"))


def test_a_marker_holds_for_ten_seconds(tmp_path):
    d = make(tmp_path)
    assert d.is_held("row-11111111") is False
    mark(tmp_path, "row-11111111", age=9)
    assert d.is_held("row-11111111") is True
    mark(tmp_path, "row-11111111", age=11)
    assert d.is_held("row-11111111") is False
    mark(tmp_path, "row-11111111", age=-30)          # a clock that jumped: still live
    assert d.is_held("row-11111111") is True
    assert d.is_held("../x") is False and d.is_held(5) is False


def test_others_marks_held_rows(tmp_path):
    put(tmp_path, "row-11111111", "a", 2)
    put(tmp_path, "row-22222222", "b", 1)
    mark(tmp_path, "row-22222222")
    assert [(o["id"], o["held"]) for o in make(tmp_path).others()] == [("row-11111111", False), ("row-22222222", True)]


def test_hold_creates_the_marker_and_release_removes_it(tmp_path):
    d = make(tmp_path)
    d.hold()
    d.hold()
    assert (tmp_path / f"{OWN}.open").exists() and make(tmp_path, "peer-0000000").is_held(OWN)
    d.release()
    d.release()
    assert not (tmp_path / f"{OWN}.open").exists()
    d.hold()
    d.close()
    assert not (tmp_path / f"{OWN}.open").exists()


def test_hold_keeps_the_marker_fresh(tmp_path, monkeypatch):
    monkeypatch.setattr(drafts_mod, "BEAT_SECONDS", 0.05)
    d = make(tmp_path)
    d.hold()
    try:
        path = mark(tmp_path, OWN, age=60)
        deadline = time.time() + 2
        while time.time() < deadline and time.time() - path.stat().st_mtime > 5:
            time.sleep(0.02)
        assert time.time() - path.stat().st_mtime < 5
    finally:
        d.release()


def test_take_moves_the_row_into_the_own_slot(tmp_path):
    put(tmp_path, "row-11111111", "row text", 1234, origin={"host": "old"})
    d = make(tmp_path)
    assert d.take("row-11111111") == {"text": "row text", "updated": 1234}
    assert d.own() == {"text": "row text", "updated": 1234} and d.others() == []
    assert json.loads((tmp_path / f"{OWN}.json").read_text())["origin"] == {"host": "old"}
    assert [p.name for p in tmp_path.iterdir()] == [f"{OWN}.json"]


def test_take_parks_the_own_text_first(tmp_path):
    put(tmp_path, "row-11111111", "row text", 1234)
    d = make(tmp_path)
    d.save("mine")
    d.take("row-11111111")
    rows = d.others()
    assert d.own()["text"] == "row text"
    assert [o["title"] for o in rows] == ["mine"] and rows[0]["id"] not in (OWN, "row-11111111")


def test_take_refuses_a_held_row(tmp_path):
    put(tmp_path, "row-11111111", "row text", 1234)
    mark(tmp_path, "row-11111111")
    d = make(tmp_path)
    d.save("mine")
    with pytest.raises(DraftError) as err:
        d.take("row-11111111")
    assert err.value.code == "held" and texts_in(tmp_path) == ["mine", "row text"] and d.own()["text"] == "mine"


@pytest.mark.parametrize("bad", ["row-99999999", "../x", "", "a" * 300, OWN, 5, None, "row-bbbbbbbb"])
def test_take_of_a_missing_or_bad_id_is_gone(tmp_path, bad):
    outside = tmp_path / "x.json"
    outside.write_text('{"v": 1, "text": "outside", "updated": 1}')
    folder = tmp_path / "drafts"
    folder.mkdir()
    (folder / "row-bbbbbbbb.json").write_text("[]")          # junk is not a row
    d = make(folder)
    d.save("mine")
    with pytest.raises(DraftError) as err:
        d.take(bad)
    assert err.value.code == "gone" and d.own()["text"] == "mine" and d.others() == []
    assert outside.exists() and (folder / "row-bbbbbbbb.json").read_text() == "[]"


def test_two_takers_one_wins_and_no_text_is_lost(tmp_path):
    put(tmp_path, "row-11111111", "row text", 1234)
    a, b = make(tmp_path, "own-aaaaaaaa"), make(tmp_path, "own-bbbbbbbb")
    a.save("a text")
    b.save("b text")
    gate, results = threading.Barrier(2), {}

    def go(name, d):
        gate.wait()
        try:
            d.take("row-11111111")
            results[name] = "ok"
        except DraftError as exc:
            results[name] = exc.code
    threads = [threading.Thread(target=go, args=("a", a)), threading.Thread(target=go, args=("b", b))]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert sorted(results.values()) == ["gone", "ok"]
    assert texts_in(tmp_path) == ["a text", "b text", "row text"]
    loser = a if results["a"] == "gone" else b
    assert loser.own()["text"] in ("a text", "b text")       # the loser's own slot is untouched


def test_park_moves_the_own_file_to_a_new_id(tmp_path):
    d = make(tmp_path)
    assert d.park() is None
    d.save("mine")
    parked = d.park()
    assert parked not in (None, OWN) and d.own() is None
    assert [(o["id"], o["title"]) for o in d.others()] == [(parked, "mine")]


def test_remove_skips_own_held_and_unknown(tmp_path):
    outside = tmp_path / "keep.json"
    outside.write_text("{}")
    folder = tmp_path / "drafts"
    folder.mkdir()
    d = make(folder)
    d.save("mine")
    put(folder, "row-11111111", "a", 1)
    put(folder, "row-22222222", "b", 2)
    mark(folder, "row-22222222")
    asked = ["row-11111111", "row-11111111", "row-22222222", OWN, "row-99999999", "../keep", "", 5, None]
    assert d.remove(asked) == ["row-11111111"]
    assert texts_in(folder) == ["b", "mine"] and outside.exists()
    assert d.remove("row-22222222") == [] and d.remove(None) == []      # not a list: nothing


def test_discard_removes_only_the_own_file(tmp_path):
    d = make(tmp_path)
    d.discard()                                                         # nothing there: no error
    d.save("mine")
    put(tmp_path, "row-11111111", "a", 1)
    d.discard()
    assert texts_in(tmp_path) == ["a"]


def test_a_stale_marker_goes_with_its_row(tmp_path):
    # A killed process leaves its marker behind; it must not pile up in the folder.
    put(tmp_path, "row-11111111", "a", 1)
    put(tmp_path, "row-22222222", "b", 2)
    mark(tmp_path, "row-11111111", age=60)
    mark(tmp_path, "row-22222222", age=60)
    d = make(tmp_path)
    d.take("row-11111111")
    assert d.remove(["row-22222222"]) == ["row-22222222"]
    assert sorted(p.name for p in tmp_path.iterdir()) == [f"{OWN}.json"]


def test_a_save_is_on_disk_before_it_replaces_the_stored_copy(tmp_path, monkeypatch):
    # Without the sync, a power cut right after the rename can leave an empty file under the final name.
    order = []
    real_sync, real_replace = os.fsync, os.replace

    def sync(fd):
        order.append("sync")
        return real_sync(fd)

    def replace(src, dst):
        order.append("replace")
        return real_replace(src, dst)

    monkeypatch.setattr(os, "fsync", sync)
    monkeypatch.setattr(os, "replace", replace)
    make(tmp_path).save("x")
    assert order == ["sync", "replace"]
