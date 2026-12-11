"""Tests for analysis_scraper.py, using samples of the page and feed from 11 Dec 2026.
Run with:  python -m unittest discover -s tests -v
"""
import copy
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
import analysis_scraper as A  # noqa: E402

PAGE = open(os.path.join(HERE, "fixture_analysis_2026-12-11.html"), encoding="utf-8").read()
FEED = open(os.path.join(HERE, "fixture_rtsa_2026-12-11.json"), encoding="utf-8").read()


def at(s):
    return datetime.strptime(s, "%Y-%m-%d %H:%M").replace(tzinfo=A.IST)


def rows(d, name):
    p = os.path.join(d, name)
    if not os.path.exists(p):
        return []
    with open(p, newline="", encoding="utf-8") as f:
        return list(csv.DictReader(f))


def payload_of(html):
    m = re.search(r"const payload\s*=\s*", html)
    obj, end = json.JSONDecoder().raw_decode(html, m.end())
    return obj, m.end(), end


def with_payload(html, obj):
    _, s, e = payload_of(html)
    return html[:s] + json.dumps(obj) + html[e:]


def series(obj, chart, label):
    return next(ds for ds in obj["charts"][chart] if ds["label"] == label)["data"]


class Hourly(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.d = self.tmp.name

    def tearDown(self):
        self.tmp.cleanup()

    def test_parse(self):
        hours = A.parse_hourly(PAGE)
        self.assertEqual(len(hours), 11)
        t, v = hours[0]
        self.assertEqual(t, datetime(2026, 10, 11, 15))
        self.assertEqual(v["pm25_observation"], 50.72)
        self.assertEqual(v["pm10_wrf_chem_10km"], 303.26)

    def test_first_run_saves_hours_up_to_run_time(self):
        # 14:40 IST = 09:10 UTC, so 10:00 and the 14 Dec forecast hours are left out
        self.assertTrue(A.run("hourly", self.d, PAGE, at("2026-12-11 14:40")))
        r = rows(self.d, A.HOURLY_FILE)
        self.assertEqual([x["datetime"] for x in r],
                         ["2026-10-11 15:00", "2026-10-11 16:00", "2026-10-11 17:00",
                          "2026-10-11 18:00", "2026-12-11 06:00", "2026-12-11 07:00",
                          "2026-12-11 08:00", "2026-12-11 09:00"])
        self.assertEqual(r[1]["pm25_observation"], "")       # null on the site
        self.assertEqual(r[7]["pm25_wrf_chem_2km"], "89.17")
        self.assertEqual(list(r[0].keys()), A.HOURLY_COLS)

    def test_next_run_fills_revises_and_never_erases(self):
        A.run("hourly", self.d, PAGE, at("2026-12-11 14:40"))
        obj, _, _ = payload_of(PAGE)
        obj = copy.deepcopy(obj)
        series(obj, "pm25", "Observation")[7] = 190.0         # 09:00 obs arrives late -> fill
        series(obj, "pm25", "IITM_WRF_CHEM_2km")[4] = 70.0    # 06:00 model value changed -> revise
        series(obj, "pm10", "Observation")[0] = None          # site drops a value -> keep saved
        page2 = with_payload(PAGE, obj)
        self.assertTrue(A.run("hourly", self.d, page2, at("2027-01-01 09:20")))
        r = {x["datetime"]: x for x in rows(self.d, A.HOURLY_FILE)}
        self.assertEqual(r["2026-12-11 09:00"]["pm25_observation"], "190.0")
        self.assertEqual(r["2026-12-11 06:00"]["pm25_wrf_chem_2km"], "70.0")
        self.assertEqual(r["2026-10-11 15:00"]["pm10_observation"], "133.28")
        self.assertIn("2026-12-11 10:00", r)                  # passed hour now added
        self.assertNotIn("2026-12-14 15:00", r)               # all empty, skipped
        rev = rows(self.d, A.revisions_file("hourly"))
        self.assertEqual([(x["key"], x["field"], x["old_value"], x["new_value"]) for x in rev],
                         [("2026-12-11 06:00", "pm25_wrf_chem_2km", "66.83", "70.0")])
        log = rows(self.d, A.log_file("hourly"))[-1]
        self.assertEqual((log["rows_added"], log["values_filled"], log["values_revised"]),
                         ("1", "1", "1"))

    def test_same_page_again_changes_nothing(self):
        A.run("hourly", self.d, PAGE, at("2026-12-11 14:40"))
        before = rows(self.d, A.HOURLY_FILE)
        A.run("hourly", self.d, PAGE, at("2026-12-11 14:45"))
        self.assertEqual(before, rows(self.d, A.HOURLY_FILE))
        self.assertEqual(rows(self.d, A.log_file("hourly"))[-1]["message"], "no change")

    def test_hours_outside_window_are_kept(self):
        A.run("hourly", self.d, PAGE, at("2026-12-11 14:40"))
        obj, _, _ = payload_of(PAGE)
        obj = copy.deepcopy(obj)
        keep = list(range(4, 11))
        obj["labels"] = [obj["labels"][i] for i in keep]
        for ch in obj["charts"].values():
            for ds in ch:
                ds["data"] = [ds["data"][i] for i in keep]
        A.run("hourly", self.d, with_payload(PAGE, obj), at("2026-12-11 14:50"))
        self.assertIn("2026-10-11 15:00", {x["datetime"] for x in rows(self.d, A.HOURLY_FILE)})

    def test_missing_series_is_an_error(self):
        broken = PAGE.replace('"label":"IITM_WRF_CHEM_10km","data":[124.33', '"label":"X","data":[124.33')
        self.assertFalse(A.run("hourly", self.d, broken, at("2026-12-11 14:40")))
        self.assertIn("IITM_WRF_CHEM_10km", rows(self.d, A.log_file("hourly"))[-1]["message"])
        self.assertEqual(rows(self.d, A.HOURLY_FILE), [])

    def test_no_payload_is_an_error(self):
        self.assertFalse(A.run("hourly", self.d, "<html>maintenance</html>", at("2026-12-11 14:40")))
        self.assertIn("not found", rows(self.d, A.log_file("hourly"))[-1]["message"])


class Rtsa(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.d = self.tmp.name

    def tearDown(self):
        self.tmp.cleanup()

    def test_first_run_saves_all_dates(self):
        self.assertTrue(A.run("rtsa", self.d, FEED, at("2026-12-11 09:10")))
        main = rows(self.d, A.RTSA_FILE)
        self.assertEqual(len(main), 12 + 11 + 8 + 8)
        self.assertEqual(sorted({r["date"] for r in main}),
                         ["2026-10-13", "2026-11-05", "2026-12-09", "2026-12-10"])
        v = next(r for r in main if r["date"] == "2026-12-10" and r["source_name"] == "Vehicles")
        self.assertEqual((v["share_pct"], v["sd_pct"], v["day_total_as_reported"]),
                         ("24.76", "15.76", "123.6"))
        old = next(r for r in main if r["date"] == "2026-10-13" and r["source_name"] == "Vehicles")
        self.assertEqual(old["sd_pct"], "")
        sub = rows(self.d, A.RTSA_SUB_FILE)
        self.assertEqual(len(sub), 9)                          # 13 Oct has no components
        self.assertEqual({r["component"] for r in sub}, {"Sulphate", "Nitrate", "Ammonia"})
        for d in ["2026-11-05", "2026-12-09", "2026-12-10"]:
            si = next(r for r in main if r["date"] == d and r["source_name"] == "Secondary Inorganic")
            total = sum(float(r["share_pct"]) for r in sub if r["date"] == d)
            self.assertAlmostEqual(total, float(si["share_pct"]), places=2)

    def test_next_day_adds_revises_and_removes(self):
        A.run("rtsa", self.d, FEED, at("2026-12-11 09:10"))
        feed = json.loads(FEED)
        new_day = copy.deepcopy(feed["dates"][-1])
        new_day["key"] = "2026-12-11"
        feed["dates"].append(new_day)
        d10 = feed["dates"][3]["items"]
        d10[0]["y"] = 25.0          # Vehicles 24.76 -> 25.0
        d10[1]["y"] = 1.55          # Industrial 1.79 -> 1.55 (keeps the 100 % total)
        d9 = feed["dates"][2]["items"]
        d9[0]["y"] = 19.61          # Vehicles absorbs Industrial
        del d9[1]                   # Industrial no longer listed for 9 Dec
        self.assertTrue(A.run("rtsa", self.d, json.dumps(feed), at("2026-12-12 09:10")))
        main = rows(self.d, A.RTSA_FILE)
        self.assertEqual(len(main), 39 + 8 - 1)
        self.assertFalse(any(r["date"] == "2026-12-09" and r["source_name"] == "Industrial" for r in main))
        rev = rows(self.d, A.revisions_file("rtsa"))
        self.assertEqual(sorted((r["key"], r["field"], r["old_value"], r["new_value"]) for r in rev),
                         [("2026-12-09", "Industrial | share_pct", "0.79", "removed"),
                          ("2026-12-09", "Vehicles | share_pct", "18.82", "19.61"),
                          ("2026-12-10", "Industrial | share_pct", "1.79", "1.55"),
                          ("2026-12-10", "Vehicles | share_pct", "24.76", "25.0")])
        log = rows(self.d, A.log_file("rtsa"))[-1]
        self.assertEqual((log["rows_added"], log["values_revised"], log["rows_removed"], log["latest_key"]),
                         ("11", "3", "1", "2026-12-11"))
        # untouched rows keep their original timestamps
        v13 = next(r for r in main if r["date"] == "2026-10-13" and r["source_name"] == "Vehicles")
        self.assertEqual(v13["updated_at"], "2026-12-11 09:10 IST")

    def test_same_feed_again_changes_nothing(self):
        A.run("rtsa", self.d, FEED, at("2026-12-11 09:10"))
        before = rows(self.d, A.RTSA_FILE)
        A.run("rtsa", self.d, FEED, at("2026-12-12 09:10"))
        self.assertEqual(before, rows(self.d, A.RTSA_FILE))
        self.assertEqual(rows(self.d, A.log_file("rtsa"))[-1]["message"], "no change")
        self.assertEqual(len(os.listdir(os.path.join(self.d, A.RAW_DIR))), 1)

    def test_shares_not_adding_to_100_is_an_error(self):
        A.run("rtsa", self.d, FEED, at("2026-12-11 09:10"))
        before = rows(self.d, A.RTSA_FILE)
        broken = FEED.replace('"y":24.76', '"y":54.76')
        self.assertFalse(A.run("rtsa", self.d, broken, at("2026-12-12 09:10")))
        self.assertEqual(before, rows(self.d, A.RTSA_FILE))
        self.assertIn("add up to", rows(self.d, A.log_file("rtsa"))[-1]["message"])

    def test_not_json_is_an_error(self):
        self.assertFalse(A.run("rtsa", self.d, "<html>error</html>", at("2026-12-11 09:10")))
        self.assertIn("not valid JSON", rows(self.d, A.log_file("rtsa"))[-1]["message"])


if __name__ == "__main__":
    unittest.main()


AQI_PAGE = open(os.path.join(HERE, "fixture_analysis_aqi_2026-12-11.html"), encoding="utf-8").read()


class HourlyAqi(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.d = self.tmp.name

    def tearDown(self):
        self.tmp.cleanup()

    def test_columns(self):
        self.assertEqual(A.AQI_COLS, [
            "datetime",
            "aqi_pm25_observed", "aqi_pm25_wrf_chem_2km", "aqi_pm25_wrf_chem_10km", "aqi_pm25_safar_sameer",
            "aqi_pm10_observed", "aqi_pm10_wrf_chem_2km", "aqi_pm10_wrf_chem_10km", "aqi_pm10_safar_sameer",
            "aqi_combined_safar_sameer", "first_scraped_at", "updated_at"])

    def test_parse_values(self):
        hours = dict(A.parse_hourly(AQI_PAGE, A.AQI_SPEC))
        h = hours[datetime(2026, 12, 7, 11)]
        self.assertEqual(h["aqi_combined_safar_sameer"], 232.40678)   # site: 232.4 at 07 Dec 11:00
        self.assertEqual(h["aqi_pm25_safar_sameer"], 236.19298)
        self.assertEqual(h["aqi_pm10_safar_sameer"], 166.7193)
        h = hours[datetime(2026, 12, 10, 20)]
        self.assertEqual(h["aqi_pm25_observed"], 305.90258)           # site: 305.9 at 10 Dec 20:00
        self.assertEqual(h["aqi_pm10_observed"], 195.7617)            # site: 195.8 at 10 Dec 20:00

    def test_first_run(self):
        # 15:00 IST = 09:30 UTC: 10:00 and 14 Dec are left out
        self.assertTrue(A.run("aqi", self.d, AQI_PAGE, at("2026-12-11 15:00")))
        r = rows(self.d, A.AQI_FILE)
        self.assertEqual(len(r), 8)
        self.assertEqual(r[-1]["datetime"], "2026-12-11 09:00")
        self.assertEqual(r[0]["aqi_pm25_observed"], "")
        self.assertEqual(r[0]["aqi_pm25_wrf_chem_2km"], "165.934")
        self.assertEqual(list(r[0].keys()), A.AQI_COLS)
        self.assertEqual(rows(self.d, A.log_file("aqi"))[-1]["rows_added"], "8")
        # the PM table is not touched by the AQI run
        self.assertEqual(rows(self.d, A.HOURLY_FILE), [])

    def test_late_value_fills_and_change_is_logged(self):
        A.run("aqi", self.d, AQI_PAGE, at("2026-12-11 15:00"))
        obj, _, _ = payload_of(AQI_PAGE)
        obj = copy.deepcopy(obj)
        series(obj, "aqi25", "Observed AQI")[6] = 310.0       # 10 Dec 21:00 arrives late
        series(obj, "aqiCombined", "SAFAR/SAMEER AQI")[3] = 240.0
        A.run("aqi", self.d, with_payload(AQI_PAGE, obj), at("2027-01-01 09:20"))
        r = {x["datetime"]: x for x in rows(self.d, A.AQI_FILE)}
        self.assertEqual(r["2026-12-10 21:00"]["aqi_pm25_observed"], "310.0")
        self.assertEqual(r["2026-12-07 11:00"]["aqi_combined_safar_sameer"], "240.0")
        self.assertIn("2026-12-14 17:00", r)                  # passed hour with a value now added
        rev = rows(self.d, A.revisions_file("aqi"))
        self.assertEqual([(x["dataset"], x["key"], x["field"], x["old_value"], x["new_value"]) for x in rev],
                         [("hourly_aqi", "2026-12-07 11:00", "aqi_combined_safar_sameer", "232.40678", "240.0")])

    def test_missing_combined_chart_is_an_error(self):
        broken = AQI_PAGE.replace('"aqiCombined"', '"aqiOther"')
        self.assertFalse(A.run("aqi", self.d, broken, at("2026-12-11 15:00")))
        self.assertIn("aqiCombined", rows(self.d, A.log_file("aqi"))[-1]["message"])
        self.assertEqual(rows(self.d, A.AQI_FILE), [])
