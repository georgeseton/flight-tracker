"""
Voice questions for the desk board.

  speech  -> text     faster-whisper running on the Pi (free, offline)
  text    -> answer   Claude via the Anthropic API, with tools to read the board's
                      flight list and weather, plus web search for anything else
  answer  -> credit   every reply's token usage is costed and taken off credit.json
"""
from __future__ import annotations

import json
import tempfile
import threading
import urllib.error
import urllib.request
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

HERE = Path(__file__).resolve().parent
CREDIT_PATH = HERE / "credit.json"
LONDON = ZoneInfo("Europe/London")
API_URL = "https://api.anthropic.com/v1/messages"

# ------------------------------------------------------------------ credit counter

_credit_lock = threading.Lock()


def read_credit() -> dict:
    if CREDIT_PATH.exists():
        return json.loads(CREDIT_PATH.read_text())
    return {"balance_usd": 0.0, "spent_usd": 0.0, "questions": 0}


def set_credit(amount_usd: float) -> dict:
    """Call after topping up in the Anthropic Console: sets the balance the board counts down from."""
    with _credit_lock:
        c = read_credit()
        c["balance_usd"] = round(float(amount_usd), 4)
        CREDIT_PATH.write_text(json.dumps(c, indent=2))
        return c


def spend(cost_usd: float) -> dict:
    with _credit_lock:
        c = read_credit()
        c["balance_usd"] = round(c["balance_usd"] - cost_usd, 6)
        c["spent_usd"] = round(c["spent_usd"] + cost_usd, 6)
        c["questions"] += 1
        CREDIT_PATH.write_text(json.dumps(c, indent=2))
        return c


def cost_of(usage: dict, prices: dict) -> float:
    """USD cost of one API response, from the usage block it returns."""
    m = 1_000_000
    cost = usage.get("input_tokens", 0) * prices["input_per_mtok"] / m
    cost += usage.get("output_tokens", 0) * prices["output_per_mtok"] / m
    cost += usage.get("cache_read_input_tokens", 0) * prices.get("cache_read_per_mtok", 0) / m
    cost += usage.get("cache_creation_input_tokens", 0) * prices["input_per_mtok"] * 1.25 / m
    searches = (usage.get("server_tool_use") or {}).get("web_search_requests", 0)
    cost += searches * prices.get("per_web_search", 0)
    return cost


# ------------------------------------------------------------------ speech to text

_whisper = None
_whisper_lock = threading.Lock()


def transcribe(audio: bytes, model_size: str = "base.en") -> str:
    """Turn recorded audio (webm/ogg/wav from the browser) into text, on the Pi itself."""
    global _whisper
    try:
        from faster_whisper import WhisperModel
    except ImportError as e:
        raise RuntimeError("Speech-to-text isn't installed. Run: pip install faster-whisper") from e
    with _whisper_lock:
        if _whisper is None:  # first question is slower while the model loads
            _whisper = WhisperModel(model_size, device="cpu", compute_type="int8")
        with tempfile.NamedTemporaryFile(suffix=".webm") as f:
            f.write(audio)
            f.flush()
            segments, _ = _whisper.transcribe(
                f.name, language="en", beam_size=1, vad_filter=True,
                initial_prompt="Questions about Manchester Airport flights, airlines and aircraft "
                               "such as the A380, 747, 787, A350, easyJet, Jet2, Emirates.")
            return " ".join(s.text.strip() for s in segments).strip()


# ------------------------------------------------------------------ asking Claude

TOOLS = [
    {
        "name": "get_flights",
        "description": "Manchester Airport (EGCC) arrivals and/or departures from the live board. "
                       "Covers roughly the last hour to 8 hours ahead. Each flight has scheduled time, "
                       "flight number, airline, origin/destination, aircraft model and status.",
        "input_schema": {
            "type": "object",
            "properties": {
                "direction": {"type": "string", "enum": ["arrivals", "departures", "both"]},
                "aircraft_contains": {"type": "string",
                                      "description": "Optional filter on aircraft model, e.g. 'A380' or '747'."},
            },
            "required": ["direction"],
        },
    },
    {
        "name": "get_weather",
        "description": "Current Manchester Airport weather from the METAR: temperature, wind, "
                       "visibility, pressure, cloud, the raw METAR, and the estimated runway in use.",
        "input_schema": {"type": "object", "properties": {}},
    },
]

SYSTEM = """You live inside a little airport departures-style board on the desk of an aviation \
enthusiast near Manchester Airport. He taps the screen and asks you things out loud.

- Your answer is shown in large text on a 7-inch screen and may be read aloud, so keep it to \
one to three short sentences. Plain text only: no markdown, lists or emoji.
- For Manchester flights, aircraft and weather, use the tools. Times are UK local time.
- The flight data only covers about the last hour to 8 hours ahead. If something isn't in it, \
say so plainly rather than guessing.
- The runway in use is an estimate from the wind, so say "probably".
- For anything else, use web search if you need current facts, otherwise just answer.
- If the question looks garbled (it came from speech recognition), make your best guess at \
what he meant, or ask him to try again."""


def _post(body: dict, api_key: str) -> dict:
    req = urllib.request.Request(
        API_URL, data=json.dumps(body).encode(), method="POST",
        headers={"x-api-key": api_key, "anthropic-version": "2023-06-01",
                 "content-type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=60) as resp:
            return json.load(resp)
    except urllib.error.HTTPError as e:
        detail = e.read().decode(errors="replace")
        raise RuntimeError(f"Claude API error {e.code}: {detail[:300]}") from e


def ask(question: str, cfg: dict, run_tool, post=_post) -> dict:
    """Answer one question. run_tool(name, input) -> dict is supplied by board.py.

    Returns {"answer", "cost_usd", "credit"}.
    """
    prices = cfg["claude_prices"]
    tools = list(TOOLS)
    if cfg.get("web_search", True):
        tools.append({"type": cfg.get("web_search_tool", "web_search_20250305"),
                      "name": "web_search", "max_uses": 2})
    now = datetime.now(LONDON).strftime("%A %d %B %Y, %H:%M")
    messages = [{"role": "user", "content": question}]
    cost = 0.0

    for _ in range(6):  # a few rounds of tool use at most
        body = {"model": cfg["claude_model"], "max_tokens": 400,
                "system": SYSTEM + f"\n\nIt is now {now} in Manchester.",
                "tools": tools, "messages": messages}
        try:
            resp = post(body, cfg["anthropic_key"])
        except RuntimeError as e:
            # if this account/model rejects the web search tool, carry on without it
            if "web_search" in str(e) and any(t.get("name") == "web_search" for t in tools):
                tools = [t for t in tools if t.get("name") != "web_search"]
                continue
            raise
        cost += cost_of(resp.get("usage", {}), prices)

        if resp.get("stop_reason") != "tool_use":
            answer = " ".join(b["text"] for b in resp.get("content", []) if b.get("type") == "text")
            return {"answer": answer.strip() or "Sorry, I didn't get an answer for that.",
                    "cost_usd": round(cost, 6), "credit": spend(cost)}

        messages.append({"role": "assistant", "content": resp["content"]})
        results = []
        for block in resp["content"]:
            if block.get("type") == "tool_use":
                try:
                    out = run_tool(block["name"], block.get("input") or {})
                except Exception as e:
                    out = {"error": str(e)}
                results.append({"type": "tool_result", "tool_use_id": block["id"],
                                "content": json.dumps(out)})
        messages.append({"role": "user", "content": results})

    return {"answer": "Sorry, that one got too complicated. Try asking it a different way.",
            "cost_usd": round(cost, 6), "credit": spend(cost)}
