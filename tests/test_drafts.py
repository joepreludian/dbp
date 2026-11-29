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
