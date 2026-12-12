"""Turn-local write receipts (#833). SDK tool tasks inherit the worker's context;
independent jobs and management requests do not. Never keep a key, path or payload.
"""

from __future__ import annotations

import json
import re
from collections import Counter
from collections.abc import Mapping
from contextvars import ContextVar
from ipaddress import IPv6Address
from threading import Lock
from urllib.parse import urlsplit

from .masking import MASK, mask_secrets

_KINDS = {"memory_writes", "staging", "workspace_files"}
_MAX_SENDS = 64  # leave room for the other fields of the 64 KiB completion event
_HOST = re.compile(r"[a-zA-Z0-9.-]{1,253}")
_current: ContextVar[TurnPersistence | None] = ContextVar("turn_persistence", default=None)


def _safe_host(host):
    if not isinstance(host, str) or mask_secrets(host) != host:
        return False
    if host == MASK or _HOST.fullmatch(host):
        return True
    try:
        return "%" not in host and bool(IPv6Address(host))
    except ValueError:
        return False


def valid_persistence(data):
    """Same closed shapes at the contract and the page boundary, including old rows."""
    counts = data.get("persisted", {})
    sends = data.get("external_sends", [])
    omitted = data.get("external_sends_omitted", 0)
    return (
        isinstance(counts, dict)
        and counts.keys() <= _KINDS
        and all(type(n) is int and 0 <= n < 2**63 for n in counts.values())
        and isinstance(sends, list)
        and len(sends) <= _MAX_SENDS
        and type(omitted) is int
        and 0 <= omitted < 2**63
        and (not omitted or len(sends) == _MAX_SENDS)
        and all(
            isinstance(item, dict)
            and item.keys() == {"host", "bytes"}
            and _safe_host(item["host"])
            and type(item["bytes"]) is int
            and 0 <= item["bytes"] < 2**63
            for item in sends
        )
    )


class TurnPersistence:
    def __init__(self):
        self.lock = Lock()
        self.counts = Counter()
        self.sends = []
        self.omitted = 0
        _current.set(self)

    def clear(self):
        if _current.get() is self:
            _current.set(None)

    def snapshot(self):
        with self.lock:
            data = {}
            if self.counts:
                data["persisted"] = dict(self.counts)
            if self.sends:
                data["external_sends"] = list(self.sends)
            if self.omitted:
                data["external_sends_omitted"] = self.omitted
            return data


def note_write(kind):
    turn = _current.get()
    if turn is not None and kind in _KINDS:
        with turn.lock:
            turn.counts[kind] += 1


def note_send(name, args):
    turn = _current.get()
    if turn is None or name not in ("http_request", "webhook_send", "oauth_api_call"):
        return
    try:
        from stiracore.labels import is_send

        if not isinstance(args, Mapping) or not is_send(name, args):
            return
        url = urlsplit(args.get("url"))
        host = url.hostname
        if url.scheme not in ("http", "https") or not host:
            return
        # Check the original spelling too: hostname lowercases case-sensitive secrets.
        authority = url.netloc.rsplit("@", 1)[-1]
        if mask_secrets(authority) != authority or not _safe_host(host):
            host = MASK
        body = args.get("payload" if name == "webhook_send" else "body")
        if name != "http_request" and body is not None:
            # Match integration_tools._body, not a preview or the response size.
            body = json.dumps(body, ensure_ascii=False, allow_nan=False)
        size = len(body.encode()) if body is not None else 0
        with turn.lock:
            if len(turn.sends) < _MAX_SENDS:
                turn.sends.append({"host": host, "bytes": size})
            else:
                turn.omitted += 1
    except Exception:  # noqa: BLE001 - malformed arguments must not break a tool call
        return
