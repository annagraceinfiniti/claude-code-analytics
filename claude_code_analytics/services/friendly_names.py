"""Turn encoded folder paths into names a person recognises.

Project ids are the working directory with separators replaced by dashes, so
every screen showed rows like:

    C--Users-annag-Desktop-Electus-Sandbox-SANDBOX-LHI-UI

which is a file path wearing a hat. The id is still what filtering uses; this is
only what gets shown.
"""
from __future__ import annotations

import re

# Path noise that carries no meaning once it is on screen.
_DROP = {"c", "d", "e", "users", "desktop", "documents", "repos", "projects",
         "source", "code", "dev", "home", "onedrive"}

# Names worth spelling properly rather than title-casing.
_KNOWN = {
    "lhi": "LHI",
    "ui": "UI",
    "api": "API",
    "hqa": "HQA",
    "qa": "QA",
    "ai": "AI",
    "gcp": "GCP",
    "acwf": "ACWF",
    "sandbox": "Sandbox",
    "infiniti": "Infiniti",
    "electus": "Electus",
    "hyperframes": "HyperFrames",
    "edujob": "EduJob",
    "prod": "Prod",
    "wt": "worktree",
}


def pretty_project(raw: str | None, username: str | None = None) -> str:
    """A readable label for a project id. Never raises; falls back to the input."""
    if not raw:
        return "Unknown"
    try:
        parts = [p for p in re.split(r"-{1,2}", str(raw)) if p]
        # Drop the drive/user/desktop prefix, but only from the front, so a real
        # folder called "code" further along survives.
        while parts and (parts[0].lower() in _DROP
                         or (username and parts[0].lower() == username.lower())):
            parts.pop(0)
        if not parts:
            parts = [str(raw)]

        # The last two segments carry the meaning: the repo and its parent.
        tail = parts[-2:] if len(parts) > 2 else parts
        words: list[str] = []
        for seg in tail:
            for w in re.split(r"[_\s]+", seg):
                if not w:
                    continue
                low = w.lower()
                words.append(_KNOWN.get(low, w if w.isupper() else w.capitalize()))

        # Collapse the repetition that path encoding produces, e.g.
        # "Electus Sandbox SANDBOX LHI UI" -> "Electus Sandbox LHI UI".
        out: list[str] = []
        for w in words:
            if not out or out[-1].lower() != w.lower():
                out.append(w)
        label = " ".join(out).strip()
        return label or str(raw)
    except Exception:
        return str(raw)


def pretty_title(first_message: str | None, fallback: str = "Untitled session") -> str:
    """A session title taken from the first thing the person said."""
    if not first_message:
        return fallback
    text = " ".join(str(first_message).split())
    text = re.sub(r"^<[^>]+>\s*", "", text)          # strip command wrappers
    text = re.sub(r"\s*<[^>]+>\s*", " ", text)
    if not text:
        return fallback
    if len(text) > 80:
        cut = text[:80]
        if " " in cut:
            cut = cut[:cut.rfind(" ")]
        text = cut + "..."
    return text[0].upper() + text[1:]
