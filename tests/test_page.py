import json

from bp.page import embed_json, render_page

CONTEXT = {"folder": "src", "path": "/x/src", "repo": "joepreludian/dbp", "branch": "main"}
WRITE = {"mode": "write", "token": "T", "title": None, "version": "0", "context": CONTEXT}
SHOW = {
    "mode": "show", "token": "T", "title": None, "version": "0",
    "document": "# Hi </script><!-- x", "file_name": "a.md", "file_size": 12, "is_markdown": True,
    "context": CONTEXT,
}
IDS = ["editor", "preview", "answer", "send", "cancel", "theme-toggle", "count", "error", "idle", "document",
       "context", "tab-write", "tab-preview", "version", "idle-version",
       "tab-unsent", "unsent", "unsent-count", "unsent-clear", "unsent-list"]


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
    assert script.index('addEventListener("click", send)') < script.index("renderMarkdown(doc")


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
    assert "cfg.file_path" in render_page(SHOW)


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


def test_store_frame_is_hidden_and_sends_no_referrer():
    script = _script(render_page(WRITE))
    connect = _function(script, "connectStore")
    assert 'frame.setAttribute("referrerpolicy", "no-referrer")' in connect
    assert connect.index("referrerpolicy") < connect.index("frame.src = storeOrigin()")
    assert "frame.hidden = true" in connect


def test_page_never_posts_to_any_origin():
    script = _script(render_page(WRITE))
    assert '"*"' not in script and "'*'" not in script
    assert "postMessage(message, storeOrigin())" in _function(script, "storeCall")


def test_store_messages_are_checked_for_source_and_origin():
    script = _script(render_page(WRITE))
    assert "e.source !== frame.contentWindow || e.origin !== storeOrigin()" in script


def test_the_token_never_goes_to_the_store():
    script = _script(render_page(WRITE))
    for name in ("storeCall", "connectStore", "saveDraft", "applyOpen", "applyChanged"):
        assert "cfg.token" not in _function(script, name), name
    assert "key: cfg.store_key" in _function(script, "storeCall")


def test_every_keystroke_saves():
    script = _script(render_page(WRITE))
    assert '$("editor").addEventListener("input", function () { refresh(); saveDraft(); });' in script
    save = _function(script, "saveDraft")
    assert 'storeCall("save", { text: $("editor").value, origin: cfg.context || {} })' in save
    assert "setTimeout" not in save


def test_store_starts_only_in_write_mode():
    script = _script(render_page(WRITE))
    assert script.count("connectStore(0)") == 2  # the write branch of init, and Try again
    start = script.rindex('if (cfg.mode === "write") {')  # init is the last block of the script
    end = script.index('$("pill").textContent = cfg.file_name', start)  # the show branch
    assert "connectStore(0)" in script[start:end]


def test_text_from_the_store_never_replaces_unconfirmed_typing():
    changed = _function(_script(render_page(WRITE)), "applyChanged")
    # blank text is stored as "": a whitespace-only editor counts as confirmed blank
    assert 'var current = editor.value.trim() ? editor.value : "";' in changed
    assert "if (current === saved) {" in changed
    assert changed.index("if (current === saved) {") < changed.index("editor.value = text")


def test_text_from_the_store_leaves_the_caret_alone_when_it_is_the_same():
    changed = _function(_script(render_page(WRITE)), "applyChanged")
    guard = changed.index("if (text !== current) {")
    for part in ["editor.value = text", "editor.selectionStart = editor.selectionEnd = text.length"]:
        assert changed.index(part) > guard, part


def test_no_take_while_sending_or_after_finishing():
    take = _function(_script(render_page(WRITE)), "takeDraft")
    assert take.count('if (done || busy || store.state !== "ready" || parking || moving) return;') == 2


def test_a_failed_resync_unlocks_the_editor():
    take = _function(_script(render_page(WRITE)), "takeDraft")
    resync = take[take.index("function resync()"):]
    catch = resync[resync.index(".catch("):]
    assert catch.index("moving = false") < catch.index("showStoreDown()")
    assert catch.index("editor.readOnly = false") < catch.index("showStoreDown()")


def test_a_finished_page_does_not_hold_its_prompt_again():
    script = _script(render_page(WRITE))
    assert "if (!e.persisted || done || store.state !== \"ready\") return;" in script
    opened = _function(script, "applyOpen")
    branch = opened[opened.index("if (done) {"):opened.index("parking = false")]
    assert 'storeCall("release")' in branch
    assert "reply.own.text === sentText" in branch
    assert "sentText = text" in _function(script, "send")


def test_retry_asks_the_own_process_without_touching_the_editor():
    connect = _function(_script(render_page(WRITE)), "connectStore")
    assert 'fetch(location.href, { cache: "no-store" })' in connect
    assert "location.reload" not in render_page(WRITE)


def test_not_saved_copy():
    html = render_page(WRITE)
    for text in [
        "This prompt is not being saved: the prompt store on port {port} did not answer. Copy your text before closing this tab. Setting BP_STORE_PORT to a free port fixes it for the next run.",
        "This prompt is not being saved: bp could not create {path}. Copy your text before closing this tab.",
        "Couldn't save this prompt in the browser. Delete some unsent prompts, or copy your text before closing this tab.",
        "Try again",
    ]:
        assert text in html, text
    assert "reload" not in html.lower()


def test_leave_guard_is_unchanged():
    script = _script(render_page(WRITE))
    assert 'window.addEventListener("beforeunload", function (e) {' in script
    assert 'if (!done && source().value.trim()) { e.preventDefault(); e.returnValue = ""; }' in script


def test_nothing_is_saved_over_the_stored_copy_until_it_is_parked():
    script = _script(render_page(WRITE))
    assert 'if (store.state !== "ready" || parking || moving) return Promise.resolve();' in _function(script, "saveDraft")
    park = _function(script, "parkThenSave")
    # the guard goes up before park is sent and comes down only in its success callback, before the save
    assert park.index("parking = true;") < park.index('storeCall("park")') < park.index("parking = false;") < park.index("saveDraft();")
    assert "if (!reply.ok) { parkFailed(); return; }" in park
    assert park.index("parkFailed(); return;") < park.index("parking = false;")
    assert "}, parkFailed);" in park
    assert "parkThenSave();" in _function(script, "applyOpen")


def test_a_failed_park_keeps_saving_blocked_and_offers_try_again():
    failed = _function(_script(render_page(WRITE)), "parkFailed")
    assert "showError(COPY.saveRefused, {" in failed
    assert "label: COPY.tryAgain" in failed
    assert "parkThenSave();" in failed
    assert "parking" not in failed  # the guard stays up


def test_reopening_from_the_back_forward_cache_holds_nothing_until_open_answers():
    script = _script(render_page(WRITE))
    start = script.index('window.addEventListener("pageshow"')
    block = script[start:script.index("connectStore(0)", start)]
    assert block.index('store.state = "loading";') < block.index('storeCall("open", { id: cfg.draft_id })')
    assert ".then(applyOpen, showStoreDown)" in block


def test_unsent_tab_is_third_and_hidden_until_needed():
    html = render_page(WRITE)
    section = html[html.index('id="write"'):html.index('id="show"')]
    assert section.index('id="tab-write"') < section.index('id="tab-preview"') < section.index('id="tab-unsent"')
    tab = section[section.index('id="tab-unsent"'):section.index("</button>", section.index('id="tab-unsent"'))]
    assert 'role="tab"' in tab and "hidden" in tab and 'id="unsent-count"' in tab
    assert 'id="unsent" hidden' in section


def test_unsent_copy():
    html = render_page(WRITE)
    for text in [
        "Prompts written on this machine and never sent.",
        "Delete all",
        "Open in another tab",
        "Delete this unsent prompt? It can't be recovered.",
        "Delete all {n} unsent prompts? They can't be recovered.",
        "Delete this unsent prompt",
    ]:
        assert text in html, text


def test_unsent_rows_are_built_as_text_never_as_html():
    html = render_page(WRITE)
    assert html.count("innerHTML") == 2  # the markdown renderer and the idle mark, as before
    render = _function(_script(html), "renderUnsent")
    assert "textContent" in render and "createElement" in render


def test_unsent_list_is_refreshed_when_looked_at():
    script = _script(render_page(WRITE))
    assert 'if (name === "unsent") refreshUnsent();' in _function(script, "showTab")
    assert 'window.addEventListener("focus", refreshUnsent);' in script
    assert 'storeCall("list")' in _function(script, "refreshUnsent")


def test_opening_on_unsent_needs_something_loadable():
    opened = _function(_script(render_page(WRITE)), "applyOpen")
    assert "!o.held" in opened and 'showTab("unsent")' in opened


def test_pure_helpers_live_in_their_own_block():
    html = render_page(WRITE)
    start = html.index('<script id="bp-lib">')
    lib = html[start:html.index("</script>", start)]
    assert start < html.rindex("<script>")
    for name in ("sizeLabel", "whenLabel", "originLabel", "originTitle", "makeSaver", "mirrorText", "firstStep"):
        assert f"function {name}(" in lib
    assert "document" not in lib and "cfg" not in lib


def test_no_save_lands_while_a_take_is_in_flight():
    script = _script(render_page(WRITE))
    take = _function(script, "takeDraft")
    # unconfirmed text is saved first, then saves and typing stop until take answers
    assert take.index("saveDraft()") < take.index("moving = true;") < take.index('storeCall("take"')
    assert take.index("editor.readOnly = true;") < take.index('storeCall("take"')
    # reply, resync, failed resync
    assert take.count("moving = false;") == 3 and take.count("editor.readOnly = false;") == 3
    assert "Array.isArray(reply.others)" in take
    assert "Array.isArray(reply.others)" in _function(script, "removeDrafts")


def test_a_timed_out_take_resyncs_before_saving_again():
    take = _function(_script(render_page(WRITE)), "takeDraft")
    assert "}, resync);" in take
    resync = take[take.index("function resync()"):]
    # the editor gets what the store holds before saves and typing come back
    assert resync.index('storeCall("list")') < resync.index("applyChanged({ own: reply.own, others: reply.others });")
    assert resync.index("applyChanged(") < resync.index("moving = false;") < resync.index("editor.readOnly = false;")
    assert ".catch(function () {" in resync and "showStoreDown();" in resync
    assert "moving = false;" in _function(_script(render_page(WRITE)), "applyOpen")


def test_take_saves_first_whenever_the_store_lacks_the_editor_text():
    take = _function(_script(render_page(WRITE)), "takeDraft")
    assert "if (editor.value !== saved) {" in take


def test_send_and_cancel_wait_for_a_take():
    script = _script(render_page(WRITE))
    assert "if (done || busy || moving" in _function(script, "send")
    assert "if (done || busy || moving) return;" in _function(script, "cancel")


def test_sending_removes_the_stored_prompt_then_releases():
    send = _function(_script(render_page(WRITE)), "send")
    removed = send.index('storeCall("save", { text: "", origin: cfg.context || {} })')
    released = send.index('storeCall("release")')
    assert removed < released < send.index('finish("sent")')


def test_cancel_keeps_the_text_and_releases_it():
    script = _script(render_page(WRITE))
    cancel = _function(script, "cancel")
    assert 'storeCall("release")' in cancel and 'storeCall("save"' not in cancel
    html = render_page(WRITE)
    for text in [
        "Cancel without sending? Your text stays under Unsent.",
        "Nothing was sent. Your text is kept under Unsent.",
        "Cancel without sending?",
        "Nothing was sent. You can close this tab.",
    ]:
        assert text in html, text


def test_dead_process_message_points_at_unsent_when_saved():
    html = render_page(WRITE)
    assert ("Couldn't reach the Beautiful Prompter process. It may have exited. Your text is saved under Unsent: "
            "close this tab and open Beautiful Prompter again to pick it up.") in html
    assert "Copy your text before closing this tab." in html


def test_store_calls_never_block_the_sent_screen():
    send = _function(_script(render_page(WRITE)), "send")
    assert "await" not in send


def test_kept_requires_a_confirmed_save():
    kept = _function(_script(render_page(WRITE)), "kept")
    for part in ['cfg.mode === "write"', 'store.state === "ready"', "!refused", "!parking", "!moving",
                 '$("editor").value === saved']:
        assert part in kept, part


def test_send_does_not_remove_an_unparked_prompt():
    send = _function(_script(render_page(WRITE)), "send")
    assert 'if (!parking) storeCall("save"' in send
    assert 'storeCall("release")' in send


def test_a_sent_prompt_is_never_saved_late():
    script = _script(render_page(WRITE))
    assert "if (done) return" in _function(script, "saveDraft")
    assert "if (done) {" in _function(script, "applyOpen")
