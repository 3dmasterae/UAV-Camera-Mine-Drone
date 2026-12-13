"""
Per-node persistent message log.

Appends every MQTT message to a per-board JSONL file under
<project>/server/logs/<board>.log, where <board> is one of
drone, cam, mine, mission, other.

Format: one JSON object per line
  {"ts": "<iso8601>", "topic": "drone/altitude", "payload": "<text or base64>"}

Binary payloads (like thermal frames) are base64-encoded and marked with
"encoding": "base64" so they can be parsed back later. Text/JSON payloads are
stored as-is so the file is grep-able.

Rotates: at 10 MB per file, the current file is renamed <board>.log.1 and
a fresh one is started. Keeps 5 generations.
"""

from __future__ import annotations

import base64
import datetime
import json
import logging
import os
import threading
from typing import TextIO

logger = logging.getLogger(__name__)

LOG_DIR = os.path.join(os.path.dirname(__file__), "logs")
os.makedirs(LOG_DIR, exist_ok=True)

MAX_BYTES  = 10 * 1024 * 1024    # 10 MB per file before rotation
MAX_BACKUP = 5

_handles: dict[str, TextIO] = {}
_lock = threading.Lock()


def _topic_to_board(topic: str) -> str:
    """drone/altitude -> 'drone', mission/event -> 'mission', etc."""
    if "/" in topic:
        head = topic.split("/", 1)[0]
        if head in ("drone", "cam", "mine", "mission"):
            return head
        if head == "lab":                      # legacy alias
            return "other"
    return "other"


def _path(board: str) -> str:
    return os.path.join(LOG_DIR, f"{board}.log")


def _open(board: str) -> TextIO:
    """Open (or re-open) the log file for a board."""
    h = _handles.get(board)
    if h is not None and not h.closed:
        return h
    h = open(_path(board), "a", encoding="utf-8", buffering=1)  # line-buffered
    _handles[board] = h
    return h


def _rotate_if_needed(board: str) -> None:
    p = _path(board)
    try:
        if os.path.exists(p) and os.path.getsize(p) >= MAX_BYTES:
            # Close current handle
            h = _handles.pop(board, None)
            if h and not h.closed:
                h.close()
            # Rotate .4 -> .5, .3 -> .4, ..., current -> .1
            for i in range(MAX_BACKUP - 1, 0, -1):
                src = f"{p}.{i}"
                dst = f"{p}.{i + 1}"
                if os.path.exists(src):
                    if os.path.exists(dst):
                        os.remove(dst)
                    os.rename(src, dst)
            dst1 = f"{p}.1"
            if os.path.exists(dst1):
                os.remove(dst1)
            os.rename(p, dst1)
    except OSError as exc:
        logger.warning("log rotate failed for %s: %s", board, exc)


def log_message(topic: str, payload: bytes) -> None:
    """Append one MQTT message to the right per-board log file."""
    board = _topic_to_board(topic)
    try:
        # Try UTF-8 text first; fall back to base64 for binary (thermal frames)
        try:
            text = payload.decode("utf-8")
            entry = {
                "ts":      datetime.datetime.now(datetime.timezone.utc).isoformat(),
                "topic":   topic,
                "payload": text,
            }
        except UnicodeDecodeError:
            entry = {
                "ts":       datetime.datetime.now(datetime.timezone.utc).isoformat(),
                "topic":    topic,
                "encoding": "base64",
                "size":     len(payload),
                "payload":  base64.b64encode(payload).decode("ascii"),
            }
        with _lock:
            _rotate_if_needed(board)
            h = _open(board)
            h.write(json.dumps(entry) + "\n")
    except Exception as exc:
        logger.debug("per-node log write failed on %s: %s", topic, exc)


def file_list() -> list[dict]:
    """Return metadata for every log file currently on disk."""
    out: list[dict] = []
    for name in sorted(os.listdir(LOG_DIR)):
        full = os.path.join(LOG_DIR, name)
        if not os.path.isfile(full):
            continue
        st = os.stat(full)
        out.append({
            "name":    name,
            "size":    st.st_size,
            "mtime":   datetime.datetime.fromtimestamp(st.st_mtime,
                                                      datetime.timezone.utc).isoformat(),
        })
    return out
