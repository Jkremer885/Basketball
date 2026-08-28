"""
Shared helpers for fetching and parsing Basketball-Reference pages.

Design notes
------------
Basketball-Reference occasionally ships some of its tables inside HTML
comments (a long-standing quirk of the site) so that a naive scraper that
only looks at the "visible" DOM misses them. `read_tables()` below handles
this by parsing both the raw HTML and the contents of every HTML comment,
and returning whichever tables were found.

We keep request volume very low and add a polite delay between requests,
since this script is meant to run unattended, nightly, forever.
"""
from __future__ import annotations

import datetime as dt
import io
import re
import time
import sys

import pandas as pd
import requests

USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/124.0 Safari/537.36 "
    "nba-roto-rankings-bot/1.0 (personal, low-volume, nightly; "
    "contact: repo owner via GitHub issues)"
)

REQUEST_DELAY_SECONDS = 4.0
MAX_RETRIES = 4
BASE_BACKOFF_SECONDS = 8.0

# Earliest season this project tracks (season *ending* in this year, i.e.
# 2021 = the 2020-21 season). The current season is always computed from
# today's date, so this project needs no updates in future years -- 2028,
# 2029, etc. all fall out of season_end_year() below automatically.
MIN_SEASON_END_YEAR = 2021


def polite_get(url: str) -> str:
    """GET a Basketball-Reference URL with a descriptive UA, retries on
    429/503, and a small delay before returning so the *next* call this
    process makes is naturally throttled."""
    last_err = None
    for attempt in range(1, MAX_RETRIES + 1):
        try:
            resp = requests.get(
                url,
                headers={"User-Agent": USER_AGENT, "Accept-Language": "en-US,en;q=0.9"},
                timeout=30,
            )
            if resp.status_code == 200:
                time.sleep(REQUEST_DELAY_SECONDS)
                return resp.text
            if resp.status_code in (429, 503):
                wait = BASE_BACKOFF_SECONDS * attempt
                print(f"  [{resp.status_code}] rate-limited on {url}, waiting {wait:.0f}s "
                      f"(attempt {attempt}/{MAX_RETRIES})", file=sys.stderr)
                time.sleep(wait)
                continue
            resp.raise_for_status()
        except requests.RequestException as exc:
            last_err = exc
            wait = BASE_BACKOFF_SECONDS * attempt
            print(f"  request error on {url}: {exc}; waiting {wait:.0f}s "
                  f"(attempt {attempt}/{MAX_RETRIES})", file=sys.stderr)
            time.sleep(wait)
    raise RuntimeError(f"Failed to fetch {url} after {MAX_RETRIES} attempts") from last_err


_COMMENT_RE = re.compile(r"<!--(.*?)-->", re.DOTALL)


def read_tables(html: str) -> list[pd.DataFrame]:
    """Return every <table> found in the page, including ones Basketball-
    Reference hides inside HTML comments."""
    tables: list[pd.DataFrame] = []
    try:
        tables.extend(pd.read_html(io.StringIO(html)))
    except ValueError:
        pass
    for comment in _COMMENT_RE.findall(html):
        if "<table" not in comment:
            continue
        try:
            tables.extend(pd.read_html(io.StringIO(comment)))
        except ValueError:
            continue
    return tables


def find_table_with_columns(tables: list[pd.DataFrame], required_cols: set[str]) -> pd.DataFrame:
    """Pick the table whose columns are a superset of required_cols and has
    the most rows (handles pages with several small tables plus the one we
    actually want)."""
    candidates = [t for t in tables if required_cols.issubset(set(str(c) for c in t.columns))]
    if not candidates:
        raise ValueError(f"No table found with columns {required_cols}")
    return max(candidates, key=len)


def season_end_year(as_of: dt.date) -> int:
    """Basketball-Reference names a season's totals page after the year it
    ENDS in. Aug 2026 -> the 2025-26 season -> NBA_2026_totals.html.
    Nov 2026 -> the 2026-27 season -> NBA_2027_totals.html."""
    return as_of.year + 1 if as_of.month >= 10 else as_of.year


def totals_url_for_year(year: int) -> str:
    return f"https://www.basketball-reference.com/leagues/NBA_{year}_totals.html"


def totals_url(as_of: dt.date) -> str:
    return totals_url_for_year(season_end_year(as_of))


def season_label(year: int) -> str:
    """2021 -> '2020-21'."""
    return f"{year - 1}-{str(year)[2:]}"


def all_season_years(as_of: dt.date) -> list[int]:
    """Every season this project tracks, oldest first, ending with whatever
    is 'current' as of as_of. Each year's ranking is computed completely
    independently of every other year -- no stats are pooled across
    seasons."""
    return list(range(MIN_SEASON_END_YEAR, season_end_year(as_of) + 1))


def daily_leaders_url(day: dt.date) -> str:
    return (
        "https://www.basketball-reference.com/friv/dailyleaders.fcgi"
        f"?month={day.month}&day={day.day}&year={day.year}"
    )
