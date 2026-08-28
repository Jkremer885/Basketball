"""
Nightly orchestrator. Run by the GitHub Actions workflow (or manually for
testing). Writes everything the static site (index.html) reads under
data/:

  data/season_totals/<year>.json   raw per-player season totals (one file
                                    per season, immutable once that season
                                    is over; refetched every run for the
                                    current season)
  data/rankings/season_<year>.json ranked output for that season
  data/rankings/last10.json        ranked output, trailing 10 days, current season
  data/rankings/last14.json        ranked output, trailing 14 days, current season
  data/game_logs.json              rolling window of recent daily box scores
                                    (only the last ~16 days are kept -- that's
                                    all Last-10/Last-14 ever need)
  data/meta.json                   last-updated timestamp + season list for
                                    the front end's season picker
"""
from __future__ import annotations

import datetime as dt
import json
import sys
from pathlib import Path

from common import all_season_years, season_end_year, season_label, MIN_SEASON_END_YEAR
from fetch_totals import fetch_season_totals
from fetch_daily import fetch_day
from rank import rank_players

ROOT = Path(__file__).resolve().parent.parent
DATA = ROOT / "data"
TOTALS_DIR = DATA / "season_totals"
RANKINGS_DIR = DATA / "rankings"
GAME_LOGS_PATH = DATA / "game_logs.json"
META_PATH = DATA / "meta.json"

ROLLING_LOOKBACK_DAYS = 16  # a couple days of slack beyond the 14-day window


def log(msg: str) -> None:
    print(msg, file=sys.stderr, flush=True)


def ensure_dirs() -> None:
    TOTALS_DIR.mkdir(parents=True, exist_ok=True)
    RANKINGS_DIR.mkdir(parents=True, exist_ok=True)


def update_season_totals(run_date: dt.date) -> int:
    """Fetch every season this project tracks that we don't already have
    cached, plus always refresh the current season. Returns the current
    season's end year."""
    current_year = season_end_year(run_date)
    years = all_season_years(run_date)
    for year in years:
        out_path = TOTALS_DIR / f"{year}.json"
        is_current = year == current_year
        if out_path.exists() and not is_current:
            continue  # completed season, already cached -- never changes
        log(f"Fetching season totals for {season_label(year)} (year={year}, "
            f"current={is_current})...")
        try:
            players = fetch_season_totals(year)
        except Exception as exc:
            if is_current:
                # Current season may simply have no data yet (off-season).
                log(f"  Could not fetch current season ({exc}); leaving prior "
                    f"data (if any) untouched.")
                continue
            raise
        if not players:
            log(f"  No player rows returned for {year}; skipping write.")
            continue
        out_path.write_text(json.dumps(players, indent=2))
        log(f"  Wrote {len(players)} players.")
    return current_year


def update_game_logs(run_date: dt.date) -> dict:
    if GAME_LOGS_PATH.exists():
        store = json.loads(GAME_LOGS_PATH.read_text())
    else:
        store = {"fetched_dates": [], "entries": []}

    fetched = set(store["fetched_dates"])
    entries = store["entries"]
    entries_by_date: dict[str, list[dict]] = {}
    for e in entries:
        entries_by_date.setdefault(e["Date"], []).append(e)

    needed_dates = [
        run_date - dt.timedelta(days=d) for d in range(1, ROLLING_LOOKBACK_DAYS + 1)
    ]
    # Always re-fetch the most recent 2 days to pick up late stat corrections.
    force_refresh = {(run_date - dt.timedelta(days=1)).isoformat(),
                      (run_date - dt.timedelta(days=2)).isoformat()}

    for day in needed_dates:
        key = day.isoformat()
        if key in fetched and key not in force_refresh:
            continue
        log(f"Fetching daily leaders for {key}...")
        try:
            day_entries = fetch_day(day)
        except Exception as exc:
            log(f"  Failed to fetch {key}: {exc}")
            continue
        entries_by_date[key] = day_entries
        fetched.add(key)
        log(f"  {len(day_entries)} player-games.")

    # Prune anything older than the lookback window so this file never grows
    # without bound.
    cutoff = (run_date - dt.timedelta(days=ROLLING_LOOKBACK_DAYS)).isoformat()
    entries_by_date = {d: v for d, v in entries_by_date.items() if d >= cutoff}
    fetched = {d for d in fetched if d >= cutoff}

    all_entries = [e for day_entries in entries_by_date.values() for e in day_entries]
    store = {"fetched_dates": sorted(fetched), "entries": all_entries}
    GAME_LOGS_PATH.write_text(json.dumps(store, indent=2))
    return store


def compute_rolling_ranking(store: dict, run_date: dt.date, days: int, pos_by_player: dict) -> list[dict]:
    cutoff = (run_date - dt.timedelta(days=days)).isoformat()
    agg: dict[str, dict] = {}
    for e in store["entries"]:
        if e["Date"] < cutoff:
            continue
        p = agg.setdefault(e["Player"], {
            "Player": e["Player"], "Pos": pos_by_player.get(e["Player"], ""),
            "Team": "", "G": 0,
            "PTS": 0.0, "3P": 0.0, "TOV": 0.0, "BLK": 0.0, "STL": 0.0, "AST": 0.0, "TRB": 0.0,
            "FT": 0.0, "FTA": 0.0, "FG": 0.0, "FGA": 0.0,
        })
        p["G"] += 1
        for stat in ["PTS", "3P", "TOV", "BLK", "STL", "AST", "TRB", "FT", "FTA", "FG", "FGA"]:
            p[stat] += e.get(stat, 0.0)
    return rank_players(list(agg.values()))


def main() -> None:
    run_date = dt.datetime.utcnow().date()
    log(f"=== Nightly run for {run_date.isoformat()} (UTC) ===")
    ensure_dirs()

    current_year = update_season_totals(run_date)

    # Rank every cached season independently.
    seasons_available = []
    for path in sorted(TOTALS_DIR.glob("*.json")):
        year = int(path.stem)
        players = json.loads(path.read_text())
        ranked = rank_players(players)
        (RANKINGS_DIR / f"season_{year}.json").write_text(json.dumps(ranked, indent=2))
        seasons_available.append(year)
        log(f"Ranked season {season_label(year)}: {len(ranked)} players.")

    # Rolling windows are only meaningful for the current, in-progress season.
    current_totals_path = TOTALS_DIR / f"{current_year}.json"
    pos_by_player = {}
    if current_totals_path.exists():
        for p in json.loads(current_totals_path.read_text()):
            pos_by_player[p["Player"]] = p.get("Pos", "")

    store = update_game_logs(run_date)

    for days, name in [(10, "last10"), (14, "last14")]:
        ranked = compute_rolling_ranking(store, run_date, days, pos_by_player)
        (RANKINGS_DIR / f"{name}.json").write_text(json.dumps(ranked, indent=2))
        log(f"Ranked {name}: {len(ranked)} players.")

    meta = {
        "last_updated_utc": dt.datetime.utcnow().isoformat(timespec="seconds") + "Z",
        "current_season_end_year": current_year,
        "seasons": [
            {"year": y, "label": season_label(y)}
            for y in sorted(seasons_available)
        ],
    }
    META_PATH.write_text(json.dumps(meta, indent=2))
    log("Done.")


if __name__ == "__main__":
    main()
