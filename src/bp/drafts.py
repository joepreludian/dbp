"""Unsent prompts on disk: one JSON file per prompt, in one folder per machine."""

from __future__ import annotations

import json
import math
import os
import re
import secrets
import stat
import threading
import time
from collections.abc import Mapping
from pathlib import Path

ID_RE = re.compile(r"[A-Za-z0-9_-]{8,64}")
TITLE_MAX = 200
BEAT_SECONDS = 2.0  # how often a held marker is refreshed
STALE_SECONDS = 10.0  # a marker older than this holds nothing

_MARKERS = re.compile(r"^(?:\s*(?:#{1,6}\s+|>\s*|[-*+]\s+|\d+[.)]\s+))+")
_LINE_END = re.compile(r"\r?\n")


class DraftError(Exception):
    """An operation on the folder that could not be done.

    ``code`` is "held", "gone" or "io"; ``reason`` is text for the user when it is "io".
    """

    def __init__(self, code: str, reason: str = "") -> None:
        super().__init__(reason or code)
        self.code = code
        self.reason = reason


def drafts_dir(env: Mapping[str, str]) -> Path:
    state = env.get("XDG_STATE_HOME")
    if state:
        base = Path(state)
    else:
        base = Path(env.get("HOME") or Path.home()) / ".local" / "state"
    return base / "beautiful-prompter" / "drafts"


def new_id() -> str:
    return secrets.token_urlsafe(9)


def title_of(text: str) -> str:
    """The first non-blank line without its leading markdown markers, cut to TITLE_MAX."""
    lines = _LINE_END.split(text)
    title = ""
    for line in lines:
        title = _MARKERS.sub("", line, count=1).strip()
        if title:
            break
    if not title:
        for line in lines:
            title = line.strip()
            if title:
                break
    return title[:TITLE_MAX]


def text_size(text: str) -> int:
    """Length in UTF-16 code units: what the page's footer counts as characters."""
    return len(text.encode("utf-16-le", "surrogatepass")) // 2


def _temp_name(draft_id: str) -> str:
    return f".{draft_id}.{os.getpid()}.{secrets.token_hex(4)}.tmp"


def _load(path: Path) -> dict | None:
    """The entry stored at ``path``, or None when it is not one bp wrote. Never raises."""
    try:
        if not stat.S_ISREG(os.lstat(path).st_mode):
            return None
        with open(path, encoding="utf-8") as fh:
            data = json.load(fh)
    except (OSError, ValueError, RecursionError):
        return None
    if not isinstance(data, dict) or type(data.get("v")) is not int or data["v"] != 1:
        return None
    text, updated, origin = data.get("text"), data.get("updated"), data.get("origin")
    if not isinstance(text, str):
        return None
    if isinstance(updated, bool) or not isinstance(updated, (int, float)) or not math.isfinite(updated):
        return None
    return {"text": text, "updated": updated, "origin": origin if isinstance(origin, dict) else {}}


def open_drafts(env: Mapping[str, str], own_id: str, origin: dict) -> "Drafts | None":
    """The drafts folder for this run, created when missing. None when it cannot be used."""
    try:
        folder = drafts_dir(env)
        folder.mkdir(mode=0o700, parents=True, exist_ok=True)
        probe = folder / _temp_name(own_id)
        os.close(os.open(probe, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600))
        os.unlink(probe)
    except (OSError, RuntimeError, ValueError):
        return None
    return Drafts(folder, own_id, origin)


class Drafts:
    """One run's view of the folder: it writes only its own file and lists the others."""

    def __init__(self, folder: Path, own_id: str, origin: dict) -> None:
        self.folder = Path(folder)
        self.own_id = own_id
        self.origin = origin
        self._beat_lock = threading.Lock()
        self._beat_stop: threading.Event | None = None
        self._beat_thread: threading.Thread | None = None

    def _path(self, draft_id: str) -> Path:
        return self.folder / f"{draft_id}.json"

    def _marker(self, draft_id: str) -> Path:
        return self.folder / f"{draft_id}.open"

    # --- the open marker ------------------------------------------------------

    def is_held(self, draft_id: object) -> bool:
        """Whether a tab has this prompt open: its marker exists and is fresh."""
        if not isinstance(draft_id, str) or not ID_RE.fullmatch(draft_id):
            return False
        try:
            modified = os.stat(self._marker(draft_id)).st_mtime
        except OSError:
            return False
        return time.time() - modified < STALE_SECONDS  # a time in the future counts as fresh

    def _touch(self) -> None:
        try:
            self.folder.mkdir(mode=0o700, parents=True, exist_ok=True)
            marker = self._marker(self.own_id)
            os.close(os.open(marker, os.O_WRONLY | os.O_CREAT, 0o600))
            os.utime(marker, None)
        except OSError:
            pass

    def _beat(self, stop: threading.Event) -> None:
        while not stop.wait(BEAT_SECONDS):
            self._touch()

    def hold(self) -> None:
        """Mark the own prompt as open in a tab and keep the marker fresh. Never raises."""
        with self._beat_lock:
            if self._beat_stop is not None:
                return
            self._touch()
            stop = threading.Event()
            thread = threading.Thread(target=self._beat, args=(stop,), daemon=True)
            self._beat_stop, self._beat_thread = stop, thread
            thread.start()

    def release(self) -> None:
        """Stop refreshing the own marker and remove it. Never raises."""
        with self._beat_lock:
            stop, thread = self._beat_stop, self._beat_thread
            self._beat_stop = self._beat_thread = None
        if stop is not None and thread is not None:
            stop.set()
            thread.join(timeout=2)
        self._drop_marker(self.own_id)

    def close(self) -> None:
        self.release()

    def _drop_marker(self, draft_id: str) -> None:
        try:
            os.unlink(self._marker(draft_id))
        except OSError:
            pass

    # --- entries ----------------------------------------------------------------

    def own(self) -> dict | None:
        entry = _load(self._path(self.own_id))
        if entry is None:
            return None
        return {"text": entry["text"], "updated": entry["updated"]}

    def others(self) -> list[dict]:
        """A summary of every other entry, newest first. Never raises."""
        try:
            names = os.listdir(self.folder)
        except OSError:
            return []
        rows = []
        for name in names:
            if not name.endswith(".json"):
                continue
            draft_id = name[: -len(".json")]
            if draft_id == self.own_id or not ID_RE.fullmatch(draft_id):
                continue
            entry = _load(self.folder / name)
            if entry is None:
                continue
            rows.append({
                "id": draft_id,
                "title": title_of(entry["text"]),
                "size": text_size(entry["text"]),
                "updated": entry["updated"],
                "origin": entry["origin"],
                "held": self.is_held(draft_id),
            })
        rows.sort(key=lambda row: (-row["updated"], row["id"]))
        return rows

    def save(self, text: str) -> None:
        """Write the own file, or remove it when the text is blank."""
        path = self._path(self.own_id)
        try:
            if not text.strip():
                try:
                    os.unlink(path)
                except FileNotFoundError:
                    pass
                return
            self.folder.mkdir(mode=0o700, parents=True, exist_ok=True)
            entry = {"v": 1, "text": text, "updated": int(time.time() * 1000), "origin": self.origin}
            tmp = self.folder / _temp_name(self.own_id)
            fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
            try:
                with os.fdopen(fd, "w", encoding="ascii") as fh:
                    json.dump(entry, fh)  # ASCII with escapes: any text a page can send is storable
                    fh.flush()
                    # On disk before it takes the name: a power cut must never leave
                    # an empty file where the previous complete one was.
                    os.fsync(fh.fileno())
                os.replace(tmp, path)
            except BaseException:
                try:
                    os.unlink(tmp)
                except OSError:
                    pass
                raise
        except OSError as exc:
            raise DraftError("io", exc.strerror or str(exc)) from exc

    def take(self, from_id: object) -> dict:
        """Move another entry into the own slot; the own text, if any, is parked first.

        Every step is one rename, so a crash or a race at any point leaves each
        text in a listed file: at worst a duplicate or an entry under a new id.
        """
        if not isinstance(from_id, str) or not ID_RE.fullmatch(from_id) or from_id == self.own_id:
            raise DraftError("gone")
        source = self._path(from_id)
        if _load(source) is None:
            raise DraftError("gone")
        if self.is_held(from_id):
            raise DraftError("held")
        own = self._path(self.own_id)
        claim = self._path(new_id())
        try:
            try:
                os.rename(source, claim)  # the claim: of two takers only one gets past here
            except FileNotFoundError:
                raise DraftError("gone") from None
            try:
                os.rename(own, self._path(new_id()))
            except FileNotFoundError:
                pass
            os.rename(claim, own)
        except OSError as exc:
            raise DraftError("io", exc.strerror or str(exc)) from exc
        self._drop_marker(from_id)  # stale, or it would have been held
        entry = self.own()
        if entry is None:
            raise DraftError("gone")
        return entry

    def park(self) -> str | None:
        """Keep the own file as a separate entry under a new id. None when there is none."""
        parked = new_id()
        try:
            os.rename(self._path(self.own_id), self._path(parked))
        except FileNotFoundError:
            return None
        except OSError as exc:
            raise DraftError("io", exc.strerror or str(exc)) from exc
        return parked

    def remove(self, ids: object) -> list[str]:
        """Delete the entries that are neither the own one nor open in a tab."""
        removed: list[str] = []
        if not isinstance(ids, list):
            return removed
        for draft_id in ids:
            if not isinstance(draft_id, str) or not ID_RE.fullmatch(draft_id):
                continue
            if draft_id == self.own_id or draft_id in removed or self.is_held(draft_id):
                continue
            path = self._path(draft_id)
            if _load(path) is None:
                continue
            try:
                os.unlink(path)
            except OSError:
                continue
            self._drop_marker(draft_id)
            removed.append(draft_id)
        return removed

    def discard(self) -> None:
        """Remove the own file: its text was sent. Never raises."""
        try:
            os.unlink(self._path(self.own_id))
        except OSError:
            pass
