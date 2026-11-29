import json
import os
import socket
import time
import urllib.error
import urllib.request

import pytest

from bp.drafts import Drafts
from bp.server import Outcome, PrompterServer

CFG = {"mode": "write", "token": "tok-123", "title": None, "version": "0"}


@pytest.fixture
def srv():
    server = PrompterServer(dict(CFG), "127.0.0.1", 0)
    server.start()
    yield server
    server.close()


def url(srv, path):
    return f"http://127.0.0.1:{srv.port}{path}"


def get(srv, path):
    try:
        with urllib.request.urlopen(url(srv, path), timeout=5) as res:
            return res.status, res.read().decode()
    except urllib.error.HTTPError as err:
        return err.code, err.read().decode()


def post(srv, path, obj, raw=None):
    data = raw if raw is not None else json.dumps(obj).encode()
    req = urllib.request.Request(
        url(srv, path), data=data, headers={"Content-Type": "application/json"}, method="POST"
    )
    try:
        with urllib.request.urlopen(req, timeout=5) as res:
            return res.status, json.loads(res.read().decode())
    except urllib.error.HTTPError as err:
        body = err.read().decode()
        return err.code, (json.loads(body) if body else {})


def test_ephemeral_port_assigned(srv):
    assert srv.port > 0 and srv.token == "tok-123"


def test_get_without_token_is_403(srv):
    assert get(srv, "/")[0] == 403


def test_get_with_token_serves_page(srv):
    status, body = get(srv, "/?k=tok-123")
    assert status == 200 and 'id="bp-config"' in body


def test_get_unknown_path_with_token_is_404(srv):
    assert get(srv, "/nope?k=tok-123")[0] == 404


def test_favicon_without_token_is_403_and_server_still_waits(srv):
    assert get(srv, "/favicon.ico")[0] == 403
    assert post(srv, "/answer", {"k": "tok-123", "text": "still here"})[0] == 200
    assert srv.wait(1) == Outcome("answer", "still here")


def test_answer_sets_outcome(srv):
    status, body = post(srv, "/answer", {"k": "tok-123", "text": "héllo 🚀"})
    assert status == 200 and body == {"ok": True}
    assert srv.wait(1) == Outcome("answer", "héllo 🚀")


def test_cancel_outcome(srv):
    assert post(srv, "/cancel", {"k": "tok-123"})[0] == 200
    assert srv.wait(1) == Outcome("cancel", None)


def test_second_post_is_409(srv):
    assert post(srv, "/answer", {"k": "tok-123", "text": "first"})[0] == 200
    status, body = post(srv, "/answer", {"k": "tok-123", "text": "second"})
    assert status == 409 and body["ok"] is False
    assert srv.wait(1) == Outcome("answer", "first")


def test_wrong_token_post_is_403_and_does_not_resolve(srv):
    assert post(srv, "/answer", {"k": "nope", "text": "x"})[0] == 403
    assert srv.wait(0.2) == Outcome("timeout", None)


def test_missing_token_post_is_403(srv):
    assert post(srv, "/answer", {"text": "x"})[0] == 403


def test_malformed_json_is_400_and_server_keeps_waiting(srv):
    assert post(srv, "/answer", None, raw=b"{not json")[0] == 400
    assert post(srv, "/answer", {"k": "tok-123", "text": 5})[0] == 400
    assert post(srv, "/answer", {"k": "tok-123"})[0] == 400
    assert post(srv, "/answer", {"k": "tok-123", "text": "ok now"})[0] == 200
    assert srv.wait(1) == Outcome("answer", "ok now")


def test_large_answer_round_trips(srv):
    text = "x" * (1024 * 1024)
    assert post(srv, "/answer", {"k": "tok-123", "text": text})[0] == 200
    assert srv.wait(2).text == text


def test_timeout_outcome(srv):
    assert srv.wait(0.2) == Outcome("timeout", None)


def test_oversized_content_length_is_rejected_before_reading(srv):
    import socket
    with socket.create_connection(("127.0.0.1", srv.port), timeout=5) as sock:
        sock.sendall(
            b"POST /answer HTTP/1.1\r\nHost: x\r\nContent-Type: application/json\r\n"
            b"Content-Length: 104857600\r\n\r\n"
        )
        head = sock.recv(64)
    assert head.startswith(b"HTTP/1.0 413") or head.startswith(b"HTTP/1.1 413")
    assert srv.wait(0.2) == Outcome("timeout", None)


def test_fixed_port_can_be_reused_immediately():
    first = PrompterServer(dict(CFG), "127.0.0.1", 0)
    first.start()
    port = first.port
    assert post(first, "/answer", {"k": "tok-123", "text": "bye"})[0] == 200
    first.wait(1)
    second = PrompterServer(dict(CFG), "127.0.0.1", port)
    assert second.port == port
    second.close()


def test_binding_does_no_name_lookup(monkeypatch):
    def lookup(*args):
        raise AssertionError(f"name lookup while binding: {args!r}")
    monkeypatch.setattr(socket, "getfqdn", lookup)
    server = PrompterServer(dict(CFG), "127.0.0.1", 0)
    server.close()
    assert server.port > 0


ORIGIN = {"host": "box", "folder": "f", "path": "/f", "repo": None, "branch": "main"}
OWN = "own-aaaaaaaa"


@pytest.fixture
def dsrv(tmp_path):
    server = PrompterServer(dict(CFG), "127.0.0.1", 0, drafts=Drafts(tmp_path, OWN, ORIGIN))
    server.start()
    yield server
    server.close()


def get_json(srv, path):
    status, body = get(srv, path)
    return status, json.loads(body)


def test_save_then_list_round_trip(dsrv, tmp_path):
    assert get_json(dsrv, "/drafts?k=tok-123") == (200, {"ok": True, "own": None, "others": [], "seq": 0})
    assert post(dsrv, "/draft", {"k": "tok-123", "text": "# Hi"}) == (200, {"ok": True, "seq": 1})
    status, body = get_json(dsrv, "/drafts?k=tok-123")
    assert status == 200 and body["own"]["text"] == "# Hi" and body["others"] == []
    peer = Drafts(tmp_path, "own-bbbbbbbb", ORIGIN)
    assert [o["title"] for o in peer.others()] == ["Hi"]
    assert post(dsrv, "/draft", {"k": "tok-123", "text": "  "}) == (200, {"ok": True, "seq": 2})
    assert get_json(dsrv, "/drafts?k=tok-123")[1]["own"] is None


def test_take_park_and_remove(dsrv, tmp_path):
    peer = Drafts(tmp_path, "row-11111111", ORIGIN)
    peer.save("row text")
    post(dsrv, "/draft", {"k": "tok-123", "text": "mine"})
    status, body = post(dsrv, "/drafts/take", {"k": "tok-123", "from": "row-11111111"})
    assert status == 200 and body["ok"] is True and body["own"]["text"] == "row text"
    assert [o["title"] for o in body["others"]] == ["mine"]
    parked_id = body["others"][0]["id"]
    status, body = post(dsrv, "/drafts/park", {"k": "tok-123"})
    assert status == 200 and body["ok"] is True and body["parked"] not in (None, OWN)
    assert sorted(o["title"] for o in body["others"]) == ["mine", "row text"]
    status, body = post(dsrv, "/drafts/remove", {"k": "tok-123", "ids": [parked_id, "nope-0000000"]})
    assert (status, body["ok"], body["removed"]) == (200, True, [parked_id])
    assert [o["title"] for o in body["others"]] == ["row text"]


def test_take_refusals_come_back_with_the_list(dsrv, tmp_path):
    peer = Drafts(tmp_path, "row-11111111", ORIGIN)
    peer.save("row text")
    peer.hold()
    try:
        status, body = post(dsrv, "/drafts/take", {"k": "tok-123", "from": "row-11111111"})
        assert (status, body["ok"], body["error"]) == (200, False, "held")
        assert [(o["id"], o["held"]) for o in body["others"]] == [("row-11111111", True)]
    finally:
        peer.release()
    status, body = post(dsrv, "/drafts/take", {"k": "tok-123", "from": "../x"})
    assert (status, body["ok"], body["error"]) == (200, False, "gone") and len(body["others"]) == 1


@pytest.mark.parametrize("method,path,body", [
    ("GET", "/drafts", None),
    ("POST", "/draft", {"text": "x"}),
    ("POST", "/drafts/take", {"from": "row-11111111"}),
    ("POST", "/drafts/park", {}),
    ("POST", "/drafts/remove", {"ids": []}),
])
def test_every_drafts_route_needs_the_token(dsrv, tmp_path, method, path, body):
    if method == "GET":
        assert get(dsrv, path)[0] == 403 and get(dsrv, path + "?k=wrong")[0] == 403
    else:
        assert post(dsrv, path, body)[0] == 403 and post(dsrv, path, dict(body, k="wrong"))[0] == 403
    assert list(tmp_path.iterdir()) == []


def test_drafts_routes_are_404_without_drafts(srv):
    assert get(srv, "/drafts?k=tok-123")[0] == 404
    for path, body in [("/draft", {"text": "x"}), ("/drafts/take", {"from": "a"}), ("/drafts/park", {}), ("/drafts/remove", {"ids": []})]:
        assert post(srv, path, dict(body, k="tok-123"))[0] == 404
    assert post(srv, "/answer", {"k": "tok-123", "text": "still works"})[0] == 200


def test_save_needs_text_to_be_a_string(dsrv):
    assert post(dsrv, "/draft", {"k": "tok-123", "text": 5})[0] == 400
    assert post(dsrv, "/draft", {"k": "tok-123"})[0] == 400


def test_an_accepted_answer_ends_saving_and_leaves_the_file_to_its_caller(dsrv, tmp_path):
    # The file goes only once the answer is delivered, and that is the caller's part.
    post(dsrv, "/draft", {"k": "tok-123", "text": "sent text"})
    Drafts(tmp_path, "row-11111111", ORIGIN).save("another")
    assert post(dsrv, "/answer", {"k": "tok-123", "text": "sent text"})[0] == 200
    both = sorted(p.name for p in tmp_path.glob("*.json"))
    assert both == sorted([f"{OWN}.json", "row-11111111.json"])
    for path, body in [("/draft", {"text": "late key"}), ("/drafts/take", {"from": "row-11111111"}),
                       ("/drafts/park", {}), ("/drafts/remove", {"ids": ["row-11111111"]})]:
        assert post(dsrv, path, dict(body, k="tok-123")) == (409, {"ok": False, "error": "already answered"})
    assert sorted(p.name for p in tmp_path.glob("*.json")) == both
    assert Drafts(tmp_path, OWN, ORIGIN).own()["text"] == "sent text"
    outcome = dsrv.wait(5)
    assert (outcome.kind, outcome.text, outcome.keep_draft) == ("answer", "sent text", False)


def test_an_answer_can_say_the_stored_copy_is_another_text(dsrv):
    assert post(dsrv, "/answer", {"k": "tok-123", "text": "typed early", "draft": False})[0] == 200
    assert dsrv.wait(5).keep_draft is True


def test_nothing_is_accepted_once_the_wait_is_over(dsrv):
    # A Send that arrives as the timeout fires must be refused, not told "sent".
    assert dsrv.wait(0.05).kind == "timeout"
    assert dsrv._server.resolve(Outcome("answer", "too late")) is False
    assert dsrv._server.outcome.kind == "timeout"


def test_closing_ends_the_run_for_requests_still_on_their_way(tmp_path):
    server = PrompterServer(dict(CFG), "127.0.0.1", 0, drafts=Drafts(tmp_path, OWN, ORIGIN))
    server.start()
    server.close()                                             # what an interrupt does
    assert server._server.resolve(Outcome("answer", "too late")) is False


def test_cancel_keeps_the_own_file_and_ends_saving(dsrv, tmp_path):
    post(dsrv, "/draft", {"k": "tok-123", "text": "kept"})
    assert post(dsrv, "/cancel", {"k": "tok-123"})[0] == 200
    assert post(dsrv, "/draft", {"k": "tok-123", "text": "late"})[0] == 409
    assert Drafts(tmp_path, "peer-0000000", ORIGIN).others()[0]["title"] == "kept"


def test_a_failed_save_is_reported_and_the_server_keeps_working(dsrv, tmp_path):
    os.chmod(tmp_path, 0o500)
    try:
        status, body = post(dsrv, "/draft", {"k": "tok-123", "text": "x"})
        assert (status, body["ok"], body["error"]) == (200, False, "io") and body["reason"]
    finally:
        os.chmod(tmp_path, 0o700)
    assert post(dsrv, "/draft", {"k": "tok-123", "text": "x"}) == (200, {"ok": True, "seq": 1})  # a failed save takes no number
    assert post(dsrv, "/answer", {"k": "tok-123", "text": "x"})[0] == 200


class Stream:
    """One raw presence connection."""

    def __init__(self, srv, tab, token="tok-123"):
        self.sock = socket.create_connection(("127.0.0.1", srv.port), timeout=5)
        self.sock.sendall(f"GET /presence?k={token}&tab={tab} HTTP/1.1\r\nHost: x\r\n\r\n".encode())
        self.buf = b""

    def read_until(self, marker, timeout=3.0):
        self.sock.settimeout(0.1)
        deadline = time.monotonic() + timeout
        while marker not in self.buf and time.monotonic() < deadline:
            try:
                chunk = self.sock.recv(4096)
            except socket.timeout:
                continue
            if not chunk:
                break
            self.buf += chunk
        return marker in self.buf

    def close(self):
        self.sock.close()


def events(stream):
    """The messages a stream has received so far."""
    chunks = stream.buf.split(b"data: ")[1:]
    return [json.loads(c.split(b"\n\n", 1)[0].decode("utf-8")) for c in chunks if b"\n\n" in c]


def until(check, timeout=3.0):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if check():
            return True
        time.sleep(0.02)
    return check()


def test_presence_is_an_event_stream(dsrv):
    s = Stream(dsrv, "a")
    try:
        assert s.read_until(b": open\n\n")
        head = s.buf.split(b"\r\n\r\n")[0].lower()
        assert b" 200 " in head and b"content-type: text/event-stream" in head
        assert b"cache-control: no-store" in head and b"content-length" not in head
    finally:
        s.close()


def test_an_open_tab_holds_the_prompt_and_a_closed_one_lets_go(dsrv, tmp_path):
    marker = tmp_path / f"{OWN}.open"
    assert not marker.exists()
    one, two = Stream(dsrv, "a"), Stream(dsrv, "b")
    assert one.read_until(b": open") and two.read_until(b": open")
    assert until(marker.exists)
    one.close()
    time.sleep(0.5)
    assert marker.exists()                       # the other tab is still open
    two.close()
    assert until(lambda: not marker.exists())    # the last one closed: free within a moment


def test_a_save_reaches_the_other_tabs_on_the_same_url(dsrv):
    one, two = Stream(dsrv, "a"), Stream(dsrv, "b")
    try:
        assert one.read_until(b": open") and two.read_until(b": open")
        post(dsrv, "/draft", {"k": "tok-123", "text": "héllo\nline", "tab": "a"})
        assert two.read_until(b'"seq": 1}\n\n')                     # the whole event has arrived
        assert events(two) == [{"own": "", "seq": 0}, {"own": "héllo\nline", "seq": 1}]
        assert not one.read_until(b'"seq": 1', timeout=0.6)         # never echoed to the sender
        post(dsrv, "/draft", {"k": "tok-123", "text": "  ", "tab": "b"})
        assert one.read_until(b'data: {"own": "", "seq": 2}')       # blank is mirrored as empty
    finally:
        one.close()
        two.close()


def test_a_take_reaches_the_other_tabs_on_the_same_url(dsrv, tmp_path):
    # Without it the other tab keeps showing the parked text, and its next key
    # would save that over the text just moved in.
    Drafts(tmp_path, "row-11111111", ORIGIN).save("row text")
    one, two = Stream(dsrv, "a"), Stream(dsrv, "b")
    try:
        assert one.read_until(b": open") and two.read_until(b": open")
        status, body = post(dsrv, "/drafts/take", {"k": "tok-123", "from": "row-11111111", "tab": "a"})
        assert (status, body["ok"], body["seq"]) == (200, True, 1)
        assert two.read_until(b'data: {"own": "row text", "seq": 1}\n\n')
        assert not one.read_until(b'"seq": 1', timeout=0.6)
    finally:
        one.close()
        two.close()


def test_every_change_of_the_own_text_gets_the_next_number(dsrv, tmp_path):
    # The page uses the numbers to drop a mirrored text that is older than its own save.
    Drafts(tmp_path, "row-11111111", ORIGIN).save("row text")
    assert post(dsrv, "/draft", {"k": "tok-123", "text": "a"})[1]["seq"] == 1
    assert post(dsrv, "/drafts/take", {"k": "tok-123", "from": "row-11111111"})[1]["seq"] == 2
    assert post(dsrv, "/draft", {"k": "tok-123", "text": "b"})[1]["seq"] == 3
    refused = post(dsrv, "/drafts/take", {"k": "tok-123", "from": "nope-0000000"})[1]
    assert refused["ok"] is False and "seq" not in refused
    assert post(dsrv, "/draft", {"k": "tok-123", "text": "c"})[1]["seq"] == 4


def test_a_new_stream_starts_with_the_text_as_it_is_now(dsrv):
    # A tab whose stream broke missed what was saved meanwhile: the new stream catches it up.
    post(dsrv, "/draft", {"k": "tok-123", "text": "version 1"})
    post(dsrv, "/draft", {"k": "tok-123", "text": "version 2"})
    s = Stream(dsrv, "b")
    try:
        assert s.read_until(b'"seq": 2}\n\n')
        assert s.buf.index(b": open") < s.buf.index(b"data: ")
        assert events(s) == [{"own": "version 2", "seq": 2}]
    finally:
        s.close()
    assert get_json(dsrv, "/drafts?k=tok-123")[1]["seq"] == 2    # the list says which change it shows


def test_a_save_built_on_older_text_keeps_the_newer_one_as_its_own_prompt(dsrv, tmp_path):
    # A tab that missed "version 2" must not wipe it with a key typed into "version 1".
    post(dsrv, "/draft", {"k": "tok-123", "text": "version 1", "base": 0})
    post(dsrv, "/draft", {"k": "tok-123", "text": "version 2", "base": 1})
    assert get_json(dsrv, "/drafts?k=tok-123")[1]["others"] == []            # in step: nothing is set aside
    status, body = post(dsrv, "/draft", {"k": "tok-123", "text": "version 1!", "base": 1})
    assert (status, body["ok"], body["seq"]) == (200, True, 3)
    assert [o["title"] for o in body["others"]] == ["version 2"]
    listed = get_json(dsrv, "/drafts?k=tok-123")[1]
    assert listed["own"]["text"] == "version 1!" and [o["title"] for o in listed["others"]] == ["version 2"]
    assert "others" not in post(dsrv, "/draft", {"k": "tok-123", "text": "version 1!!", "base": 3})[1]
    assert len(get_json(dsrv, "/drafts?k=tok-123")[1]["others"]) == 1


def test_presence_needs_the_token_and_drafts(dsrv, srv):
    assert get(dsrv, "/presence?tab=a")[0] == 403 and get(dsrv, "/presence?k=wrong&tab=a")[0] == 403
    assert get(srv, "/presence?k=tok-123&tab=a")[0] == 404


def test_closing_the_server_does_not_wait_for_open_tabs(tmp_path):
    server = PrompterServer(dict(CFG), "127.0.0.1", 0, drafts=Drafts(tmp_path, OWN, ORIGIN))
    server.start()
    s = Stream(server, "a")
    assert s.read_until(b": open") and until((tmp_path / f"{OWN}.open").exists)
    began = time.monotonic()
    server.close()
    assert time.monotonic() - began < 2
    assert not (tmp_path / f"{OWN}.open").exists()
    s.close()


def test_the_outcome_ends_the_wait_with_a_tab_still_open(dsrv, tmp_path):
    s = Stream(dsrv, "a")
    assert s.read_until(b": open")
    post(dsrv, "/draft", {"k": "tok-123", "text": "kept"})
    assert post(dsrv, "/cancel", {"k": "tok-123"})[0] == 200
    began = time.monotonic()
    assert dsrv.wait(5).kind == "cancel" and time.monotonic() - began < 2
    assert not (tmp_path / f"{OWN}.open").exists() and (tmp_path / f"{OWN}.json").exists()
    s.close()
