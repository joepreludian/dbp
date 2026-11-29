"""Command-line interface: argument parsing, environment defaults, document loading."""

from __future__ import annotations

import argparse
import os
import secrets
import signal
import socket
import subprocess
import sys
import threading
import time
import webbrowser
from dataclasses import dataclass
from pathlib import Path
from typing import Mapping
from urllib.parse import urlsplit

from bp import __version__

DEFAULT_BIND = "127.0.0.1"
DEFAULT_STORE_PORT = 27182
DEFAULT_URL_HOST = "localhost"
MIN_PYTHON = (3, 10)
GIT_TIMEOUT = 2.0  # seconds; a slow or hung git must not delay the page noticeably


class UsageError(Exception):
    """A problem with how the tool was invoked. Exit code 2."""


@dataclass
class Options:
    mode: str
    file: Path | None
    bind: str
    url_host: str
    port: int
    timeout: float | None
    output: Path | None
    open_browser: bool
    title: str | None
    store_port: int = DEFAULT_STORE_PORT


def _add_common(sub: argparse.ArgumentParser) -> None:
    sub.add_argument("--bind", help="address to listen on (env BP_BIND, default 127.0.0.1)")
    sub.add_argument("--url-host", help="host to print in the URL (env BP_URL_HOST, default localhost)")
    sub.add_argument("--port", type=int, help="port to listen on (env BP_PORT, default: a free port)")
    sub.add_argument("--store-port", type=int, help="port of the shared prompt store (env BP_STORE_PORT, default 27182)")
    sub.add_argument("--timeout", type=float, help="give up after this many seconds")
    sub.add_argument("--output", type=Path, help="also write the answer to this file")
    sub.add_argument("--no-open", action="store_true", help="do not try to open a local browser")
    sub.add_argument("--title", help="heading shown in the page's top bar")


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="bp",
        description="Open a local page, wait for one answer, print it, exit.",
    )
    parser.add_argument("--version", action="version", version=f"bp {__version__}")
    subs = parser.add_subparsers(dest="mode", required=True)
    write = subs.add_parser("write", help="compose a markdown prompt in the browser")
    _add_common(write)
    show = subs.add_parser("show", help="render a file in the browser and collect an answer")
    show.add_argument("file", type=Path, help="markdown (or text) file to show")
    _add_common(show)
    return parser


def resolve_options(args: argparse.Namespace, env: Mapping[str, str]) -> Options:
    port_raw = env.get("BP_PORT", "0")
    if args.port is not None:
        port = args.port
    else:
        try:
            port = int(port_raw)
        except ValueError as exc:
            raise UsageError(f"BP_PORT must be an integer, got {port_raw!r}") from exc
    if not 0 <= port <= 65535:
        raise UsageError(f"port must be between 0 and 65535, got {port}")
    if args.store_port is not None:
        store_port = args.store_port
    else:
        store_raw = env.get("BP_STORE_PORT", str(DEFAULT_STORE_PORT))
        try:
            store_port = int(store_raw)
        except ValueError as exc:
            raise UsageError(f"BP_STORE_PORT must be an integer, got {store_raw!r}") from exc
    if not 1 <= store_port <= 65535:
        raise UsageError(f"store port must be between 1 and 65535, got {store_port}")
    if args.mode == "write" and port != 0 and port == store_port:
        raise UsageError(f"port and store port must differ, both are {port}")
    return Options(
        mode=args.mode,
        file=getattr(args, "file", None),
        bind=args.bind or env.get("BP_BIND") or DEFAULT_BIND,
        url_host=args.url_host or env.get("BP_URL_HOST") or DEFAULT_URL_HOST,
        port=port,
        timeout=args.timeout,
        output=args.output,
        open_browser=not args.no_open,
        title=args.title,
        store_port=store_port,
    )


def load_document(path: Path) -> str:
    try:
        return path.read_bytes().decode("utf-8")
    except FileNotFoundError as exc:
        raise UsageError(f"file not found: {path}") from exc
    except IsADirectoryError as exc:
        raise UsageError(f"not a file: {path}") from exc
    except PermissionError as exc:
        raise UsageError(f"cannot read: {path}") from exc
    except UnicodeDecodeError as exc:
        raise UsageError(f"not valid UTF-8: {path}") from exc


class _Interrupted(Exception):
    """Raised from the signal handler to unwind the wait."""


def should_open_browser(opts: Options) -> bool:
    return opts.open_browser and opts.url_host in ("localhost", "127.0.0.1")


def open_browser(url: str) -> None:
    """Best-effort browser launch that never blocks the caller.

    The stdlib may pick a console browser (lynx, w3m) on a headless box and
    wait for it to exit, so the call runs in a daemon thread.
    """

    def target() -> None:
        try:
            webbrowser.open(url)
        except Exception:  # noqa: BLE001 - best effort only
            pass

    threading.Thread(target=target, daemon=True).start()


def python_version_ok(info: tuple[int, ...]) -> bool:
    return tuple(info[:2]) >= MIN_PYTHON


def prepare_output(path: Path) -> None:
    """Make sure the answer file can be written before the user starts typing."""
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
    except OSError as exc:
        raise UsageError(f"cannot create output directory {path.parent}: {exc}") from exc
    if not os.access(path.parent, os.W_OK):
        raise UsageError(f"output directory not writable: {path.parent}")


def write_output_atomic(path: Path, text: str) -> None:
    """Write text to path so the file either exists complete or not at all."""
    path = Path(path)
    tmp = path.with_name(f".{path.name}.{os.getpid()}.tmp")
    data = text.encode("utf-8")
    with open(tmp, "wb") as fh:
        fh.write(data)
        fh.flush()
        os.fsync(fh.fileno())
    os.replace(tmp, path)


def repo_slug(url: str) -> str | None:
    """Reduce a git remote URL to ``owner/name``; None when it has no such shape.

    Only the path part is used, so user names, tokens and ports in the URL can
    never reach the page.
    """
    url = url.strip()
    if "://" in url:
        path = urlsplit(url).path
    elif ":" in url and "/" not in url.split(":", 1)[0]:
        path = url.split(":", 1)[1]  # scp-like host:path
    else:
        path = url
    path = path.rstrip("/")
    if path.endswith(".git"):
        path = path[: -len(".git")]
    parts = [p for p in path.split("/") if p]
    if len(parts) < 2:
        return None
    return f"{parts[-2]}/{parts[-1]}"


class _GitTimeout(Exception):
    """The git budget for one run is spent; stop asking."""


def _git_output(cwd: Path, deadline: float, *args: str) -> str | None:
    remaining = deadline - time.monotonic()
    if remaining <= 0:
        raise _GitTimeout()
    try:
        proc = subprocess.run(["git", *args], cwd=cwd, capture_output=True, text=True, timeout=remaining)
    except subprocess.TimeoutExpired as exc:
        raise _GitTimeout() from exc
    except (OSError, subprocess.SubprocessError):
        return None
    return proc.stdout.strip() if proc.returncode == 0 else None


def short_hostname() -> str | None:
    """This machine's host name up to the first dot, or None. Never raises."""
    try:
        return socket.gethostname().split(".", 1)[0] or None
    except Exception:
        return None


def detect_context(cwd: Path) -> dict:
    """Folder, repository and branch for the page header. Never raises.

    All git calls share one GIT_TIMEOUT budget; the first that runs out ends
    detection with whatever was found so far.
    """
    context: dict = {"folder": cwd.name, "path": str(cwd), "repo": None, "branch": None, "host": short_hostname()}
    deadline = time.monotonic() + GIT_TIMEOUT
    try:
        if _git_output(cwd, deadline, "rev-parse", "--is-inside-work-tree") != "true":
            return context
        context["branch"] = (
            _git_output(cwd, deadline, "branch", "--show-current")
            or _git_output(cwd, deadline, "rev-parse", "--short", "HEAD")
        )
        context["repo"] = repo_slug(_git_output(cwd, deadline, "remote", "get-url", "origin") or "")
    except _GitTimeout:
        pass
    return context


def build_config(
    opts: Options,
    document: str | None,
    token: str,
    context: dict | None = None,
    store_key: str | None = None,
    store_key_path: str | None = None,
    saving: bool = False,
    drafts_dir: str | None = None,
) -> dict:
    config: dict = {"mode": opts.mode, "token": token, "title": opts.title, "version": __version__}
    config["context"] = context if context is not None else detect_context(Path.cwd())
    if opts.mode == "show":
        assert opts.file is not None and document is not None
        config.update(
            document=document,
            file_name=opts.file.name,
            file_path=str(opts.file),
            file_size=len(document.encode("utf-8")),
            is_markdown=opts.file.suffix.lower() in (".md", ".markdown"),
        )
    else:
        config.update(
            draft_id=secrets.token_urlsafe(9),
            store_key=store_key,
            store_port=opts.store_port if store_key else None,
            store_key_path=store_key_path,
            drafts=saving,  # whether this run saves the prompt to a file
            drafts_dir=drafts_dir,
        )
    return config


def run(opts: Options) -> int:
    from bp.server import PrompterServer

    document = load_document(opts.file) if opts.mode == "show" else None
    if opts.output is not None:
        prepare_output(opts.output)
    token = secrets.token_urlsafe(32)
    store_key: str | None = None
    store_path: str | None = None
    store = None
    context: dict | None = None
    drafts = None
    drafts_path: str | None = None
    if opts.mode == "write":
        from bp.drafts import drafts_dir, new_id, open_drafts
        from bp.store import StoreListener, key_path, load_or_create_key

        # The header context is also where each unsent prompt says it was written.
        context = detect_context(Path.cwd())
        try:
            drafts_path = str(drafts_dir(os.environ))
        except (OSError, RuntimeError, ValueError):
            drafts_path = "~/.local/state/beautiful-prompter/drafts"
        # None when the folder cannot be used: the page says so and bp still works.
        drafts = open_drafts(os.environ, new_id(), context)

        try:
            store_path = str(key_path(os.environ))
        except (OSError, RuntimeError, ValueError):
            # No home directory: no key and no store, but bp still works.
            store_path = "~/.local/state/beautiful-prompter/store.key"
        store_key = load_or_create_key(os.environ)
        if store_key:
            store = StoreListener(opts.bind, opts.store_port, store_key)
    try:
        config = build_config(
            opts,
            document,
            token,
            context=context,
            store_key=store_key,
            store_key_path=store_path,
            saving=drafts is not None,
            drafts_dir=drafts_path,
        )
        server = PrompterServer(config, opts.bind, opts.port, store=store, drafts=drafts)
    except OSError as exc:
        if store is not None:
            store.close()
        if drafts is not None:
            drafts.close()
        if opts.port:
            raise UsageError(f"port {opts.port} in use or unavailable on {opts.bind}") from exc
        raise UsageError(f"cannot listen on {opts.bind}: {exc}") from exc

    def on_signal(signum: int, frame: object) -> None:
        raise _Interrupted()

    previous = {sig: signal.signal(sig, on_signal) for sig in (signal.SIGINT, signal.SIGTERM)}
    try:
        server.start()
        url = f"http://{opts.url_host}:{server.port}/?k={token}"
        print(f"Beautiful Prompter is waiting at {url}", file=sys.stderr, flush=True)
        if should_open_browser(opts):
            open_browser(url)
        outcome = server.wait(opts.timeout)
    except _Interrupted:
        return 130
    finally:
        server.close()
        for sig, handler in previous.items():
            signal.signal(sig, handler)

    if outcome.kind == "answer":
        assert outcome.text is not None
        sys.stdout.buffer.write(outcome.text.encode("utf-8"))
        sys.stdout.buffer.flush()
        if opts.output is not None:
            try:
                write_output_atomic(opts.output, outcome.text)
            except OSError as exc:
                print(f"bp: answer printed to stdout but could not be written to {opts.output}: {exc}", file=sys.stderr)
        return 0
    if outcome.kind == "cancel":
        return 1
    return 124


def main(argv: list[str] | None = None) -> int:
    try:
        args = build_parser().parse_args(argv)
    except SystemExit as exc:
        return int(exc.code or 0)
    try:
        return run(resolve_options(args, os.environ))
    except UsageError as exc:
        print(f"bp: {exc}", file=sys.stderr)
        return 2


def entry() -> None:
    """Console entry point: exit with main()'s return code (zipapp discards it otherwise)."""
    if not python_version_ok(sys.version_info):
        found = ".".join(str(n) for n in sys.version_info[:3])
        need = ".".join(str(n) for n in MIN_PYTHON)
        print(f"bp: needs Python {need} or newer, found {found}", file=sys.stderr)
        sys.exit(2)
    sys.exit(main())
