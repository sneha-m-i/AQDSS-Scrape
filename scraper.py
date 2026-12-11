"""
Scraper for the AIRWISE-Delhi Decision Support System (DSS) page, IITM Pune.
https://ews.tropmet.res.in/dss/index.php

The page embeds its chart data as JavaScript variables:
  BB_DATES, BB_VALS  -> daily stubble burning contribution to Delhi PM2.5 (%)
  SRC_DATES, SRC     -> 4-day forecast of source contributions to Delhi PM2.5 (%)

Update rules
  Stubble burning series:
    new dates are added; if the site changes a past value, the new value is
    kept and the old one is written to revisions_log.csv.
  Source contribution forecast:
    each run writes only the forecast dates AFTER the run date (IST).
    Existing rows for those dates are overwritten with the latest numbers
    (old numbers go to revisions_log.csv). The run date and earlier dates are
    left unchanged, so each day keeps the last forecast made before it began.
    Exception: on the very first run (empty forecast file) every date on the
    page is saved.

Only the Python standard library is used.
"""

import argparse
import csv
import gzip
import json
import os
import re
import sys
import time
import urllib.request
from datetime import date, datetime
from zoneinfo import ZoneInfo

URL = "https://ews.tropmet.res.in/dss/index.php"
IST = ZoneInfo("Asia/Kolkata")
DATA_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "data")

STUBBLE_FILE = "stubble_burning_daily.csv"
FORECAST_FILE = "source_contribution_forecast.csv"
REVISIONS_FILE = "revisions_log.csv"
LOG_FILE = "scrape_log.csv"
RAW_DIR = "raw_html"

STUBBLE_COLS = ["date", "stubble_burning_pct", "first_scraped_at", "updated_at"]
FORECAST_COLS = ["target_date", "source_name", "source_group", "contribution_pct",
                 "forecast_start_date", "updated_at"]
REVISION_COLS = ["detected_at", "dataset", "date", "source_name", "old_value",
                 "new_value", "old_forecast_start_date", "new_forecast_start_date"]
LOG_COLS = ["run_at", "status", "stubble_latest_date", "forecast_dates",
            "stubble_added", "stubble_revised", "forecast_added",
            "forecast_updated", "message"]

SUM_TOLERANCE = 1.0   # each forecast day should add up to 100 +/- this
VALUE_EPS = 1e-9      # differences smaller than this are not treated as changes


class ScrapeError(Exception):
    pass


# ----------------------------------------------------------------- fetching
def fetch_html(url=URL, attempts=3, timeout=60):
    last = None
    for i in range(attempts):
        try:
            req = urllib.request.Request(url, headers={
                "User-Agent": "Mozilla/5.0 (AQDSS-Scrape; research data collection)",
                "Accept": "text/html",
            })
            with urllib.request.urlopen(req, timeout=timeout) as r:
                return r.read().decode("utf-8", errors="replace")
        except Exception as e:  # network errors, timeouts, HTTP errors
            last = e
            if i < attempts - 1:
                time.sleep(20 * (i + 1))
    raise ScrapeError(f"Could not download page after {attempts} attempts: {last}")


# ------------------------------------------------------------------ parsing
def _js_var(html, name):
    m = re.search(r"\bvar\s+" + name + r"\s*=\s*(\[.*?\])\s*;", html, re.S)
    if not m:
        raise ScrapeError(f"Variable {name} not found on page (layout may have changed)")
    try:
        return json.loads(m.group(1))
    except json.JSONDecodeError as e:
        raise ScrapeError(f"Variable {name} could not be parsed: {e}")


def parse(html):
    bb_dates = [str(d)[:10] for d in _js_var(html, "BB_DATES")]
    bb_vals = _js_var(html, "BB_VALS")
    src_dates = [str(d)[:10] for d in _js_var(html, "SRC_DATES")]
    src = _js_var(html, "SRC")

    # validation
    if len(bb_dates) != len(bb_vals):
        raise ScrapeError(f"BB_DATES has {len(bb_dates)} items but BB_VALS has {len(bb_vals)}")
    for d in bb_dates + src_dates:
        date.fromisoformat(d)
    if not src_dates or not src:
        raise ScrapeError("Forecast data is empty")
    for s in src:
        if len(s.get("data", [])) != len(src_dates):
            raise ScrapeError(f"Source '{s.get('name')}' has {len(s.get('data', []))} values, "
                              f"expected {len(src_dates)}")
    for j, d in enumerate(src_dates):
        total = sum(float(s["data"][j]) for s in src if s["data"][j] is not None)
        if abs(total - 100) > SUM_TOLERANCE:
            raise ScrapeError(f"Forecast for {d} adds up to {total:.2f}%, not 100%")

    stubble = {d: float(v) for d, v in zip(bb_dates, bb_vals) if v is not None}
    forecast = []
    for j, d in enumerate(src_dates):
        for s in src:
            v = s["data"][j]
            if v is None:
                continue
            forecast.append({"target_date": d, "source_name": s["name"],
                             "source_group": s.get("group", ""),
                             "contribution_pct": float(v)})
    return {"stubble": stubble, "src_dates": src_dates,
            "source_order": [s["name"] for s in src], "forecast": forecast}


# ---------------------------------------------------------------- csv utils
def read_csv(path):
    if not os.path.exists(path):
        return []
    with open(path, newline="", encoding="utf-8") as f:
        return list(csv.DictReader(f))


def write_csv(path, cols, rows):
    tmp = path + ".tmp"
    with open(tmp, "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=cols)
        w.writeheader()
        w.writerows(rows)
    os.replace(tmp, path)


def append_csv(path, cols, rows):
    new = not os.path.exists(path)
    with open(path, "a", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=cols)
        if new:
            w.writeheader()
        w.writerows(rows)


def fmt(v):
    return repr(float(v))


def changed(old, new):
    return abs(float(old) - float(new)) > VALUE_EPS


# ------------------------------------------------------------------ updates
def update_stubble(data_dir, stubble, stamp):
    path = os.path.join(data_dir, STUBBLE_FILE)
    rows = {r["date"]: r for r in read_csv(path)}
    added, revised, revisions = 0, 0, []
    for d, v in stubble.items():
        if d not in rows:
            rows[d] = {"date": d, "stubble_burning_pct": fmt(v),
                       "first_scraped_at": stamp, "updated_at": stamp}
            added += 1
        elif changed(rows[d]["stubble_burning_pct"], v):
            revisions.append({"detected_at": stamp, "dataset": "stubble_burning_daily",
                              "date": d, "source_name": "",
                              "old_value": rows[d]["stubble_burning_pct"], "new_value": fmt(v),
                              "old_forecast_start_date": "", "new_forecast_start_date": ""})
            rows[d]["stubble_burning_pct"] = fmt(v)
            rows[d]["updated_at"] = stamp
            revised += 1
    if added or revised or not os.path.exists(path):
        write_csv(path, STUBBLE_COLS, [rows[k] for k in sorted(rows)])
    return added, revised, revisions


def update_forecast(data_dir, parsed, run_date, stamp):
    path = os.path.join(data_dir, FORECAST_FILE)
    existing = read_csv(path)
    first_run = len(existing) == 0
    rows = {(r["target_date"], r["source_name"]): r for r in existing}
    start = parsed["src_dates"][0]
    added, updated, revisions = 0, 0, []

    for rec in parsed["forecast"]:
        d = rec["target_date"]
        if not first_run and date.fromisoformat(d) <= run_date:
            continue  # today and earlier are frozen
        key = (d, rec["source_name"])
        new_row = {"target_date": d, "source_name": rec["source_name"],
                   "source_group": rec["source_group"],
                   "contribution_pct": fmt(rec["contribution_pct"]),
                   "forecast_start_date": start, "updated_at": stamp}
        if key not in rows:
            rows[key] = new_row
            added += 1
        elif changed(rows[key]["contribution_pct"], rec["contribution_pct"]):
            old = rows[key]
            revisions.append({"detected_at": stamp, "dataset": "source_contribution_forecast",
                              "date": d, "source_name": rec["source_name"],
                              "old_value": old["contribution_pct"],
                              "new_value": new_row["contribution_pct"],
                              "old_forecast_start_date": old["forecast_start_date"],
                              "new_forecast_start_date": start})
            rows[key] = new_row
            updated += 1

    if added or updated or not os.path.exists(path):
        order = {n: i for i, n in enumerate(parsed["source_order"])}
        out = sorted(rows.values(), key=lambda r: (r["target_date"],
                                                   order.get(r["source_name"], 10**6),
                                                   r["source_name"]))
        write_csv(path, FORECAST_COLS, out)
    return added, updated, revisions


# --------------------------------------------------------------------- main
def run(data_dir=DATA_DIR, html=None, now=None):
    os.makedirs(data_dir, exist_ok=True)
    now = now or datetime.now(IST)
    stamp = now.strftime("%Y-%m-%d %H:%M IST")
    log = {c: "" for c in LOG_COLS}
    log["run_at"] = stamp
    try:
        html = html if html is not None else fetch_html()
        parsed = parse(html)
        s_add, s_rev, s_revs = update_stubble(data_dir, parsed["stubble"], stamp)
        f_add, f_upd, f_revs = update_forecast(data_dir, parsed, now.date(), stamp)
        if s_revs or f_revs:
            append_csv(os.path.join(data_dir, REVISIONS_FILE), REVISION_COLS, s_revs + f_revs)
        if s_add or s_rev or f_add or f_upd:
            raw = os.path.join(data_dir, RAW_DIR)
            os.makedirs(raw, exist_ok=True)
            with gzip.open(os.path.join(raw, now.strftime("%Y-%m-%d_%H%M") + ".html.gz"),
                           "wt", encoding="utf-8") as f:
                f.write(html)
        log.update({"status": "ok",
                    "stubble_latest_date": max(parsed["stubble"]) if parsed["stubble"] else "",
                    "forecast_dates": " ".join(parsed["src_dates"]),
                    "stubble_added": s_add, "stubble_revised": s_rev,
                    "forecast_added": f_add, "forecast_updated": f_upd,
                    "message": "new data" if (s_add or s_rev or f_add or f_upd) else "no change"})
        ok = True
    except Exception as e:
        log.update({"status": "error", "message": f"{type(e).__name__}: {e}"})
        ok = False
    append_csv(os.path.join(data_dir, LOG_FILE), LOG_COLS, [log])
    print(json.dumps(log, indent=2))
    return ok


def main():
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--data-dir", default=DATA_DIR)
    ap.add_argument("--html-file", help="parse a saved page instead of downloading (testing)")
    ap.add_argument("--now", help="pretend run time, e.g. '2026-12-12 09:00' (testing)")
    a = ap.parse_args()
    html = open(a.html_file, encoding="utf-8").read() if a.html_file else None
    now = datetime.strptime(a.now, "%Y-%m-%d %H:%M").replace(tzinfo=IST) if a.now else None
    sys.exit(0 if run(a.data_dir, html, now) else 1)


if __name__ == "__main__":
    main()
