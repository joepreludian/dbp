import json
import os
import re
import select
import signal
import socket
import subprocess
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

import pytest

from bp.cli import Options, should_open_browser, write_output_atomic

SRC = Path(__file__).resolve().parents[1] / "src"
URL_RE = re.compile(r"Beautiful Prompter is waiting at (http://([^:/]+):(\d+)/\?k=([A-Za-z0-9_-]+))\n")


def start(*args, env=None):
    full_env = dict(os.environ, PYTHONUNBUFFERED="1", **(env or {}))
    for key in ("BP_BIND", "BP_URL_HOST", "BP_PORT"):
        if not (env and key in env):
            full_env.pop(key, None)
    proc = subprocess.Popen(
        [sys.executable, "-m", "bp", *args, "--no-open"],
        cwd=SRC, env=full_env, stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE, stderr=subprocess.PIPE,
    )
    line = read_line(proc.stderr, timeout=15)
    m = URL_RE.fullmatch(line)
    if not m:
        proc.kill()
        _, rest = proc.communicate(timeout=10)
        pytest.fail(f"no waiting line within 15 s: {line!r}, then stderr {rest!r}")
    return proc, m.group(1), m.group(2), int(m.group(3)), m.group(4)


def read_line(stream, timeout):
    """One line from a pipe, or what arrived before `timeout` seconds ran out."""
    fd, buf = stream.fileno(), b""
    deadline = time.monotonic() + timeout
    while not buf.endswith(b"\n"):
        left = deadline - time.monotonic()
        if left <= 0 or not select.select([fd], [], [], left)[0]:
            break
        chunk = os.read(fd, 1)
        if not chunk:
            break
        buf += chunk
    return buf.decode(errors="replace")


def post(port, path, obj):
    req = urllib.request.Request(
        f"http://127.0.0.1:{port}{path}", data=json.dumps(obj).encode(),
        headers={"Content-Type": "application/json"}, method="POST",
    )
    with urllib.request.urlopen(req, timeout=5) as res:
        return res.status


def finish(proc):
    try:
        out, err = proc.communicate(timeout=10)
    except subprocess.TimeoutExpired:
        proc.kill()
        out, err = proc.communicate(timeout=10)
        pytest.fail(f"bp did not exit within 10 s; stderr {err!r}")
    return proc.returncode, out, err


def test_write_answer_to_stdout_and_file(tmp_path):
    answer_file = tmp_path / "a.md"
    proc, _, _, port, token = start("write", "--output", str(answer_file))
    assert post(port, "/answer", {"k": token, "text": "olá 🚀\n"}) == 200
    code, out, err = finish(proc)
    assert code == 0
    assert out == "olá 🚀\n".encode("utf-8")
    assert answer_file.read_bytes() == out


def test_url_line_format():
    proc, url, host, port, token = start("write")
    assert host == "localhost" and port > 0 and len(token) >= 32
    proc.send_signal(signal.SIGINT)
    finish(proc)


def test_url_host_from_env():
    proc, url, host, port, _ = start("write", env={"BP_URL_HOST": "box.local"})
    assert host == "box.local"
    proc.send_signal(signal.SIGINT)
    finish(proc)


def test_cancel_exit_1_no_output(tmp_path):
    answer_file = tmp_path / "a.md"
    proc, _, _, port, token = start("write", "--output", str(answer_file))
    assert post(port, "/cancel", {"k": token}) == 200
    code, out, _ = finish(proc)
    assert code == 1 and out == b"" and not answer_file.exists()


def test_timeout_exit_124(tmp_path):
    answer_file = tmp_path / "a.md"
    proc, *_ = start("write", "--timeout", "0.3", "--output", str(answer_file))
    code, out, _ = finish(proc)
    assert code == 124 and out == b"" and not answer_file.exists()


def test_sigint_exit_130():
    proc, *_ = start("write")
    proc.send_signal(signal.SIGINT)
    code, out, _ = finish(proc)
    assert code == 130 and out == b""


def test_port_in_use_exit_2():
    holder = socket.socket()
    holder.bind(("127.0.0.1", 0))
    holder.listen(1)
    port = holder.getsockname()[1]
    try:
        proc = subprocess.run(
            [sys.executable, "-m", "bp", "write", "--port", str(port), "--no-open"],
            cwd=SRC, capture_output=True, timeout=10,
        )
    finally:
        holder.close()
    assert proc.returncode == 2 and b"port" in proc.stderr


def test_show_mode_serves_document(tmp_path):
    doc = tmp_path / "spec.md"
    doc.write_text("# Spec\n\nHello </script>", encoding="utf-8")
    proc, url, _, port, token = start("show", str(doc))
    with urllib.request.urlopen(f"http://127.0.0.1:{port}/?k={token}", timeout=5) as res:
        html = res.read().decode()
    assert '"mode": "show"' in html and "\\u003c/script>" in html and "spec.md" in html
    from bp import __version__

    assert f'"version": "{__version__}"' in html and 'id="version"' in html
    assert post(port, "/answer", {"k": token, "text": "fine"}) == 200
    code, out, _ = finish(proc)
    assert code == 0 and out == b"fine"


def test_write_output_atomic_replaces_existing(tmp_path):
    target = tmp_path / "out.md"
    target.write_text("old")
    write_output_atomic(target, "new ✓")
    assert target.read_text(encoding="utf-8") == "new ✓"
    assert list(tmp_path.iterdir()) == [target]


@pytest.mark.parametrize(
    "url_host,open_flag,expected",
    [("localhost", True, True), ("127.0.0.1", True, True), ("box.local", True, False), ("localhost", False, False)],
)
def test_should_open_browser(url_host, open_flag, expected):
    opts = Options("write", None, "127.0.0.1", url_host, 0, None, None, open_flag, None)
    assert should_open_browser(opts) is expected


def test_output_parent_dir_is_created(tmp_path):
    answer_file = tmp_path / "missing" / "deeper" / "a.md"
    proc, _, _, port, token = start("write", "--output", str(answer_file))
    assert post(port, "/answer", {"k": token, "text": "kept"}) == 200
    code, out, _ = finish(proc)
    assert code == 0 and out == b"kept" and answer_file.read_bytes() == b"kept"


def test_unwritable_output_is_usage_error_before_serving():
    proc = subprocess.run(
        [sys.executable, "-m", "bp", "write", "--no-open", "--output", "/dev/null/sub/a.md"],
        cwd=SRC, capture_output=True, timeout=10,
    )
    assert proc.returncode == 2
    assert b"output" in proc.stderr and b"waiting at" not in proc.stderr


def test_open_browser_does_not_block(monkeypatch):
    import time
    from bp import cli

    def slow_open(url):
        time.sleep(2)
        return True

    monkeypatch.setattr(cli.webbrowser, "open", slow_open)
    started = time.monotonic()
    cli.open_browser("http://localhost:1/")
    assert time.monotonic() - started < 0.5


@pytest.mark.parametrize("info,ok", [((3, 10, 0), True), ((3, 14, 4), True), ((3, 9, 6), False), ((3, 8, 10), False)])
def test_python_version_ok(info, ok):
    from bp.cli import python_version_ok
    assert python_version_ok(info) is ok


def test_write_page_embeds_working_directory_context():
    proc, _, _, port, token = start("write")
    with urllib.request.urlopen(f"http://127.0.0.1:{port}/?k={token}", timeout=5) as res:
        html = res.read().decode()
    begin = html.index('id="bp-config">') + len('id="bp-config">')
    cfg = json.loads(html[begin:html.index("</script>", begin)])
    assert cfg["context"]["folder"] == "src" and cfg["context"]["path"].endswith("/src")
    assert set(cfg["context"]) == {"folder", "path", "repo", "branch", "host"}
    assert post(port, "/cancel", {"k": token}) == 200
    assert finish(proc)[0] == 1


def page_config(port, token):
    with urllib.request.urlopen(f"http://127.0.0.1:{port}/?k={token}", timeout=5) as res:
        html = res.read().decode()
    begin = html.index('id="bp-config">') + len('id="bp-config">')
    return json.loads(html[begin:html.index("</script>", begin)])


def call(port, path, obj=None):
    """GET when obj is None, else POST. Returns (status, parsed JSON)."""
    data = None if obj is None else json.dumps(obj).encode()
    req = urllib.request.Request(f"http://127.0.0.1:{port}{path}", data=data,
                                 headers={"Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=5) as res:
            return res.status, json.loads(res.read().decode())
    except urllib.error.HTTPError as err:
        return err.code, json.loads(err.read().decode() or "{}")


def drafts_folder():
    return Path(os.environ["XDG_STATE_HOME"]) / "beautiful-prompter" / "drafts"


def names(pattern):
    return sorted(p.name for p in drafts_folder().glob(pattern))


def test_write_config_says_it_saves():
    proc, _, _, port, token = start("write")
    cfg = page_config(port, token)
    assert cfg["drafts"] is True and cfg["drafts_dir"] == str(drafts_folder())
    assert post(port, "/cancel", {"k": token}) == 200
    finish(proc)


def test_answer_removes_the_draft_file():
    proc, _, _, port, token = start("write")
    assert call(port, "/draft", {"k": token, "text": "to send"}) == (200, {"ok": True, "seq": 1})
    assert len(names("*.json")) == 1
    assert post(port, "/answer", {"k": token, "text": "to send"}) == 200
    assert finish(proc)[0] == 0 and names("*") == []


def test_cancel_keeps_the_draft_file():
    proc, _, _, port, token = start("write")
    call(port, "/draft", {"k": token, "text": "kept on cancel"})
    assert post(port, "/cancel", {"k": token}) == 200
    assert finish(proc)[0] == 1
    assert [json.loads((drafts_folder() / n).read_text())["text"] for n in names("*.json")] == ["kept on cancel"]


def test_timeout_keeps_the_draft_file():
    proc, _, _, port, token = start("write", "--timeout", "1.5")
    call(port, "/draft", {"k": token, "text": "kept on timeout"})
    assert finish(proc)[0] == 124 and len(names("*.json")) == 1 and names("*.open") == []


def test_sigint_keeps_the_file_and_removes_the_marker():
    proc, _, _, port, token = start("write")
    call(port, "/draft", {"k": token, "text": "kept on kill"})
    tab = socket.create_connection(("127.0.0.1", port), timeout=5)
    tab.sendall(f"GET /presence?k={token}&tab=a HTTP/1.1\r\nHost: x\r\n\r\n".encode())
    deadline = time.monotonic() + 3
    while not names("*.open") and time.monotonic() < deadline:
        time.sleep(0.05)
    assert len(names("*.open")) == 1
    proc.send_signal(signal.SIGINT)
    assert finish(proc)[0] == 130
    tab.close()
    assert len(names("*.json")) == 1 and names("*.open") == []


def test_a_second_run_lists_the_first_ones_prompt():
    first, _, _, port1, token1 = start("write")
    second, _, _, port2, token2 = start("write")
    call(port1, "/draft", {"k": token1, "text": "# From the first"})
    status, body = call(port2, f"/drafts?k={token2}")
    assert status == 200 and body["own"] is None
    assert [(o["title"], o["held"]) for o in body["others"]] == [("From the first", False)]
    assert body["others"][0]["origin"]["folder"] == "src"
    for proc, port, token in ((first, port1, token1), (second, port2, token2)):
        assert post(port, "/cancel", {"k": token}) == 200
        finish(proc)


def test_show_run_has_no_drafts(tmp_path):
    doc = tmp_path / "d.md"
    doc.write_text("x", encoding="utf-8")
    proc, _, _, port, token = start("show", str(doc))
    assert not {"drafts", "drafts_dir"} & set(page_config(port, token))
    assert call(port, f"/drafts?k={token}")[0] == 404 and not drafts_folder().exists()
    proc.send_signal(signal.SIGINT)
    finish(proc)


def test_write_run_with_an_unusable_folder_still_answers(tmp_path):
    blocker = tmp_path / "file"
    blocker.write_text("x")
    proc, _, _, port, token = start("write", env={"XDG_STATE_HOME": str(blocker)})
    cfg = page_config(port, token)
    assert cfg["drafts"] is False and cfg["drafts_dir"] == str(blocker / "beautiful-prompter" / "drafts")
    assert call(port, "/draft", {"k": token, "text": "x"})[0] == 404
    assert post(port, "/answer", {"k": token, "text": "ok"}) == 200
    assert finish(proc)[0] == 0


def test_a_write_run_writes_no_key_file():
    proc, _, _, port, token = start("write")
    state = Path(os.environ["XDG_STATE_HOME"]) / "beautiful-prompter"
    assert sorted(p.name for p in state.iterdir()) == ["drafts"]
    assert post(port, "/cancel", {"k": token}) == 200
    finish(proc)


def test_an_answer_nobody_reads_keeps_the_draft_file():
    proc, _, _, port, token = start("write")
    call(port, "/draft", {"k": token, "text": "never delivered"})
    proc.stdout.close()                                    # whoever started bp is gone
    assert post(port, "/answer", {"k": token, "text": "never delivered"}) == 200
    try:
        code = proc.wait(timeout=10)
    finally:
        proc.kill()
        proc.stderr.close()
    assert code != 0
    assert [json.loads((drafts_folder() / n).read_text())["text"] for n in names("*.json")] == ["never delivered"]


def test_half_a_surrogate_pair_in_the_answer_is_delivered(tmp_path):
    answer_file = tmp_path / "a.md"
    proc, _, _, port, token = start("write", "--output", str(answer_file))
    call(port, "/draft", {"k": token, "text": "a\ud83d"})
    assert post(port, "/answer", {"k": token, "text": "a\ud83d"}) == 200
    code, out, _ = finish(proc)
    assert (code, out, answer_file.read_bytes()) == (0, b"a?", b"a?")
    assert names("*") == []


def test_an_answer_that_is_not_the_stored_text_keeps_the_stored_one():
    proc, _, _, port, token = start("write")
    call(port, "/draft", {"k": token, "text": "stored, never sent"})
    assert post(port, "/answer", {"k": token, "text": "typed early", "draft": False}) == 200
    code, out, _ = finish(proc)
    assert (code, out) == (0, b"typed early")
    assert [json.loads((drafts_folder() / n).read_text())["text"] for n in names("*.json")] == ["stored, never sent"]


def test_an_answer_that_cannot_reach_its_file_keeps_the_draft(tmp_path):
    blocker = tmp_path / "blocker"
    blocker.mkdir()
    proc, _, _, port, token = start("write", "--output", str(blocker / "a.md"))
    call(port, "/draft", {"k": token, "text": "printed only"})
    blocker.chmod(0o500)
    try:
        assert post(port, "/answer", {"k": token, "text": "printed only"}) == 200
        code, out, err = finish(proc)
    finally:
        blocker.chmod(0o700)
    assert (code, out) == (0, b"printed only") and b"could not be written" in err
    assert len(names("*.json")) == 1
