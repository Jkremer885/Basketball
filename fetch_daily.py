"""
Fetch one day's worth of box-score stat lines (every player who played
that day, one row each) from Basketball-Reference's "daily leaders" page.
This is what lets us build accurate Last-10-Days / Last-14-Days rolling
totals without scraping every individual player's full game log.
"""
from __future__ import annotations

import datetime as dt
import sys
from pathlib import Path

import pandas as pd

from common import polite_get, read_tables, find_table_with_columns, daily_leaders_url

REQUIRED_COLS = {"Player", "MP", "FG", "FGA", "FT", "FTA", "TRB", "AST",
                  "STL", "BLK", "TOV", "PTS"}

KEEP_COLS = ["Player", "MP", "FG", "FGA", "FT", "FTA", "3P", "TRB", "AST",
             "STL", "BLK", "TOV", "PTS"]


def fetch_day(day: dt.date) -> list[dict]:
    """Returns one dict per player-game for the given calendar date. Empty
    list on a no-games day (off-season, All-Star break, etc.)."""
    html = polite_get(daily_leaders_url(day))
    tables = read_tables(html)
    try:
        df = find_table_with_columns(tables, REQUIRED_COLS)
    except ValueError:
        return []  # no games that day

    df = df[df["Player"].notna()]
    df = df[df["Player"] != "Player"]

    for col in ["MP", "FG", "FGA", "FT", "FTA", "3P", "TRB", "AST", "STL", "BLK", "TOV", "PTS"]:
        if col in df.columns:
            df[col] = pd.to_numeric(df[col], errors="coerce")
    df = df.dropna(subset=["PTS"])

    keep = [c for c in KEEP_COLS if c in df.columns]
    records = df[keep].to_dict(orient="records")
    for r in records:
        r["Date"] = day.isoformat()
        for k, v in list(r.items()):
            if k in ("Player", "Date"):
                continue
            r[k] = 0 if pd.isna(v) else float(v)
    return records


if __name__ == "__main__":
    day = dt.date.fromisoformat(sys.argv[1])
    data = fetch_day(day)
    print(f"Fetched {len(data)} player-games for {day.isoformat()}", file=sys.stderr)
    import json
    print(json.dumps(data, indent=2))
