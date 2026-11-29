import json

from bp.page import embed_json, render_page

CONTEXT = {"folder": "src", "path": "/x/src", "repo": "joepreludian/dbp", "branch": "main"}
WRITE = {"mode": "write", "token": "T", "title": None, "version": "0", "context": CONTEXT,
         "drafts": True, "drafts_dir": "/s/drafts"}
SHOW = {
    "mode": "show", "token": "T", "title": None, "version": "0",
    "document": "# Hi </script><!-- x", "file_name": "a.md", "file_size": 12, "is_markdown": True,
    "context": CONTEXT,
}
IDS = ["editor", "preview", "answer", "send", "cancel", "theme-toggle", "count", "error", "idle", "document",
       "context", "tab-write", "tab-preview", "version", "idle-version",
       "tab-unsent", "unsent", "unsent-count", "unsent-clear", "unsent-list", "unsent-new",
       "tab-doc-preview", "tab-doc-raw", "raw", "copy-raw", "download", "doc-path"]


def test_embed_json_escapes_script_close():
    out = embed_json({"d": "</script><!-- x"})
    assert "</" not in out and "<!--" not in out
    assert json.loads(out) == {"d": "</script><!-- x"}


def test_render_write_has_config_and_assets():
    html = render_page(WRITE)
    assert 'id="bp-config"' in html
    assert json.loads(_config_block(html)) == WRITE
    assert "https://cdn.tailwindcss.com/3.4.17?plugins=typography" in html
    assert "https://cdnjs.cloudflare.com/ajax/libs/marked/15.0.7/marked.min.js" in html


def test_render_show_embeds_document_safely():
    html = render_page(SHOW)
    block = _config_block(html)
    assert "</script>" not in block and "<!--" not in block
    assert json.loads(block)["document"] == SHOW["document"]


def test_required_elements_present():
    for cfg in (WRITE, SHOW):
        html = render_page(cfg)
        for i in IDS:
            assert f'id="{i}"' in html, i


def test_copy_from_spec_present():
    html = render_page(WRITE)
    for text in [
        "Send this to Claude? You won't be able to edit it afterwards.",
        "Cancel without sending?",
        "Sent. Go back to your terminal.",
        "Claude has your message. You can close this tab.",
        "Cancelled. Go back to your terminal.",
        "Beautiful Prompter",
    ]:
        assert text in html, text


def _config_block(html: str) -> str:
    start = html.index('id="bp-config"')
    start = html.index(">", start) + 1
    end = html.index("</script>", start)
    return html[start:end]


def test_hidden_attribute_beats_tailwind_display_classes():
    # Tailwind's preflight rule for [hidden] has the same specificity as .flex/.grid
    # and is emitted earlier, so without this override hidden blocks render anyway.
    html = render_page(WRITE)
    assert "[hidden] { display: none !important; }" in html


def test_listeners_attach_before_any_markdown_render():
    html = render_page(SHOW)
    script = html[html.rindex("<script>"):]
    assert script.index('addEventListener("click", send)') < script.index('renderMarkdown($("document")')


def test_missing_marked_is_reported_not_fatal():
    html = render_page(SHOW)
    assert 'typeof marked' in html  # the guard that makes a missing renderer non-fatal
    assert "Couldn't load the markdown renderer" in html


def test_theme_is_remembered_in_a_cookie():
    html = render_page(WRITE)
    assert "bpTheme=" in html and "document.cookie" in html


def test_409_copy_has_no_retry():
    assert "Already answered from another tab." in render_page(WRITE)


def test_answer_box_is_resizable():
    assert "#answer { resize: vertical; }" in render_page(SHOW)


def test_meta_uses_file_path():
    html = render_page(SHOW)
    assert 'id="doc-path"' in _show_section(html)
    assert "cfg.file_path" in html[html.rindex("<script>"):]


def test_single_busy_flag_gates_send_and_cancel():
    html = render_page(WRITE)
    assert "var busy = false;" in html and "var sending" not in html


def test_write_section_is_single_column_with_tabs():
    html = render_page(WRITE)
    assert "md:grid-cols-2" not in html and "md:grid-rows-1" not in html
    section = html[html.index('id="write"'):html.index('id="show"')]
    assert 'id="tab-write"' in section and 'id="tab-preview"' in section
    assert 'id="preview" hidden' in section
    assert "max-w-3xl" in section


def test_context_render_guards_missing_context():
    html = render_page({"mode": "write", "token": "T", "title": None, "version": "0"})
    assert "cfg.context || {}" in html


def test_context_truncates():
    html = render_page(WRITE)
    header = html[html.index("<header"):html.index("</header>")]
    assert 'id="context"' in header and "truncate" in header


def test_preview_tab_uses_shared_renderer():
    html = render_page(WRITE)
    script = html[html.rindex("<script>"):]
    assert 'renderMarkdown($("preview"), $("editor").value)' in script
    assert "function showTab(" in script


def test_source_is_editor_in_write_mode_regardless_of_tab():
    html = render_page(WRITE)
    script = html[html.rindex("<script>"):]
    assert 'function source() { return cfg.mode === "write" ? $("editor") : $("answer"); }' in script


def _show_section(html: str) -> str:
    return html[html.index('id="show"'):html.index("</main>")]


def test_show_section_is_two_boxes():
    section = _show_section(render_page(SHOW))
    boxes = [i for i in range(len(section)) if section.startswith("max-w-3xl", i)]
    assert len(boxes) == 2
    first, second = boxes
    assert first < section.index('id="document"') < second < section.index('id="answer"')
    assert section.count("dark:bg-ink-surface") == 2
    doc_box = section[first:second]
    assert "overflow-y-auto" in doc_box and "min-h-0" in doc_box
    assert "border-t border-paper-border" not in section  # the old full-width answer bar


def test_error_strip_outside_boxes():
    html = render_page(SHOW)
    assert html.index("</main>") < html.index('id="error"') < html.index("<footer")


def test_version_shown_from_config():
    html = render_page(WRITE)
    footer = html[html.index("<footer"):html.index("</footer>")]
    assert 'id="version"' in footer
    idle = html[html.index('id="idle"'):html.rindex("<script>")]
    assert 'id="idle-version"' in idle
    script = html[html.rindex("<script>"):]
    assert '"Beautiful Prompter " + cfg.version' in script


def test_pill_truncates():
    html = render_page(SHOW)
    header = html[html.index("<header"):html.index("</header>")]
    pill = header[header.index('id="pill"'):header.index(">", header.index('id="pill"'))]
    assert "truncate" in pill and "min-w-0" in pill


def test_version_hides_on_narrow_screens():
    # The footer does not wrap; the version is the one thing that can be dropped
    # below the sm breakpoint without losing a control.
    html = render_page(WRITE)
    footer = html[html.index("<footer"):html.index("</footer>")]
    version = footer[footer.index('id="version"'):footer.index(">", footer.index('id="version"'))]
    assert "hidden sm:inline" in version


def _script(html: str) -> str:
    return html[html.rindex("<script>"):]


def _function(script: str, name: str) -> str:
    """The source of one top-level function of the main script."""
    start = script.index(f"\n  function {name}(")
    ends = [i for i in (script.find("\n  function ", start + 1), script.find("\n  (function ", start + 1)) if i != -1]
    return script[start:min(ends)] if ends else script[start:]


def test_leave_guard_is_unchanged():
    script = _script(render_page(WRITE))
    assert 'window.addEventListener("beforeunload", function (e) {' in script
    assert 'if (!done && source().value.trim()) { e.preventDefault(); e.returnValue = ""; }' in script


def test_unsent_tab_is_third_and_hidden_until_needed():
    html = render_page(WRITE)
    section = html[html.index('id="write"'):html.index('id="show"')]
    assert section.index('id="tab-write"') < section.index('id="tab-preview"') < section.index('id="tab-unsent"')
    tab = section[section.index('id="tab-unsent"'):section.index("</button>", section.index('id="tab-unsent"'))]
    assert 'role="tab"' in tab and "hidden" in tab and 'id="unsent-count"' in tab
    assert 'id="unsent" hidden' in section


def test_unsent_rows_are_built_as_text_never_as_html():
    html = render_page(WRITE)
    assert html.count("innerHTML") == 2  # the markdown renderer and the idle mark, as before
    render = _function(_script(html), "renderUnsent")
    assert "textContent" in render and "createElement" in render


def test_pure_helpers_live_in_their_own_block():
    html = render_page(WRITE)
    start = html.index('<script id="bp-lib">')
    lib = html[start:html.index("</script>", start)]
    assert start < html.rindex("<script>")
    for name in ("sizeLabel", "whenLabel", "originLabel", "originTitle", "makeSaver", "mirrorText", "firstStep"):
        assert f"function {name}(" in lib
    assert "document" not in lib and "cfg" not in lib


def test_no_store_code_is_left():
    html = render_page(WRITE)
    for gone in ["iframe", "postMessage", "BroadcastChannel", "store_key", "store_port", "storeCall", "BP_STORE_PORT"]:
        assert gone not in html, gone


def test_every_drafts_call_carries_the_token_and_stays_on_this_origin():
    script = _script(render_page(WRITE))
    call = _function(script, "api")
    assert "cfg.token" in call and "http" not in call
    assert '"/presence?k=" + encodeURIComponent(cfg.token)' in _function(script, "connectPresence")


def test_every_keystroke_saves():
    script = _script(render_page(WRITE))
    assert '$("editor").addEventListener("input", function () { refresh(); saveDraft(); });' in script
    save = _function(script, "saveDraft")
    assert 'saver.push($("editor").value)' in save and "setTimeout" not in save


def test_drafts_start_only_in_write_mode_and_only_when_saving():
    script = _script(render_page(WRITE))
    start = script.rindex('if (cfg.mode === "write") {')
    end = script.index('$("pill").textContent = cfg.file_name', start)
    branch = script[start:end]
    assert "if (!cfg.drafts) {" in branch and "connectPresence()" in branch
    assert branch.index("if (!cfg.drafts) {") < branch.index("connectPresence()")
    assert script.count("connectPresence()") <= 3      # init, pageshow, and the definition


def test_later_lists_update_rows_only():
    refresh = _function(_script(render_page(WRITE)), "refreshUnsent")
    assert "setUnsent(reply.others" in refresh and "editor" not in refresh and "applyFirst" not in refresh


def test_a_mirrored_text_older_than_this_tabs_own_save_is_dropped():
    # The save reply and the stream are two connections: their order is not kept.
    script = _script(render_page(WRITE))
    mirror = _function(script, "onMirror")
    assert "if (seq <= seen) return;" in mirror
    assert mirror.index("if (seq <= seen) return;") < mirror.index("editor.value = ")
    assert "if (reply.seq < seen) return;" in _function(script, "onSaved")
    assert "onMirror(msg.own, msg.seq)" in _function(script, "connectPresence")


def test_a_take_tells_the_process_which_tab_asked():
    assert 'api("/drafts/take", { from: id, tab: tabId })' in _function(_script(render_page(WRITE)), "takeDraft")


def test_the_first_list_goes_through_first_step():
    first = _function(_script(render_page(WRITE)), "applyFirst")
    assert "firstStep(" in first and 'showTab("unsent")' in first


def test_unsent_list_is_refreshed_when_looked_at():
    script = _script(render_page(WRITE))
    assert 'if (name === "unsent") refreshUnsent();' in _function(script, "showTab")
    assert 'window.addEventListener("focus", refreshUnsent);' in script


def test_send_and_cancel_make_no_drafts_calls():
    script = _script(render_page(WRITE))
    for name in ("send", "cancel"):
        assert "api(" not in _function(script, name), name
    assert "events.close()" in _function(script, "finish")


def test_send_cancel_and_take_wait_for_each_other():
    script = _script(render_page(WRITE))
    assert "if (done || busy || moving" in _function(script, "send")
    assert "if (done || busy || moving) return;" in _function(script, "cancel")
    assert "if (done || busy" in _function(script, "takeDraft")


def test_kept_requires_a_confirmed_save():
    kept = _function(_script(render_page(WRITE)), "kept")
    for part in ["cfg.drafts", "!refused", "!gone", "!parking", "!moving", '$("editor").value === saved']:
        assert part in kept, part


def test_not_saved_copy():
    html = render_page(WRITE)
    for text in [
        "This prompt is not being saved: bp could not write to {dir}. Copy your text before closing this tab.",
        "Couldn't save this prompt ({reason}). Copy your text before closing this tab.",
        "The Beautiful Prompter process has exited. Your text was saved up to that point: open Beautiful Prompter again and pick it under Unsent. Nothing typed from now on is saved.",
        "Couldn't reach the Beautiful Prompter process. It may have exited. Copy your text before closing this tab.",
    ]:
        assert text in html, text
    assert "reload" not in html.lower()


def test_unsent_copy():
    html = render_page(WRITE)
    for text in [
        "Prompts you wrote and never sent. Pick one to continue it, or start a new one.",
        "New prompt",
        "Delete all",
        "Open in another tab",
        "Delete this unsent prompt? It can't be recovered.",
        "Delete all {n} unsent prompts? They can't be recovered.",
        "Delete this unsent prompt",
        "Cancel without sending? Your text stays under Unsent.",
        "Nothing was sent. Your text is kept under Unsent.",
    ]:
        assert text in html, text
    assert "written on this machine" not in html


def test_new_prompt_goes_to_the_editor():
    html = render_page(WRITE)
    panel = html[html.index('id="unsent" hidden'):html.index('id="unsent-list"')]
    assert panel.index('id="unsent-new"') < panel.index('id="unsent-clear"')
    assert '$("unsent-new").addEventListener("click", function () { showTab("write"); });' in _script(html)


def test_show_box_has_strip_path_and_panels_in_order():
    section = _show_section(render_page(SHOW))
    order = ['id="tab-doc-preview"', 'id="tab-doc-raw"', 'id="copy-raw"', 'id="download"',
             'id="doc-path"', 'id="document"', 'id="raw"']
    positions = [section.index(i) for i in order]
    assert positions == sorted(positions)
    raw_tag = section[section.rindex("<textarea", 0, section.index('id="raw"')):]
    raw_tag = raw_tag[:raw_tag.index(">")]
    assert "readonly" in raw_tag and " hidden" in raw_tag
    assert "resize-none" in raw_tag  # Tailwind's base styles would give it a resize handle


def test_show_document_survives_the_embed_byte_for_byte():
    doc = "\ufeff# Title\r\n\r\n</script><!-- \u00e9 \U0001f642\r\nlast"
    html = render_page(dict(SHOW, document=doc))
    assert json.loads(_config_block(html))["document"] == doc


def test_the_path_line_wraps_instead_of_being_cut():
    section = _show_section(render_page(SHOW))
    tag = section[section.rindex("<p", 0, section.index('id="doc-path"')):]
    tag = tag[:tag.index(">")]
    assert "truncate" not in tag and "break-all" in tag
