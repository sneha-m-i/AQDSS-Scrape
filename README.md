# AQDSS-Scrape

Scrapers for **AIRWISE-Delhi**, the air quality warning and decision support system run by IITM Pune. GitHub Actions runs them on a schedule and commits new data to `data/`.

| Page | Data | Script | Schedule (IST) | Saved in |
|---|---|---|---|---|
| [DSS](https://ews.tropmet.res.in/dss/index.php) | Stubble burning share and 4-day source contribution forecast | `scraper.py` | Daily, 9:00 am and 7:00 pm | `data/` |
| [Analysis](https://ews.tropmet.res.in/analysis.php), SA tab | Real-time Source Apportionment of PM2.5 (RTSA) | `analysis_scraper.py rtsa` | Daily, 9:10 am | `data/analysis/` |
| [Analysis](https://ews.tropmet.res.in/analysis.php), Hourly verification tab | Hourly PM2.5 and PM10: Observation, IITM WRF-Chem 2 km, IITM WRF-Chem 10 km | `analysis_scraper.py hourly` | Monthly, 1st at 9:20 am | `data/analysis/` |
| [Analysis](https://ews.tropmet.res.in/analysis.php), AQI tab | Hourly AQI for PM2.5 and PM10 (Observed, IITM WRF-Chem 2 km and 10 km, SAFAR/SAMEER) and Combined Delhi AQI | `analysis_scraper.py aqi` | Monthly, with hourly PM | `data/analysis/` |

GitHub may start scheduled runs a few minutes late.

# 1. DSS page

## What is collected

The DSS page puts its chart data directly in the HTML. The scraper reads two series from it:

| Series on the site | Saved as |
|---|---|
| Daily mean contribution of stubble burning to Delhi PM2.5 (%) | `data/stubble_burning_daily.csv` |
| Daily mean share of Delhi PM2.5 from local and non-local sources, 4-day forecast (%) | `data/source_contribution_forecast.csv` |

## Update rules

**Stubble burning series**
- New dates are added.
- If the site changes a value already saved, the new value replaces it and the old value goes to `revisions_log.csv`.

**Source contribution forecast**
- Each run writes only the forecast dates **after** the run date (IST).
- If a date is already saved, its rows are overwritten with the newest numbers, and the old numbers go to `revisions_log.csv`.
- The run date and earlier dates are left unchanged. Each day keeps the last forecast made before that day began.
- Exception: the first run saved every date on the page (10 to 13 Dec 2026).

| Run date | Dates on the page | Dates written |
|---|---|---|
| 11 Dec | 10 to 13 | all (first run) |
| 12 Dec | e.g. 11 to 14 | 13, 14 |
| 13 Dec | e.g. 12 to 16 | 14, 15, 16 |

## Files in `data/`

### `stubble_burning_daily.csv`, one row per date
| Column | Description |
|---|---|
| `date` | Date (YYYY-MM-DD) |
| `stubble_burning_pct` | Stubble burning share of Delhi PM2.5, % |
| `first_scraped_at` | When the date was first saved (IST) |
| `updated_at` | When the value last changed (IST) |

### `source_contribution_forecast.csv`, 29 rows per date
| Column | Description |
|---|---|
| `target_date` | Date the forecast is for |
| `source_name` | One of 29 sources (8 Delhi sectors, 19 districts, Stubble Burning, Others) |
| `source_group` | `Delhi sectors`, `Districts` or `Other`, as labelled on the site |
| `contribution_pct` | Share of Delhi PM2.5, %. The 29 values for one date add up to 100 |
| `forecast_start_date` | First date shown on the page when this value was saved |
| `updated_at` | When this value was saved (IST) |

### `revisions_log.csv`
Every value that was overwritten: `detected_at`, `dataset`, `date`, `source_name`, `old_value`, `new_value`, `old_forecast_start_date`, `new_forecast_start_date`.

### `scrape_log.csv`
One row per run: `run_at`, `status` (`ok` or `error`), `stubble_latest_date`, `forecast_dates`, counts of rows added, revised or updated, and `message`.

### `raw_html/`
A gzipped copy of the page saved each time new data appears, so the CSVs can be checked against the source.

## Checks before saving
The run stops, keeps the existing data and logs an `error` if:
- the page cannot be downloaded after 3 tries
- any of the four data variables is missing or cannot be read
- the number of dates and values do not match
- any forecast day does not add up to 100% (±1)

A failed run shows as failed in the Actions tab, and GitHub emails the account that owns the workflow.

## Notes
- Values are copied as published. Source shares use a 2021 emissions inventory, and the stubble burning estimate depends on VIIRS fire counts from the previous evening, as the site notes. See the DSS page for its methods and disclaimers.
- On the site, the stubble burning series has no data for 12 to 22 Nov 2026.

# 2. Analysis page: RTSA (SA tab)

Real-time Source Apportionment of PM2.5 for Delhi, read from the feed behind the SA tab: <https://ews.tropmet.res.in/analysis.php?rtsa_json=1>. The site marks it *Experimental Mode, Preliminary results*.

## Update rules
- Every run reads every date the feed offers. The first run (11 Dec 2026) saved all 59 dates, 13 Oct to 10 Dec 2026.
- New dates are added.
- For a date already saved, any changed share, standard deviation or day total replaces the saved value. A source the site no longer lists for that date is removed. Every change goes to `revisions_log_rtsa.csv`.

## Files in `data/analysis/`

### `rtsa_source_share.csv`, one row per date and source
| Column | Description |
|---|---|
| `date` | Date (YYYY-MM-DD) |
| `source_name` | Source as named on the site |
| `share_pct` | Share of PM2.5, %. The shares for one date add up to 100 |
| `sd_pct` | Standard deviation of the share, % (blank where the site gives none; the site gives none before 5 Nov 2026) |
| `day_total_as_reported` | The feed's `total` for that date, repeated on each row. The site does not show or label it; values are consistent with daily PM2.5 in µg/m³, but this is not confirmed |
| `first_scraped_at`, `updated_at` | When the row was first saved and last changed (IST) |

The site lists only the sources found on each date, so the set of sources changes from day to day (8 to 12 per date). A source missing on a date is **not listed**, rather than zero. Some names also change over time; from 8 Dec 2026 the site reports a combined *Biomass burning (Stubble burning, Domestic solid biofuel/dunk-cake/wood)* in place of separate biomass categories.

### `rtsa_secondary_inorganic.csv`, one row per date and component
Breakdown of the *Secondary Inorganic* share into Sulphate, Nitrate and Ammonia (`date`, `component`, `share_pct`, `sd_pct`, `first_scraped_at`, `updated_at`). The three components add up to that date's Secondary Inorganic share, so do not add them to the source table. The site gives no breakdown for the earliest dates.

# 3. Analysis page: hourly PM2.5 and PM10

The *Hourly verification* tab of <https://ews.tropmet.res.in/analysis.php>. The page holds a rolling window of about two months (11 Oct to 14 Dec 2026 on 11 Dec), with model forecasts a few days ahead of the latest observation. A monthly run therefore leaves no gaps.

## Update rules
- Only hours up to the run time are saved. Later hours are model forecasts and are saved once they have passed. The site does not state a time zone, so the run time is compared in UTC, which can leave out up to 5.5 hours that the next run picks up.
- A value that appears for an empty cell fills it (for example, a late observation).
- A value that differs from the saved one replaces it, and the old value goes to `revisions_log_hourly.csv`.
- A value missing from the page never erases a saved one, and hours that drop out of the page's window stay in the file.
- Hours with no value at all are not saved.

### `hourly_pm.csv`, one row per hour
| Column | Description |
|---|---|
| `datetime` | Hour as labelled on the site (YYYY-MM-DD HH:MM). The site does not state the time zone |
| `pm25_observation`, `pm25_wrf_chem_2km`, `pm25_wrf_chem_10km` | PM2.5, µg/m³: observation, IITM WRF-Chem 2 km, IITM WRF-Chem 10 km |
| `pm10_observation`, `pm10_wrf_chem_2km`, `pm10_wrf_chem_10km` | PM10, µg/m³, same three series |
| `first_scraped_at`, `updated_at` | When the row was first saved and last changed (IST) |

Blank means the site had no value for that hour.

# 4. Analysis page: hourly AQI

The *AQI* tab of <https://ews.tropmet.res.in/analysis.php>. It is drawn from the same hourly data object and rolling window as section 3, and runs in the same monthly workflow, with the **same update rules**.

The tab has three charts: *AQI, PM2.5*, *AQI, PM10* and *Combined Delhi AQI*.

### `hourly_aqi.csv`, one row per hour
| Column | Description |
|---|---|
| `datetime` | Hour as labelled on the site (YYYY-MM-DD HH:MM). The site does not state the time zone |
| `aqi_pm25_observed` | *AQI, PM2.5* chart: Observed AQI |
| `aqi_pm25_wrf_chem_2km`, `aqi_pm25_wrf_chem_10km` | *AQI, PM2.5* chart: IITM WRF-Chem 2 km and 10 km |
| `aqi_pm25_safar_sameer` | *AQI, PM2.5* chart: SAFAR/SAMEER AQI |
| `aqi_pm10_observed`, `aqi_pm10_wrf_chem_2km`, `aqi_pm10_wrf_chem_10km`, `aqi_pm10_safar_sameer` | The same four series from the *AQI, PM10* chart |
| `aqi_combined_safar_sameer` | *Combined Delhi AQI* chart: SAFAR/SAMEER AQI |
| `first_scraped_at`, `updated_at` | When the row was first saved and last changed (IST) |

Values are AQI (no unit), copied as published. The SAFAR/SAMEER series differ between the three charts; the site does not explain how each is derived. On 11 Dec 2026, Observed AQI ended at 10 Dec 20:00, 12 hours before the latest PM observation.

## Log files in `data/analysis/`
Each dataset has its own logs (`_rtsa`, `_hourly` or `_aqi` in the file name), so different runs never edit the same file.
- `revisions_log_rtsa.csv`, `revisions_log_hourly.csv`, `revisions_log_aqi.csv`: every value overwritten or removed: `detected_at`, `dataset`, `key` (date or hour), `field`, `old_value`, `new_value`.
- `scrape_log_rtsa.csv`, `scrape_log_hourly.csv`, `scrape_log_aqi.csv`: one row per run: `run_at`, `dataset`, `status`, `latest_key`, `rows_added`, `values_filled`, `values_revised`, `rows_removed`, `message`.
- `raw/`: gzipped copy of the page or feed each time new data appears.

## Checks before saving
The run stops, keeps the existing data and logs an `error` if:
- the page or feed cannot be downloaded after 3 tries
- RTSA: the feed is not valid JSON, has no dates, lists a source or date twice, or any date's shares do not add up to 100% (±1)
- Hourly PM and AQI: the `payload` object is missing, a chart or any of the expected series is missing, or the number of values does not match the number of hours

# Running it yourself
Uses only the Python standard library (3.9 or later).
```
python scraper.py                      # DSS page, updates data/
python analysis_scraper.py rtsa        # RTSA, updates data/analysis/
python analysis_scraper.py hourly      # hourly PM, updates data/analysis/
python analysis_scraper.py aqi         # hourly AQI, updates data/analysis/
python -m unittest discover -s tests   # test the update rules
```
To run a workflow outside its schedule, open **Actions**, pick the workflow, then **Run workflow**.

# Notes
- GitHub turns off scheduled workflows in a public repo that has had no activity for 60 days. The daily data commits count as activity, but long stretches with no new data could trigger this.
