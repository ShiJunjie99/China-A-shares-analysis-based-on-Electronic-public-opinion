"""Exchange closures for chart gaps, including snapshots predating calendar retention."""
import datetime as dt
import json
from pathlib import Path

HOLIDAYS = frozenset(json.loads((Path(__file__).parent/"data/exchange-holidays.json").read_text())["holidays"])


def closures(state, first, last):
    sessions = set(state.get("marketSessions", []))
    observed = sessions | {d for returns in state.get("industryReturns", {}).values() for d in returns}
    earliest, latest = min(sessions, default=""), max(sessions, default="")
    closed = set()
    day = first
    while day <= last:
        key = day.isoformat()
        if key not in observed and (day.weekday()>=5 or key in HOLIDAYS or earliest <= key <= latest):
            closed.add(key)
        day += dt.timedelta(days=1)
    return closed
