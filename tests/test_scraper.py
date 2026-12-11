"""Tests for the update rules, using a saved copy of the page from 11 Dec 2026.
Run with:  python -m unittest discover -s tests -v
"""
import csv
import json
import os
import re
import sys
import tempfile
import unittest
from datetime import datetime

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))
import scraper  # noqa: E402

FIXTURE = open(os.path.join(HERE, "fixture_2026-12-11.html"), encoding="utf-8").read()


def at(s):
    return datetime.strptime(s, "%Y-%m-%d %H:%M").replace(tzinfo=scraper.IST)


def rows(d, name):
    with open(os.path.join(d, name), newline="", encoding="utf-8") as f:
        return list(csv.DictReader(f))


def replace_var(html, name, value):
    return re.sub(r"(\bvar\s+" + name + r"\s*=\s*)\[.*?\]\s*;",
                  lambda m: m.group(1) + json.dumps(value) + ";", html, flags=re.S)


def next_day_page():
    """Page as it might look on 12 Dec: forecast for 11-14 Dec, new numbers,
    stubble series gains 11 Dec and the site revises 10 Dec."""
    src = json.loads(re.search(r"var SRC\s*=\s*(\[.*?\]);", FIXTURE, re.S).group(1))
    for k, s in enumerate(src):
        old = s["data"]
        # shift by one day; new day 14 Dec copies 13 Dec; perturb then renormalise
        s["data"] = [v * (1 + 0.01 * ((k % 5) - 2)) for v in old[1:] + old[-1:]]
    for j in range(4):
        tot = sum(s["data"][j] for s in src)
        for s in src:
            s["data"][j] = s["data"][j] * 100 / tot
    html = replace_var(FIXTURE, "SRC", src)
    html = replace_var(html, "SRC_DATES", ["2026-12-11", "2026-12-12", "2026-12-13", "2026-12-14"])
    bb_d = json.loads(re.search(r"var BB_DATES\s*=\s*(\[.*?\]);", FIXTURE, re.S).group(1))
    bb_v = json.loads(re.search(r"var BB_VALS\s*=\s*(\[.*?\]);", FIXTURE, re.S).group(1))
    bb_v[-1] = 0.25          # revise 10 Dec
    html = replace_var(html, "BB_DATES", bb_d + ["2026-12-11 12:00:00"])
    html = replace_var(html, "BB_VALS", bb_v + [0.2])
    return html, src


class UpdateRules(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.d = self.tmp.name

    def tearDown(self):
        self.tmp.cleanup()

    def test_parse_fixture(self):
        p = scraper.parse(FIXTURE)
        self.assertEqual(len(p["stubble"]), 57)
        self.assertEqual(p["src_dates"], ["2026-12-10", "2026-12-11", "2026-12-12", "2026-12-13"])
        self.assertEqual(len(p["source_order"]), 29)
        self.assertEqual(len(p["forecast"]), 116)

    def test_first_run_saves_every_date(self):
        self.assertTrue(scraper.run(self.d, FIXTURE, at("2026-12-11 09:00")))
        self.assertEqual(len(rows(self.d, scraper.STUBBLE_FILE)), 57)
        fc = rows(self.d, scraper.FORECAST_FILE)
        self.assertEqual(len(fc), 116)
        self.assertEqual(sorted({r["target_date"] for r in fc}),
                         ["2026-12-10", "2026-12-11", "2026-12-12", "2026-12-13"])

    def test_same_page_again_changes_nothing(self):
        scraper.run(self.d, FIXTURE, at("2026-12-11 09:00"))
        before = rows(self.d, scraper.FORECAST_FILE)
        scraper.run(self.d, FIXTURE, at("2026-12-11 19:00"))
        self.assertEqual(before, rows(self.d, scraper.FORECAST_FILE))
        log = rows(self.d, scraper.LOG_FILE)
        self.assertEqual(log[-1]["message"], "no change")
        self.assertFalse(os.path.exists(os.path.join(self.d, scraper.REVISIONS_FILE)))
        self.assertEqual(len(os.listdir(os.path.join(self.d, scraper.RAW_DIR))), 1)

    def test_next_day_only_future_dates_change(self):
        scraper.run(self.d, FIXTURE, at("2026-12-11 09:00"))
        first = {(r["target_date"], r["source_name"]): r for r in rows(self.d, scraper.FORECAST_FILE)}
        html, src = next_day_page()
        self.assertTrue(scraper.run(self.d, html, at("2026-12-12 09:00")))
        fc = {(r["target_date"], r["source_name"]): r for r in rows(self.d, scraper.FORECAST_FILE)}

        # 10, 11 and 12 Dec (run date) unchanged although the page now shows new numbers
        for day in ["2026-12-10", "2026-12-11", "2026-12-12"]:
            for name in [s["name"] for s in src]:
                self.assertEqual(fc[(day, name)], first[(day, name)], (day, name))
        # 13 Dec overwritten with the new page's numbers, 14 Dec added
        for k, s in enumerate(src):
            self.assertAlmostEqual(float(fc[("2026-12-13", s["name"])]["contribution_pct"]), s["data"][2])
            self.assertEqual(fc[("2026-12-13", s["name"])]["forecast_start_date"], "2026-12-11")
            self.assertAlmostEqual(float(fc[("2026-12-14", s["name"])]["contribution_pct"]), s["data"][3])
        self.assertEqual(len(fc), 29 * 5)

        rev = rows(self.d, scraper.REVISIONS_FILE)
        fc_rev = [r for r in rev if r["dataset"] == "source_contribution_forecast"]
        self.assertTrue(fc_rev)
        self.assertEqual({r["date"] for r in fc_rev}, {"2026-12-13"})
        st_rev = [r for r in rev if r["dataset"] == "stubble_burning_daily"]
        self.assertEqual([(r["date"], r["old_value"], r["new_value"]) for r in st_rev],
                         [("2026-12-10", "0.24196", "0.25")])

        st = {r["date"]: r for r in rows(self.d, scraper.STUBBLE_FILE)}
        self.assertEqual(st["2026-12-11"]["stubble_burning_pct"], "0.2")
        self.assertEqual(st["2026-12-10"]["stubble_burning_pct"], "0.25")
        log = rows(self.d, scraper.LOG_FILE)[-1]
        self.assertEqual((log["stubble_added"], log["stubble_revised"],
                          log["forecast_added"], log["forecast_updated"]),
                         ("1", "1", "29", str(len(fc_rev))))

    def test_bad_page_logs_error_and_keeps_data(self):
        scraper.run(self.d, FIXTURE, at("2026-12-11 09:00"))
        before = rows(self.d, scraper.FORECAST_FILE)
        broken = FIXTURE.replace('"data":[1.2796249999999998', '"data":[51.2796249999999998')
        self.assertFalse(scraper.run(self.d, broken, at("2026-12-12 09:00")))
        self.assertEqual(before, rows(self.d, scraper.FORECAST_FILE))
        log = rows(self.d, scraper.LOG_FILE)[-1]
        self.assertEqual(log["status"], "error")
        self.assertIn("adds up to", log["message"])

    def test_missing_variable_is_an_error(self):
        self.assertFalse(scraper.run(self.d, "<html>maintenance</html>", at("2026-12-11 09:00")))
        self.assertIn("not found", rows(self.d, scraper.LOG_FILE)[-1]["message"])


if __name__ == "__main__":
    unittest.main()
