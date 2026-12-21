"""Local, bounded diagnostics. Never record request payloads or raw exceptions."""
from __future__ import annotations

import asyncio
import logging
import re
import sys
import traceback
from contextlib import contextmanager
from logging.handlers import RotatingFileHandler
from pathlib import Path
from time import monotonic


debug = logging.getLogger("kick.diagnostics")
debug.propagate = False
debug.addHandler(logging.NullHandler())
debug.setLevel(logging.DEBUG)


def configure(directory):
    path = directory / "kick-debug.log"
    handler = RotatingFileHandler(path, maxBytes=2 * 1024 * 1024, backupCount=3,
                                  encoding="utf-8", errors="replace")
    handler.setFormatter(logging.Formatter(
        "%(asctime)s.%(msecs)03d  %(levelname)-7s  %(message)s", "%Y-%m-%d %H:%M:%S"))
    debug.addHandler(handler)
    debug.info("=== Kick Drops Miner 1.3.1 | Python %s | %s | packaged=%s ===",
               sys.version.split()[0], sys.platform, bool(getattr(sys, "frozen", False)))
    return path


# Match only fixed phrases. A browser exception can contain inline JavaScript,
# a full URL, a response body or profile paths. Do not copy its text to the log.
SIGNATURES = (
    "execution context was destroyed", "cannot find context with specified id",
    "cannot find default execution context", "inspected target navigated or closed",
    "target closed", "target crashed", "session closed", "session with given id not found",
    "no target with given id", "websocket is closed", "connection closed",
    "connection reset", "object reference chain is too long", "promise was collected",
    "failed to fetch", "invalid parameters", "internal error",
    "typeerror", "referenceerror", "syntaxerror", "securityerror", "aborterror",
    "networkerror", "net::err_name_not_resolved", "net::err_connection_reset",
    "net::err_connection_timed_out", "net::err_internet_disconnected",
    "net::err_connection_closed", "net::err_aborted",
)


def describe_error(exc):
    parts = []
    seen = set()
    while exc is not None and id(exc) not in seen and len(parts) < 4:
        seen.add(id(exc))
        raw = str(exc).casefold()
        details = [type(exc).__name__]
        for field in ("code", "errno", "winerror", "status"):
            number = getattr(exc, field, None)
            if isinstance(number, int):
                details.append(f"{field}={number}")
        if match := re.search(r"(?<!\d)-32[06]\d\d(?!\d)", raw):
            details.append("CDP=" + match.group())
        details.extend(phrase for phrase in SIGNATURES if phrase in raw)
        frames = traceback.extract_tb(exc.__traceback__)[-10:]
        if frames:
            details.append("trace=" + " > ".join(
                f"{Path(frame.filename).name}:{frame.lineno}/{frame.name}" for frame in frames))
        parts.append(" ".join(details))
        exc = exc.__cause__ or (None if exc.__suppress_context__ else exc.__context__)
    return " <- ".join(parts)


@contextmanager
def span(operation, timeout=None):
    started = monotonic()
    debug.debug("START %s%s", operation, f" | timeout={timeout}s" if timeout else "")
    try:
        yield
    except asyncio.CancelledError:
        debug.info("CANCELLED %s | %.2fs", operation, monotonic() - started)
        raise
    except Exception as exc:
        debug.error("ERROR %s | %.2fs | %s", operation, monotonic() - started, describe_error(exc))
        raise
    else:
        debug.debug("OK %s | %.2fs", operation, monotonic() - started)
