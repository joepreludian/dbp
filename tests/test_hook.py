import ast
import io
import json
import subprocess
import sys
from pathlib import Path

import pytest

from bp.hook import RULES_OFF, RULES_ON, TIP, hook_output, run

ROOT = Path(__file__).resolve().parents[1]


def test_tip_text():
    assert TIP == 'Say "open bp" to write your prompt in Beautiful Prompter.'


def test_rule_texts_say_what_the_spec_says():
    assert RULES_OFF.startswith("Beautiful Prompter (bp) is installed in this session")
    assert 'say "always"' in RULES_OFF and "Want to read it in bp?" in RULES_OFF
    assert "auto-show is on" in RULES_ON and "turn auto-show off" in RULES_ON
    for text in (RULES_OFF, RULES_ON):
        flat = " ".join(text.split())  # the texts are wrapped as in the spec
        assert "do not repeat it" in flat and "beautiful-prompter skill" in flat
        assert not text.endswith("\n")


@pytest.mark.parametrize("source", ["startup", "clear"])
def test_tip_on_startup_and_clear(source):
    out = hook_output(json.dumps({"hook_event_name": "SessionStart", "source": source}), False)
    assert out["systemMessage"] == TIP


@pytest.mark.parametrize("event", [json.dumps({"source": "resume"}), json.dumps({"source": "compact"}),
                                   json.dumps({}), "", "not json", "[]", json.dumps({"source": 3})])
def test_no_tip_otherwise(event):
    assert "systemMessage" not in hook_output(event, False)


@pytest.mark.parametrize("auto, rules", [(False, RULES_OFF), (True, RULES_ON)])
def test_rules_always_present(auto, rules):
    out = hook_output("", auto)
    assert out["hookSpecificOutput"] == {"hookEventName": "SessionStart", "additionalContext": rules}


def test_run_reads_the_setting(tmp_path):
    (tmp_path / "beautiful-prompter").mkdir()
    (tmp_path / "beautiful-prompter" / "settings.json").write_text('{"v": 1, "auto_show": true}')
    out = io.StringIO()
    assert run(io.StringIO('{"source": "startup"}'), out, {"XDG_STATE_HOME": str(tmp_path)}) == 0
    reply = json.loads(out.getvalue())
    assert reply["systemMessage"] == TIP and reply["hookSpecificOutput"]["additionalContext"] == RULES_ON


def test_run_with_a_broken_setting_and_no_stdin(tmp_path):
    (tmp_path / "beautiful-prompter" / "settings.json").mkdir(parents=True)  # a directory in its place
    out = io.StringIO()
    assert run(None, out, {"XDG_STATE_HOME": str(tmp_path)}) == 0
    assert json.loads(out.getvalue()) == hook_output("", False)


def test_run_with_huge_garbage_stdin(tmp_path):
    out = io.StringIO()
    assert run(io.StringIO("x" * (2 * 1024 * 1024)), out, {"XDG_STATE_HOME": str(tmp_path)}) == 0
    assert json.loads(out.getvalue()) == hook_output("", False)


@pytest.mark.parametrize("feed", [{"stdin": subprocess.DEVNULL}, {"input": ""}])
def test_bp_pyz_hook_as_the_plugin_runs_it(tmp_path, feed):
    proc = subprocess.run([sys.executable, str(ROOT / "bin" / "bp.pyz"), "hook"], capture_output=True, text=True,
                          timeout=10, env={"XDG_STATE_HOME": str(tmp_path), "PATH": "/usr/bin:/bin"}, **feed)
    assert proc.returncode == 0 and proc.stderr == ""
    assert json.loads(proc.stdout)["hookSpecificOutput"]["hookEventName"] == "SessionStart"


def test_bp_pyz_hook_shows_the_tip_for_a_startup_event(tmp_path):
    proc = subprocess.run([sys.executable, str(ROOT / "bin" / "bp.pyz"), "hook"],
                          input='{"hook_event_name": "SessionStart", "source": "startup"}',
                          capture_output=True, text=True, timeout=10, env={"XDG_STATE_HOME": str(tmp_path)})
    assert proc.returncode == 0 and json.loads(proc.stdout)["systemMessage"] == TIP


def test_hook_on_an_old_python_is_silent(monkeypatch, capsys):
    import bp.cli as cli

    monkeypatch.setattr(cli, "python_version_ok", lambda info: False)
    monkeypatch.setattr(sys, "argv", ["bp", "hook"])
    with pytest.raises(SystemExit) as exc:
        cli.entry()
    assert exc.value.code == 0 and capsys.readouterr() == ("", "")
    monkeypatch.setattr(sys, "argv", ["bp", "write"])
    with pytest.raises(SystemExit) as exc:
        cli.entry()
    assert exc.value.code == 2 and "needs Python 3.10" in capsys.readouterr().err


def test_the_hook_path_parses_on_python_3_9():
    for name in ("__init__.py", "__main__.py", "cli.py"):
        ast.parse((ROOT / "src" / "bp" / name).read_text(), feature_version=(3, 9))


class _RaisingStdin:
    def isatty(self):
        return False

    def read(self, n=-1):
        raise UnicodeDecodeError("ascii", b"\xc3", 0, 1, "ordinal not in range(128)")


def _setting_on(tmp_path):
    (tmp_path / "beautiful-prompter").mkdir(exist_ok=True)
    (tmp_path / "beautiful-prompter" / "settings.json").write_text('{"v": 1, "auto_show": true}')


def test_a_stdin_that_fails_does_not_turn_auto_show_off(tmp_path):
    _setting_on(tmp_path)
    out = io.StringIO()
    assert run(_RaisingStdin(), out, {"XDG_STATE_HOME": str(tmp_path)}) == 0
    assert json.loads(out.getvalue())["hookSpecificOutput"]["additionalContext"] == RULES_ON


def test_deeply_nested_garbage_does_not_turn_auto_show_off(tmp_path):
    _setting_on(tmp_path)
    out = io.StringIO()
    assert run(io.StringIO("[" * (1024 * 1024)), out, {"XDG_STATE_HOME": str(tmp_path)}) == 0
    assert json.loads(out.getvalue())["hookSpecificOutput"]["additionalContext"] == RULES_ON


def test_bp_pyz_hook_under_an_ascii_locale_reads_a_utf8_event(tmp_path):
    _setting_on(tmp_path)
    event = json.dumps({"source": "startup", "cwd": "/Users/jön/café"}, ensure_ascii=False).encode("utf-8")
    proc = subprocess.run([sys.executable, "-X", "utf8=0", str(ROOT / "bin" / "bp.pyz"), "hook"], input=event,
                          capture_output=True, timeout=10,
                          env={"XDG_STATE_HOME": str(tmp_path), "LC_ALL": "en_US.US-ASCII", "PYTHONUTF8": "0"})
    assert proc.returncode == 0 and proc.stderr == b""
    reply = json.loads(proc.stdout)
    assert reply["systemMessage"] == TIP and reply["hookSpecificOutput"]["additionalContext"] == RULES_ON


def test_the_zipapp_entry_keeps_the_hook_silent_on_any_old_python(monkeypatch):
    import scripts.build_pyz as build

    monkeypatch.setattr(sys, "version_info", (3, 6, 15, "final", 0))
    monkeypatch.setattr(sys, "argv", ["bp", "hook"])
    # On Python 3.6 importing bp.cli is a SyntaxError: the check must come before it.
    monkeypatch.setitem(sys.modules, "bp.cli", None)
    with pytest.raises(SystemExit) as exc:
        exec(compile(build.MAIN_PY, "__main__.py", "exec"), {"__name__": "__main__"})
    assert exc.value.code == 0
    assert "from __future__" not in build.MAIN_PY
