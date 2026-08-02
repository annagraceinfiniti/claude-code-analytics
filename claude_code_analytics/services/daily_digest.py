"""A daily digest that is simply there, with no session to choose.

Picking a session every time is friction, and it means the insight only ever
covers one slice. This builds one view of a whole day: the numbers, a chart, and
a short written read on what actually happened, including the funny bit, one
thing learned, and suggestions.

Generated once per day and cached to disk, so opening the page is instant and
costs nothing. Regeneration is explicit.

Read-only against the transcripts. Deletes nothing.
"""
from __future__ import annotations

import collections
import datetime
import glob
import json
import os
from pathlib import Path
from typing import Any

from claude_code_analytics import config

TRANSCRIPTS = Path.home() / ".claude" / "projects"
CACHE_DIR: Path = config.ANALYSIS_OUTPUT_DIR / "daily"

PROMPT = """You are writing a short daily read for one person, about their own
day of work with AI agents. They lived it. Do not tell them what happened.

Below are the day's numbers and a sample of what was actually said and done.

Write exactly these five sections, in this order, using markdown headings:

## The day in three lines
Three lines. What the day was actually about, judged from the work rather than
the stated intentions. Blunt is fine.

## What stood out
Two or three things worth noticing that they would not have said themselves.
Patterns, repeated friction, something that took far longer than it should have,
a decision made without being noticed. Quote where you can.

## The funny bit
One genuinely amusing thing. Confidence that aged badly, an elaborate solution to
a problem that did not exist, a fix that broke the thing it was fixing. Dry, not
forced. Aim at the assistant, never at the person. NEVER comment on spelling,
typing or phrasing. If nothing was funny, say "nothing much today" and move on.

## One thing worth keeping
A single thing learned today that should not be rediscovered next week. Specific.
If a belief turned out to be wrong, that is the best possible answer here.

## Three suggestions
Three concrete changes for tomorrow, ordered by how much they would help. Each
one sentence, each actionable. No generic advice, nothing about taking breaks or
staying organised.

Rules: no praise, no encouragement, no filler, no closing summary. If the day was
thin, a short honest digest is correct.

---

THE DAY'S DATA:

{data}
"""


def _dir() -> Path:
    CACHE_DIR.mkdir(parents=True, exist_ok=True)
    return CACHE_DIR


def gather(day: str, sample_chars: int = 90000) -> dict[str, Any]:
    """Collect one day's activity straight from the transcripts on disk."""
    agents = collections.Counter()
    tasks = collections.defaultdict(collections.Counter)
    user_says: list[str] = []
    sessions = set()
    projects = collections.Counter()
    msg_count = 0

    for path in glob.glob(str(TRANSCRIPTS / "*" / "*.jsonl")):
        try:
            mtime = datetime.datetime.fromtimestamp(os.path.getmtime(path))
        except OSError:
            continue
        if mtime.date().isoformat() != day:
            continue
        project = Path(path).parent.name
        try:
            with open(path, encoding="utf-8", errors="ignore") as fh:
                for line in fh:
                    if '"timestamp"' not in line:
                        continue
                    try:
                        rec = json.loads(line)
                    except Exception:
                        continue
                    if (rec.get("timestamp") or "")[:10] != day:
                        continue
                    sessions.add(Path(path).stem)
                    projects[project] += 1
                    msg_count += 1
                    msg = rec.get("message") or {}
                    content = msg.get("content")
                    if msg.get("role") == "user" and isinstance(content, str):
                        t = " ".join(content.split())
                        if 12 < len(t) < 600 and not t.startswith("<"):
                            user_says.append(t)
                    if isinstance(content, list):
                        for b in content:
                            if isinstance(b, dict) and b.get("type") == "tool_use":
                                i = b.get("input") or {}
                                a = i.get("subagent_type")
                                if a:
                                    agents[a] += 1
                                    d = (i.get("description") or "").strip()
                                    if d:
                                        tasks[a][d] += 1
        except Exception:
            continue

    lines = [f"Date: {day}",
             f"Sessions touched: {len(sessions)}",
             f"Messages: {msg_count}",
             f"Agent dispatches: {sum(agents.values())} across {len(agents)} agents",
             "",
             "Agents used:"]
    for a, n in agents.most_common(12):
        top = "; ".join(t for t, _ in tasks[a].most_common(2))[:120]
        lines.append(f"  {a}: {n} runs. {top}")
    lines.append("")
    lines.append("Projects worked in:")
    for p, n in projects.most_common(6):
        lines.append(f"  {p}: {n} messages")
    lines.append("")
    lines.append("What the person actually said, in order:")
    body = "\n".join(f"  - {t}" for t in user_says)
    lines.append(body[:sample_chars])

    return {
        "day": day,
        "sessions": len(sessions),
        "messages": msg_count,
        "dispatches": sum(agents.values()),
        "agents": dict(agents.most_common(12)),
        "projects": dict(projects.most_common(8)),
        "prompt_data": "\n".join(lines),
    }


def history(days: int = 14) -> list[dict[str, Any]]:
    """Message counts per day, for the chart. Cheap: file mtimes only."""
    today = datetime.date.today()
    out = []
    counts = collections.Counter()
    for path in glob.glob(str(TRANSCRIPTS / "*" / "*.jsonl")):
        try:
            d = datetime.datetime.fromtimestamp(os.path.getmtime(path)).date()
        except OSError:
            continue
        if (today - d).days < days:
            counts[d.isoformat()] += 1
    for i in range(days - 1, -1, -1):
        d = (today - datetime.timedelta(days=i)).isoformat()
        out.append({"day": d, "files": counts.get(d, 0)})
    return out


def cached(day: str) -> dict[str, Any] | None:
    p = _dir() / f"{day}.json"
    if not p.is_file():
        return None
    try:
        with p.open(encoding="utf-8") as fh:
            return json.load(fh)
    except Exception:
        return None


def generate(day: str, provider, model: str | None = None) -> dict[str, Any]:
    """Build the digest for one day and cache it."""
    data = gather(day)
    if data["messages"] == 0:
        record = dict(data, text="Nothing recorded for this day.", model=None)
    else:
        prompt = PROMPT.format(data=data["prompt_data"])
        max_chars = int(os.getenv("ANALYSIS_MAX_PROMPT_CHARS", "260000"))
        if len(prompt) > max_chars:
            keep = max_chars // 2
            prompt = (prompt[:keep]
                      + "\n\n[... middle omitted to fit the model's context ...]\n\n"
                      + prompt[-keep:])
        resp = provider.generate(prompt, model=model)
        text = getattr(resp, "content", None) or getattr(resp, "text", None) or str(resp)
        record = dict(data, text=text, model=getattr(resp, "model", model))
    record.pop("prompt_data", None)
    record["generated_at"] = datetime.datetime.now().isoformat(timespec="seconds")
    try:
        with (_dir() / f"{day}.json").open("w", encoding="utf-8") as fh:
            json.dump(record, fh, ensure_ascii=False, indent=2, default=str)
    except Exception:
        pass
    return record
