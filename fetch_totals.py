"""
Fetch a single season's "totals" table from Basketball-Reference and
normalize it into one row per player (collapsing the extra per-team rows
Basketball-Reference adds for players traded mid-season).
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

import pandas as pd

from common import polite_get, read_tables, find_table_with_columns, totals_url_for_year

REQUIRED_COLS = {"Player", "Pos", "Team", "G", "FG", "FGA", "FT", "FTA",
                  "TRB", "AST", "STL", "BLK", "TOV", "PTS"}

# Columns we keep in the normalized per-player record.
KEEP_COLS = ["Player", "Pos", "Team", "G", "MP", "FG", "FGA", "FT", "FTA",
             "3P", "TRB", "AST", "STL", "BLK", "TOV", "PTS"]


def fetch_season_totals(year: int) -> list[dict]:
    """Returns one dict per player for the given season (season ending in
    `year`), with mid-season-trade duplicate rows collapsed into a single
    combined-team row."""
    html = polite_get(totals_url_for_year(year))
    tables = read_tables(html)
    df = find_table_with_columns(tables, REQUIRED_COLS)

    # Drop repeated header rows Basketball-Reference sprinkles into long
    # tables, and rows for the summary/blank separators.
    df = df[df["Player"].notna()]
    df = df[df["Player"] != "Player"]

    for col in ["G", "MP", "FG", "FGA", "FT", "FTA", "3P", "TRB", "AST", "STL", "BLK", "TOV", "PTS"]:
        if col in df.columns:
            df[col] = pd.to_numeric(df[col], errors="coerce")

    df = df.dropna(subset=["PTS"])

    # A player traded mid-season appears once per team plus one combined
    # row; the combined row always has the highest game/point total of any
    # row for that player, regardless of whether Basketball-Reference is
    # currently labeling it "TOT", "2TM", "3TM", etc. Selecting max(PTS)
    # per player is robust to that label changing.
    df = df.sort_values("PTS", ascending=False)
    df = df.drop_duplicates(subset=["Player"], keep="first")

    keep = [c for c in KEEP_COLS if c in df.columns]
    records = df[keep].to_dict(orient="records")
    # Clean NaNs -> 0 for counting stats so downstream math never sees NaN.
    for r in records:
        for k, v in list(r.items()):
            if k in ("Player", "Pos", "Team"):
                continue
            if pd.isna(v):
                r[k] = 0
            else:
                r[k] = float(v)
    return records


if __name__ == "__main__":
    year = int(sys.argv[1])
    out_path = Path(sys.argv[2]) if len(sys.argv) > 2 else None
    data = fetch_season_totals(year)
    print(f"Fetched {len(data)} players for season ending {year}", file=sys.stderr)
    if out_path:
        out_path.write_text(json.dumps(data, indent=2))
    else:
        print(json.dumps(data, indent=2))
