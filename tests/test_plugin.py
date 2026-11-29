import json
from pathlib import Path

import bp

ROOT = Path(__file__).resolve().parents[1]


def test_plugin_manifest_version_matches():
    manifest = json.loads((ROOT / ".claude-plugin" / "plugin.json").read_text())
    assert manifest["name"] == "beautiful-prompter"
    assert manifest["version"] == bp.__version__


def test_skill_frontmatter_and_contract():
    text = (ROOT / "skills" / "beautiful-prompter" / "SKILL.md").read_text()
    assert text.startswith("---\nname: beautiful-prompter\ndescription: ")
    assert '${CLAUDE_PLUGIN_ROOT}/bin/bp.pyz' in text
    assert "--output" in text and "run_in_background" in text
    for code in ("124", "exit code"):
        assert code in text.lower() or code in text
    assert "--bind" in text and "--url-host" in text


def _skill():
    return (ROOT / "skills" / "beautiful-prompter" / "SKILL.md").read_text()


def test_skill_description_offers_show_after_documents():
    text = _skill()
    frontmatter = text.split("---")[1]
    assert "right after producing a document" in frontmatter


def test_skill_exit_codes_include_130():
    assert "| 130 |" in _skill()


def test_skill_mentions_auto_open():
    assert "opens a browser tab itself" in _skill()


def test_skill_show_example_is_absolute():
    text = _skill()
    show_lines = [l for l in text.splitlines() if "bp.pyz\" show " in l]
    assert show_lines and all(" show /" in l for l in show_lines), show_lines


def test_skill_describes_tabs_not_live_preview():
    text = _skill()
    assert "live preview" not in text
    assert "Preview tab" in text


def test_skill_says_unsent_text_is_kept_by_bp():
    skill = _skill()
    assert "saved by bp as they type" in skill and "saved in their browser" not in skill
    assert '"Unsent"' in skill


def test_hooks_file_runs_bp_hook_at_session_start():
    hooks = json.loads((ROOT / "hooks" / "hooks.json").read_text())
    [entry] = hooks["hooks"]["SessionStart"]
    assert "matcher" not in entry
    [hook] = entry["hooks"]
    assert hook == {"type": "command", "command": 'python3 "${CLAUDE_PLUGIN_ROOT}/bin/bp.pyz" hook', "timeout": 10}


def test_skill_describes_auto_show_and_its_commands():
    text = _skill()
    frontmatter = text.split("---")[1]
    assert "open bp" in frontmatter and "always" in frontmatter and "stop opening documents in bp" in frontmatter
    assert 'bp.pyz" auto-show on' in text and 'bp.pyz" auto-show off' in text
    assert "## Offering and auto-show" in text and "## Offering show mode" not in text
    assert "offer once" not in text


def test_skill_says_how_a_waiting_auto_page_is_replaced():
    text = _skill()
    assert "replaces" in text and "130" in text and '"not now"' in text


def test_skill_mode_table_names_the_show_tools():
    show_row = next(l for l in _skill().splitlines() if l.startswith("| show |"))
    assert "Raw" in show_row and "Copy raw" in show_row and "Download" in show_row
