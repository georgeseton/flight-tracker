"""The list of future enhancements on the settings page, kept in ideas.json."""
from __future__ import annotations

import threading
from datetime import date
from pathlib import Path

from timetable import read_json, write_json

MAX_LENGTH = 1000
MAX_IDEAS = 200
_lock = threading.Lock()


def read(path: Path) -> list:
    return read_json(path, [])


def change(path: Path, body: dict) -> list:
    """{"add": text}, {"id": 3, "done": true} or {"remove": 3}. Returns the new list."""
    with _lock:
        ideas = read(path)
        if "add" in body:
            text = str(body["add"] or "").strip()
            if not text:
                raise ValueError("Write something first")
            if len(text) > MAX_LENGTH:
                raise ValueError(f"That's too long - keep it under {MAX_LENGTH} characters")
            if len(ideas) >= MAX_IDEAS:
                raise ValueError("The list is full - remove some old ones first")
            ideas.append({"id": max((i["id"] for i in ideas), default=0) + 1, "text": text,
                          "added": date.today().isoformat(), "done": False})
        else:
            wanted = body.get("remove", body.get("id"))
            idea = next((i for i in ideas if i["id"] == wanted), None)
            if not idea:
                raise ValueError("That one has already been removed")
            if "remove" in body:
                ideas.remove(idea)
            else:
                idea["done"] = bool(body.get("done"))
        write_json(path, ideas)
        return ideas
