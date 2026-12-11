# AQDSS-Scrape

Twice-daily scraper for the **AIRWISE-Delhi Decision Support System** run by IITM Pune:
<https://ews.tropmet.res.in/dss/index.php>

A GitHub Actions workflow runs `scraper.py` at **9:00 am and 7:00 pm IST** every day and commits any new data to `data/`.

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

## Running it yourself
Uses only the Python standard library (3.9 or later).
```
python scraper.py                      # scrape and update data/
python -m unittest discover -s tests   # test the update rules
```
To run the workflow outside the schedule, open **Actions > Scrape AIRWISE DSS > Run workflow**.

## Notes
- Values are copied as published. Source shares use a 2021 emissions inventory, and the stubble burning estimate depends on VIIRS fire counts from the previous evening, as the site notes. See the DSS page for its methods and disclaimers.
- On the site, the stubble burning series has no data for 12 to 22 Nov 2026.
- GitHub turns off scheduled workflows in a public repo that has had no activity for 60 days. The data commits count as activity, but long stretches with no new data could trigger this.
