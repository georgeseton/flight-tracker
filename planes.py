"""Aircraft names: ICAO type codes from the live feed, and short names for the screen."""
from __future__ import annotations

import re

TYPES = {
    "A19N": "Airbus A319neo", "A20N": "Airbus A320neo", "A21N": "Airbus A321neo",
    "A318": "Airbus A318", "A319": "Airbus A319", "A320": "Airbus A320", "A321": "Airbus A321",
    "A306": "Airbus A300-600", "A310": "Airbus A310",
    "A332": "Airbus A330-200", "A333": "Airbus A330-300", "A338": "Airbus A330-800", "A339": "Airbus A330-900",
    "A342": "Airbus A340-200", "A343": "Airbus A340-300", "A345": "Airbus A340-500", "A346": "Airbus A340-600",
    "A359": "Airbus A350-900", "A35K": "Airbus A350-1000", "A388": "Airbus A380-800", "A400": "Airbus A400M",
    "BCS1": "Airbus A220-100", "BCS3": "Airbus A220-300",
    "B733": "Boeing 737-300", "B734": "Boeing 737-400", "B735": "Boeing 737-500", "B736": "Boeing 737-600",
    "B737": "Boeing 737-700", "B738": "Boeing 737-800", "B739": "Boeing 737-900",
    "B37M": "Boeing 737 MAX 7", "B38M": "Boeing 737 MAX 8", "B39M": "Boeing 737 MAX 9", "B3XM": "Boeing 737 MAX 10",
    "B742": "Boeing 747-200", "B744": "Boeing 747-400", "B748": "Boeing 747-8", "BLCF": "Boeing 747 Dreamlifter",
    "B752": "Boeing 757-200", "B753": "Boeing 757-300",
    "B762": "Boeing 767-200", "B763": "Boeing 767-300", "B764": "Boeing 767-400",
    "B772": "Boeing 777-200", "B77L": "Boeing 777-200LR", "B773": "Boeing 777-300", "B77W": "Boeing 777-300ER",
    "B788": "Boeing 787-8", "B789": "Boeing 787-9", "B78X": "Boeing 787-10",
    "AT43": "ATR 42-300", "AT45": "ATR 42-500", "AT46": "ATR 42-600",
    "AT72": "ATR 72-200", "AT75": "ATR 72-500", "AT76": "ATR 72-600",
    "DH8D": "Dash 8-400", "CRJ7": "CRJ-700", "CRJ9": "CRJ-900", "CRJX": "CRJ-1000",
    "E135": "Embraer 135", "E145": "Embraer 145", "E170": "Embraer 170", "E75L": "Embraer 175",
    "E75S": "Embraer 175", "E190": "Embraer 190", "E195": "Embraer 195",
    "E290": "Embraer 190-E2", "E295": "Embraer 195-E2",
    "MD11": "McDonnell Douglas MD-11", "C17": "Boeing C-17", "CONC": "Concorde",
    "A124": "Antonov An-124", "A225": "Antonov An-225",
}


def model(fl: dict) -> str:
    """What the flight is flown by: the aircraft actually seen, else the planned type."""
    return TYPES.get((fl.get("live") or {}).get("type") or "", "") or fl["aircraft"]


def short(name: str) -> str:
    name = re.sub(r"^(Airbus|Boeing|McDonnell Douglas|Antonov)\s+", "", name)
    name = re.sub(r"\s*\(.*?\)", "", name)
    return re.sub(r"\s*\bneo\b", "neo", name, flags=re.I)
