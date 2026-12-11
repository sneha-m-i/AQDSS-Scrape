"""
Scraper for the AIRWISE-Delhi Analysis page, IITM Pune.
https://ews.tropmet.res.in/analysis.php

Three datasets, run separately:

  hourly  Hourly PM2.5 and PM10 from the "Hourly verification" tab:
          Observation, IITM_WRF_CHEM_2km and IITM_WRF_CHEM_10km.
          Read from the `payload` object embedded in the page.
          Scheduled monthly. The page holds a rolling window of about two
          months, so a monthly run leaves no gaps.

  aqi     Hourly AQI from the "AQI" tab, read from the same `payload` object:
          AQI for PM2.5 and for PM10 (Observed, IITM_WRF_CHEM_2km,
          IITM_WRF_CHEM_10km, SAFAR/SAMEER) and the Combined Delhi AQI
          (SAFAR/SAMEER). Scheduled monthly with the hourly PM data.

  rtsa    Real-time Source Apportionment of PM2.5 (RTSA) from the "SA" tab.
          Read from https://ews.tropmet.res.in/analysis.php?rtsa_json=1
          Scheduled daily. Every run reads every date the feed offers, so the
          first run saved all available dates.

Update rules
  hourly, aqi
          Only hours up to the run time (compared in UTC, since the site does
          not state a time zone) are saved; later hours are model forecasts
          and are picked up as they pass. A value that is new fills an empty
          cell. A value that differs from the saved one replaces it and the old
          one goes to revisions_log.csv. A value missing from the page never
          erases a saved one. Hours that drop out of the page's window are kept.
  rtsa    New dates are added. For a date already saved, any changed share,
          standard deviation or day total replaces the saved one; a source the
          site no longer lists for that date is removed. Every change goes to
          revisions_log_<dataset>.csv.

Only the Python standard library is used.
Usage:  python analysis_scraper.py hourly
        python analysis_scraper.py aqi
        python analysis_scraper.py rtsa
"""

import argparse
import gzip
import json
import os
import re
import sys
from datetime import date, datetime, timezone

from scraper import (IST, ScrapeError, append_csv, changed, fetch_html, fmt,
                     read_csv, write_csv)

ANALYSIS_URL = "https://ews.tropmet.res.in/analysis.php"
RTSA_URL = ANALYSIS_URL + "?rtsa_json=1"
DATA_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "data", "analysis")

RTSA_FILE = "rtsa_source_share.csv"
RTSA_SUB_FILE = "rtsa_secondary_inorganic.csv"


def revisions_file(dataset):
    """Each dataset keeps its own logs so the two workflows never edit the same file."""
    return f"revisions_log_{dataset}.csv"


def log_file(dataset):
    return f"scrape_log_{dataset}.csv"

RAW_DIR = "raw"

# Hourly tables read from the page's `payload` object.
# Each spec lists (chart key in payload.charts, series label on the site, CSV column).
PM_SPEC = {
    "dataset": "hourly_pm", "file": "hourly_pm.csv",
    "series": [(chart, label, f"{pol}_{col}")
               for chart, pol in (("pm25", "pm25"), ("pm10", "pm10"))
               for label, col in (("Observation", "observation"),
                                  ("IITM_WRF_CHEM_2km", "wrf_chem_2km"),
                                  ("IITM_WRF_CHEM_10km", "wrf_chem_10km"))],
}
AQI_SPEC = {
    "dataset": "hourly_aqi", "file": "hourly_aqi.csv",
    "series": [(chart, label, f"aqi_{pol}_{col}")
               for chart, pol in (("aqi25", "pm25"), ("aqi10", "pm10"))
               for label, col in (("Observed AQI", "observed"),
                                  ("IITM_WRF_CHEM_2km", "wrf_chem_2km"),
                                  ("IITM_WRF_CHEM_10km", "wrf_chem_10km"),
                                  ("SAFAR/SAMEER AQI", "safar_sameer"))]
              + [("aqiCombined", "SAFAR/SAMEER AQI", "aqi_combined_safar_sameer")],
}


def value_cols(spec):
    return [c for _, _, c in spec["series"]]


def table_cols(spec):
    return ["datetime"] + value_cols(spec) + ["first_scraped_at", "updated_at"]


HOURLY_FILE = PM_SPEC["file"]
AQI_FILE = AQI_SPEC["file"]
VALUE_COLS = value_cols(PM_SPEC)
HOURLY_COLS = table_cols(PM_SPEC)
AQI_COLS = table_cols(AQI_SPEC)
RTSA_COLS = ["date", "source_name", "share_pct", "sd_pct", "day_total_as_reported",
             "first_scraped_at", "updated_at"]
RTSA_SUB_COLS = ["date", "component", "share_pct", "sd_pct", "first_scraped_at", "updated_at"]
REVISION_COLS = ["detected_at", "dataset", "key", "field", "old_value", "new_value"]
LOG_COLS = ["run_at", "dataset", "status", "latest_key", "rows_added", "values_filled",
            "values_revised", "rows_removed", "message"]

SUM_TOLERANCE = 1.0


def num(v):
    return "" if v is None else fmt(v)


def same(old, new):
    """Compare a saved CSV cell with a new value ('' means empty)."""
    if old == "" or new == "":
        return old == new
    return not changed(old, new)


def save_raw(data_dir, prefix, now, text, ext):
    raw = os.path.join(data_dir, RAW_DIR)
    os.makedirs(raw, exist_ok=True)
    name = f"{prefix}_{now.strftime('%Y-%m-%d_%H%M')}.{ext}.gz"
    with gzip.open(os.path.join(raw, name), "wt", encoding="utf-8") as f:
        f.write(text)


# =================================================================== hourly
def parse_hourly(html, spec=PM_SPEC):
    m = re.search(r"\b(?:const|let|var)\s+payload\s*=\s*", html)
    if not m:
        raise ScrapeError("Hourly data object `payload` not found (page layout may have changed)")
    try:
        payload, _ = json.JSONDecoder().raw_decode(html, m.end())
    except json.JSONDecodeError as e:
        raise ScrapeError(f"Hourly data object could not be parsed: {e}")
    labels = payload.get("labels") or []
    charts = payload.get("charts") or {}
    if not labels:
        raise ScrapeError("Hourly data has no time labels")
    times = []
    for l in labels:
        try:
            times.append(datetime.strptime(str(l)[:19], "%Y-%m-%d %H:%M:%S"))
        except ValueError:
            raise ScrapeError(f"Unexpected time label: {l!r}")

    cols = {}
    for key, label, col in spec["series"]:
        if key not in charts:
            raise ScrapeError(f"Chart '{key}' missing from hourly data")
        found = {ds.get("label"): ds.get("data") for ds in charts[key]}
        data = found.get(label)
        if data is None:
            raise ScrapeError(f"Series '{label}' missing from chart '{key}'")
        if len(data) != len(labels):
            raise ScrapeError(f"Chart '{key}' series '{label}' has {len(data)} values "
                              f"for {len(labels)} hours")
        cols[col] = data
    if all(v is None for c in cols.values() for v in c):
        raise ScrapeError("Hourly data has no values at all")

    names = value_cols(spec)
    return [(t, {c: cols[c][i] for c in names}) for i, t in enumerate(times)]


def update_hourly(data_dir, hours, cutoff, stamp, spec=PM_SPEC):
    path = os.path.join(data_dir, spec["file"])
    rows = {r["datetime"]: r for r in read_csv(path)}
    added = filled = revised = 0
    revisions = []
    for t, vals in hours:
        if t > cutoff:
            continue  # future hour: model forecast only, collect it once it has passed
        key = t.strftime("%Y-%m-%d %H:%M")
        if key not in rows:
            if all(v is None for v in vals.values()):
                continue
            rows[key] = {"datetime": key, **{c: num(v) for c, v in vals.items()},
                         "first_scraped_at": stamp, "updated_at": stamp}
            added += 1
            continue
        row, touched = rows[key], False
        for c, v in vals.items():
            if v is None:
                continue  # never erase a saved value
            new = num(v)
            if row[c] == "":
                row[c] = new
                filled += 1
                touched = True
            elif not same(row[c], new):
                revisions.append({"detected_at": stamp, "dataset": spec["dataset"], "key": key,
                                  "field": c, "old_value": row[c], "new_value": new})
                row[c] = new
                revised += 1
                touched = True
        if touched:
            row["updated_at"] = stamp
    if added or filled or revised or not os.path.exists(path):
        write_csv(path, table_cols(spec), [rows[k] for k in sorted(rows)])
    latest = max(rows) if rows else ""
    return {"rows_added": added, "values_filled": filled, "values_revised": revised,
            "rows_removed": 0, "latest_key": latest}, revisions


# ===================================================================== rtsa
def parse_rtsa(text):
    try:
        feed = json.loads(text)
    except json.JSONDecodeError as e:
        raise ScrapeError(f"RTSA feed is not valid JSON: {e}")
    dates = feed.get("dates") if isinstance(feed, dict) else None
    if not dates:
        raise ScrapeError("RTSA feed has no dates")
    out = []
    for d in dates:
        key = str(d.get("key", ""))
        try:
            date.fromisoformat(key)
        except ValueError:
            raise ScrapeError(f"RTSA date has unexpected format: {key!r}")
        items = [i for i in d.get("items") or [] if i.get("y") is not None]
        if not items:
            raise ScrapeError(f"RTSA date {key} has no sources")
        names = [i["name"] for i in items]
        if len(set(names)) != len(names):
            raise ScrapeError(f"RTSA date {key} lists a source twice")
        total = sum(float(i["y"]) for i in items)
        if abs(total - 100) > SUM_TOLERANCE:
            raise ScrapeError(f"RTSA shares for {key} add up to {total:.2f}%, not 100%")
        subs = [s for s in d.get("sub") or [] if s.get("y") is not None]
        out.append({"date": key, "total": d.get("total"),
                    "items": [(i["name"], i["y"], i.get("sd")) for i in items],
                    "sub": [(s["name"], s["y"], s.get("sd")) for s in subs]})
    if len({d["date"] for d in out}) != len(out):
        raise ScrapeError("RTSA feed lists a date twice")
    return out


def _sync_table(path, cols, name_col, feed_rows, stamp, dataset, extra=None):
    """Sync one long table keyed by (date, name). feed_rows: {date: [(name, y, sd, extra...)]}.
    Dates in the feed are made to match it exactly; other saved dates are kept."""
    saved = read_csv(path)
    by_date = {}
    for r in saved:
        by_date.setdefault(r["date"], []).append(r)
    added = revised = removed = 0
    revisions = []
    for d, entries in feed_rows.items():
        old = {r[name_col]: r for r in by_date.get(d, [])}
        new_list = []
        for name, y, sd, total in entries:
            vals = {"share_pct": num(y), "sd_pct": num(sd)}
            if extra:
                vals[extra] = num(total)
            if name not in old:
                new_list.append({"date": d, name_col: name, **vals,
                                 "first_scraped_at": stamp, "updated_at": stamp})
                added += 1
                continue
            row, touched = dict(old[name]), False
            for f, v in vals.items():
                if not same(row[f], v):
                    revisions.append({"detected_at": stamp, "dataset": dataset,
                                      "key": d, "field": f"{name} | {f}",
                                      "old_value": row[f], "new_value": v})
                    row[f] = v
                    touched = True
            if touched:
                row["updated_at"] = stamp
                revised += 1
            new_list.append(row)
        listed = {e[0] for e in entries}
        for name, row in old.items():
            if name not in listed:
                revisions.append({"detected_at": stamp, "dataset": dataset, "key": d,
                                  "field": f"{name} | share_pct",
                                  "old_value": row["share_pct"], "new_value": "removed"})
                removed += 1
        by_date[d] = new_list
    if added or revised or removed or not os.path.exists(path):
        write_csv(path, cols, [r for d in sorted(by_date) for r in by_date[d]])
    return added, revised, removed, revisions


def update_rtsa(data_dir, feed, stamp):
    main = {d["date"]: [(n, y, sd, d["total"]) for n, y, sd in d["items"]] for d in feed}
    sub = {d["date"]: [(n, y, sd, None) for n, y, sd in d["sub"]] for d in feed if d["sub"]}
    a1, r1, x1, rev1 = _sync_table(os.path.join(data_dir, RTSA_FILE), RTSA_COLS, "source_name",
                                   main, stamp, "rtsa_source_share", extra="day_total_as_reported")
    a2, r2, x2, rev2 = _sync_table(os.path.join(data_dir, RTSA_SUB_FILE), RTSA_SUB_COLS,
                                   "component", sub, stamp, "rtsa_secondary_inorganic")
    return {"rows_added": a1 + a2, "values_filled": 0, "values_revised": r1 + r2,
            "rows_removed": x1 + x2, "latest_key": max(main)}, rev1 + rev2


# ===================================================================== main
def run(dataset, data_dir=DATA_DIR, text=None, now=None):
    os.makedirs(data_dir, exist_ok=True)
    now = now or datetime.now(IST)
    stamp = now.strftime("%Y-%m-%d %H:%M IST")
    log = {c: "" for c in LOG_COLS}
    log.update({"run_at": stamp, "dataset": dataset})
    try:
        if dataset in ("hourly", "aqi"):
            spec = PM_SPEC if dataset == "hourly" else AQI_SPEC
            text = text if text is not None else fetch_html(ANALYSIS_URL)
            cutoff = now.astimezone(timezone.utc).replace(tzinfo=None)
            counts, revisions = update_hourly(data_dir, parse_hourly(text, spec), cutoff,
                                              stamp, spec)
            raw_prefix, raw_ext = f"{dataset}_page", "html"
        elif dataset == "rtsa":
            text = text if text is not None else fetch_html(RTSA_URL)
            counts, revisions = update_rtsa(data_dir, parse_rtsa(text), stamp)
            raw_prefix, raw_ext = "rtsa", "json"
        else:
            raise ScrapeError(f"Unknown dataset {dataset!r}")
        if revisions:
            append_csv(os.path.join(data_dir, revisions_file(dataset)), REVISION_COLS, revisions)
        changed_any = any(counts[k] for k in ("rows_added", "values_filled",
                                              "values_revised", "rows_removed"))
        if changed_any:
            save_raw(data_dir, raw_prefix, now, text, raw_ext)
        log.update(counts)
        log.update({"status": "ok", "message": "new data" if changed_any else "no change"})
        ok = True
    except Exception as e:
        log.update({"status": "error", "message": f"{type(e).__name__}: {e}"})
        ok = False
    append_csv(os.path.join(data_dir, log_file(dataset)), LOG_COLS, [log])
    print(json.dumps(log, indent=2))
    return ok


def main():
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("dataset", choices=["hourly", "aqi", "rtsa"])
    ap.add_argument("--data-dir", default=DATA_DIR)
    ap.add_argument("--input-file", help="parse a saved page or feed instead of downloading (testing)")
    ap.add_argument("--now", help="pretend run time in IST, e.g. '2026-12-12 09:00' (testing)")
    a = ap.parse_args()
    text = open(a.input_file, encoding="utf-8").read() if a.input_file else None
    now = datetime.strptime(a.now, "%Y-%m-%d %H:%M").replace(tzinfo=IST) if a.now else None
    sys.exit(0 if run(a.dataset, a.data_dir, text, now) else 1)


if __name__ == "__main__":
    main()
