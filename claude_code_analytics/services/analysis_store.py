"""Keep analysis results instead of throwing them away.

`/api/analysis/run` generated a result, returned it to the browser and forgot
it: no table, no file, no history. Close the tab and the insight was gone, so
there was never anything for a dashboard panel to show.

This stores each result as one JSON file under ANALYSIS_OUTPUT_DIR/saved. Files,
not a database table, deliberately: no migration to run, nothing to corrupt in
the existing schema, and the results stay readable with any text editor if this
module is ever removed.

Nothing here deletes. `prune` is not implemented on purpose.
"""
from __future__ import annotations

import json
import re
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from claude_code_analytics import config

SAVED_DIR: Path = config.ANALYSIS_OUTPUT_DIR / "saved"
_SAFE_ID = re.compile(r"^[A-Za-z0-9_.-]+$")


def _dir() -> Path:
    SAVED_DIR.mkdir(parents=True, exist_ok=True)
    return SAVED_DIR


def save(result: dict[str, Any]) -> str:
    """Persist one analysis result. Returns its id. Never raises to the caller."""
    try:
        d = _dir()
        created = result.get("created_at") or datetime.now(timezone.utc).isoformat()
        # created_at arrives as either "...T19:37:48" or "... 19:37:48", so the
        # space has to go too or the id contains one and fails validation on the
        # way back out.
        stamp = str(created)[:19]
        for ch in (":", "-", "T", " "):
            stamp = stamp.replace(ch, "" if ch != "T" and ch != " " else "-")
        rid = "%s-%s" % (stamp.strip("-"), uuid.uuid4().hex[:8])
        record = dict(result)
        record["id"] = rid
        record["saved_at"] = datetime.now(timezone.utc).isoformat()
        tmp = d / (rid + ".json.tmp")
        with tmp.open("w", encoding="utf-8") as fh:
            json.dump(record, fh, ensure_ascii=False, indent=2, default=str)
        tmp.replace(d / (rid + ".json"))
        return rid
    except Exception:
        # Saving must never break the analysis the user just paid for.
        return ""


def _read(path: Path) -> dict[str, Any] | None:
    try:
        with path.open(encoding="utf-8") as fh:
            return json.load(fh)
    except Exception:
        return None


def history(limit: int = 50) -> list[dict[str, Any]]:
    """Newest first, trimmed for a list view. Full text via `get`."""
    d = _dir()
    out: list[dict[str, Any]] = []
    for p in sorted(d.glob("*.json"), key=lambda q: q.stat().st_mtime, reverse=True):
        rec = _read(p)
        if not rec:
            continue
        text = rec.get("result_text") or ""
        out.append({
            "id": rec.get("id") or p.stem,
            "session_id": rec.get("session_id"),
            "analysis_type": rec.get("analysis_type"),
            "model_name": rec.get("model_name"),
            "created_at": rec.get("created_at") or rec.get("saved_at"),
            "input_tokens": rec.get("input_tokens"),
            "output_tokens": rec.get("output_tokens"),
            "preview": " ".join(text.split())[:240],
            "chars": len(text),
        })
        if len(out) >= limit:
            break
    return out


def get(analysis_id: str) -> dict[str, Any] | None:
    """One full result. Rejects anything that is not a plain id."""
    # `.` is allowed in ids, so ".." has to be refused explicitly or a crafted id
    # could walk out of the directory.
    if not analysis_id or ".." in analysis_id or not _SAFE_ID.match(analysis_id):
        return None
    path = _dir() / (analysis_id + ".json")
    if not path.is_file():
        return None
    return _read(path)


def count() -> int:
    try:
        return len(list(_dir().glob("*.json")))
    except Exception:
        return 0
