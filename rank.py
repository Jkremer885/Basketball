"""
The roto-style ranking engine.

For each of 8 categories every player is given a score equal to their
rank position translated into points: in a pool of N players, the best
performer scores N, the worst scores 1. Ties split the points they'd
otherwise occupy evenly (standard fantasy "average rank" tie handling).

Categories and direction (best -> highest score):
  PTS   higher is better
  3P    higher is better (made three-pointers)
  TOV   LOWER is better (fewest turnovers scores highest)
  BLK   higher is better
  STL   higher is better
  AST   higher is better
  TRB   higher is better
  FT%   higher is better, weighted by attempts (see below)
  FG%   higher is better, weighted by attempts (see below)

FT% / FG% weighting
--------------------
A pure percentage rank lets a player who is 3-for-3 outrank a 90% shooter
on 600 attempts. Instead we rank players on a volume-weighted "value"
score, the standard fantasy-basketball approach:

    value = (player_pct - league_avg_pct) * player_attempts

where league_avg_pct is the *weighted* league average across the ranked
pool (total makes / total attempts, not an average of each player's own
percentage). This rewards high-volume + high-percentage shooters and
punishes high-volume + poor-percentage shooters, while a player with very
few attempts contributes almost nothing either way -- exactly the
intuition "weighted by the most attempts" is getting at.

Each season (and each rolling window) is ranked completely independently:
league averages, ranks, and scores are all computed fresh from that
season/window's own player pool only. Nothing is pooled across seasons.
"""
from __future__ import annotations

from typing import Iterable


def rank_series(values: dict[str, float], ascending: bool = False) -> dict[str, float]:
    """values: player_id -> raw stat value. Returns player_id -> points,
    where the best player in the pool scores len(values) and the worst
    scores 1, with tied players splitting their block's points evenly."""
    n = len(values)
    if n == 0:
        return {}
    items = sorted(values.items(), key=lambda kv: kv[1], reverse=not ascending)
    scores: dict[str, float] = {}
    i = 0
    while i < n:
        j = i
        while j + 1 < n and items[j + 1][1] == items[i][1]:
            j += 1
        # 1-indexed finishing positions i+1 .. j+1 (1 = best) share their points.
        positions = range(i + 1, j + 2)
        pts = [n - p + 1 for p in positions]
        avg_pts = sum(pts) / len(pts)
        for k in range(i, j + 1):
            scores[items[k][0]] = avg_pts
        i = j + 1
    return scores


def weighted_pct_value(pct_num: dict[str, float], pct_den: dict[str, float]) -> dict[str, float]:
    """pct_num: player_id -> makes (e.g. FT), pct_den: player_id -> attempts
    (e.g. FTA). Returns player_id -> (player_pct - league_weighted_avg_pct) * attempts."""
    total_num = sum(pct_num.values())
    total_den = sum(pct_den.values())
    league_avg = (total_num / total_den) if total_den > 0 else 0.0
    out = {}
    for pid, den in pct_den.items():
        if den <= 0:
            out[pid] = 0.0
            continue
        player_pct = pct_num.get(pid, 0.0) / den
        out[pid] = (player_pct - league_avg) * den
    return out


CATEGORY_SPECS = [
    ("PTS", "counting", False),
    ("3P", "counting", False),
    ("TOV", "counting", True),   # ascending = lower is better
    ("BLK", "counting", False),
    ("STL", "counting", False),
    ("AST", "counting", False),
    ("TRB", "counting", False),
    ("FT%", "pct", False),       # handled specially via weighted_pct_value
    ("FG%", "pct", False),
]


def rank_players(players: list[dict]) -> list[dict]:
    """players: list of dicts each with at least Player, Pos, and the raw
    counting stats (PTS, TOV, BLK, STL, AST, TRB, FT, FTA, FG, FGA).
    Returns a new list of dicts (sorted by overall rank, best first) with
    per-category scores, Total, and Rank added. Player names are assumed
    unique within the input list (true for a single season / window)."""
    ids = [p["Player"] for p in players]
    by_id = {p["Player"]: p for p in players}

    cat_scores: dict[str, dict[str, float]] = {}

    for cat, kind, ascending in CATEGORY_SPECS:
        if kind == "counting":
            values = {pid: by_id[pid].get(cat, 0.0) for pid in ids}
            cat_scores[cat] = rank_series(values, ascending=ascending)
        else:
            num_key, den_key = ("FT", "FTA") if cat == "FT%" else ("FG", "FGA")
            num = {pid: by_id[pid].get(num_key, 0.0) for pid in ids}
            den = {pid: by_id[pid].get(den_key, 0.0) for pid in ids}
            value = weighted_pct_value(num, den)
            cat_scores[cat] = rank_series(value, ascending=False)

    totals = {pid: sum(cat_scores[cat][pid] for cat, _, _ in CATEGORY_SPECS) for pid in ids}
    overall_rank = rank_series(totals, ascending=False)  # highest total -> rank score N
    n = len(ids)

    out = []
    for pid in ids:
        p = by_id[pid]
        row = {
            "Player": p["Player"],
            "Pos": p.get("Pos", ""),
            "Team": p.get("Team", ""),
            "G": p.get("G", 0),
        }
        for cat, _, _ in CATEGORY_SPECS:
            row[f"{cat}_score"] = round(cat_scores[cat][pid], 2)
        row["FT%_raw"] = round(p.get("FT", 0) / p["FTA"], 3) if p.get("FTA", 0) else None
        row["FG%_raw"] = round(p.get("FG", 0) / p["FGA"], 3) if p.get("FGA", 0) else None
        for raw_cat in ["PTS", "3P", "TOV", "BLK", "STL", "AST", "TRB", "FTA", "FGA"]:
            row[raw_cat] = p.get(raw_cat, 0)
        row["Total"] = round(totals[pid], 2)
        # Convert the points-based overall score back into a human "#1 is
        # best" rank: N players, so rank = N - score + 1 for a clean value,
        # but ties need the same average-position handling. We already
        # have avg points from rank_series; invert consistently:
        row["_overall_score"] = overall_rank[pid]
        out.append(row)

    # Assign human-facing rank (1 = best) from the overall score, handling
    # ties as equal ranks (1, 2, 2, 4 style).
    out.sort(key=lambda r: r["_overall_score"], reverse=True)
    rank = 0
    last_score = None
    seen = 0
    for row in out:
        seen += 1
        if row["_overall_score"] != last_score:
            rank = seen
            last_score = row["_overall_score"]
        row["Rank"] = rank
        del row["_overall_score"]

    return out
