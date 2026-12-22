# HydroVision — Telangana Water Availability Prediction & Decision Support

HydroVision predicts next month's **Water Availability Index (WAI)** for the
33 districts of Telangana from real rainfall, weather, groundwater, reservoir
level, population and (labelled, estimated) demand data, classifies risk
(LOW / MODERATE / HIGH / CRITICAL), generates early-warning alerts, and maps
rainwater-harvesting suitability at real groundwater-station locations.

**Data honesty statement:** the demo dataset is no longer used by the app.
Every value shown is a downloaded observation, a labelled district-context
snapshot, or a clearly labelled estimate (water demand). Details, sources
and limitations: [`docs/REAL_DATA_INTEGRATION.md`](docs/REAL_DATA_INTEGRATION.md),
`data/metadata/dataset_sources.json`, `reports/data_quality_report.md`.

## Quick start (new team member — no source editing needed)

Requirements: Python 3.11 or 3.12.

```bash
# 1. Clone
git clone https://github.com/loukika-12/Hydro-Vision.git
cd Hydro-Vision

# 2. Virtual environment + dependencies
python -m venv venv
# Windows: venv\Scripts\activate     |  Linux/macOS: source venv/bin/activate
pip install -r requirements.txt

# 3. (Optional) environment variables — defaults work without a .env file
cp .env.example .env        # Windows: copy .env.example .env

# 4. Only needed for an EXISTING database (adds new columns):
python scripts/apply_migrations.py

# 5. Import the real datasets + generate predictions/alerts (idempotent)
python -m database.seed

# 6. Run
python app.py
```

Open <http://127.0.0.1:5000> in your browser.

That is all — datasets, the trained XGBoost model and its metadata are
committed to this repository, so steps 4–5 are only needed to (re)build the
local database. To regenerate everything from the raw sources:

```bash
python scripts/download_datasets.py        # NASA POWER + Census 2011 (needs internet)
python scripts/prepare_water_dataset.py    # NWIC raw -> processed + quality report
python -m src.pipeline_execution           # retrain XGBoost, save metrics
python -m database.seed                    # reload DB, regenerate predictions/alerts
```

The one file **not** in Git is the original 162 MB NWIC SCADA hourly export
(over GitHub's 100 MB/file limit). Its processed monthly extract is committed
(`data/processed/reservoir_scada_monthly.csv`); to re-derive it, download the
Telangana SCADA hourly file from <https://nwdp.nwic.gov.in/>, place it at
`data/raw/nwic/water_level_and_dicharge_scada_hourly_telangana_2026.csv`
(or pass `--scada <path>`), and re-run `python scripts/prepare_water_dataset.py`.
Verify it against the SHA-256 in `reports/data_quality_report.json`.

For PostgreSQL instead of SQLite, set `DATABASE_URL` in `.env`
(see `.env.example`), then run steps 4–5.

## What is real, what is estimated

| Layer | Source | Notes |
|---|---|---|
| Rainfall / temperature / humidity (monthly, 2015–2026, 33 districts) | NASA POWER (MERRA-2) monthly API | `-999` fill months dropped, never imputed |
| Groundwater depth (m) | NWIC/Telangana GW Dept export | One-date snapshot 2023-07-25, 888 stations, district means; missing for Hyderabad/Mulugu/Yadadri (flagged state-median fill in model) |
| Reservoir pond level (m) | NWIC SCADA hourly 2026 | 3 dams (Karimnagar, Nirmal, Nizamabad); **no district storage-% series exists — that column is null, not invented** |
| Population | Census of India 2011 (present districts) | Static 2011 context |
| Water demand | **Estimate**: pop × (55 rural / 150 urban LPCD) + 20% loss (NITI Aayog method) | Labelled `estimated` everywhere |
| GIS sites | NWIC station lat/lon + depth, NASA district rainfall | Suitability score is *derived* (rainfall + GW overlay; no slope/LULC layer yet) |

## Model & API

- **Target:** next month's WAI v2 (derived proxy, formula in
  `src/target_definition.py`). Features: rainfall, temperature, humidity,
  groundwater, population, estimated demand + historical lags/rolling means.
- **Validation:** chronological — final model trained on <2025, tested on
  ≥2025 (726 district-months). Actual test metrics live in
  `models/model_metadata.json` (MAE ≈ 3.50, RMSE ≈ 5.59, R² ≈ 0.81 at the
  last training run) and are served by `/api/model-metrics`. Baseline
  comparison: `reports/metrics/model_comparison.csv`.
- **Risk thresholds** (`config/risk_thresholds.json`): quartiles of the
  training-period WAI (LOW ≥ 35.6, MODERATE ≥ 27.9, HIGH ≥ 18.7, else
  CRITICAL).
- **Alerts:** generated from predictions, stored in the DB with reason and
  recommended action, de-duplicated per location/period/risk.

Endpoints: `/api/health`, `/api/locations`, `/api/water-data/<district>`,
`/api/prediction/<district>`, `/api/alerts`, `/api/gis/suitability`,
`/api/model-metrics`, `/api/feature-importance`.

## Project structure

```text
app.py                     Flask app + APIs
config/                    config (DATABASE_URL aware) + risk thresholds
data/raw/nwic/             original NWIC exports (unchanged)
data/raw/sources/          NASA POWER + Census downloads (+ raw JSON)
data/processed/            integrated monthly dataset, GW snapshot, SCADA extract, GIS sites
data/metadata/             dataset_sources.json (provenance, hashes, licences)
database/                  SQLAlchemy models + idempotent seed/import
scripts/                   download_datasets.py, prepare_water_dataset.py, apply_migrations.py
src/                       preprocessing, features, WAI target, training, risk, alerts
gis/                       weighted-overlay suitability (real station sites)
models/                    trained XGBoost + metadata + normalisation params
reports/                   data-quality report + model comparison
templates/ static/         dashboard (Bootstrap/Chart.js/Leaflet)
tests/                     unittest suite (run: python -m unittest discover -s tests)
docs/REAL_DATA_INTEGRATION.md  sources, methods, limitations
```

## Tests

```bash
python -m unittest discover -s tests -v
```

## Limitations (read before citing numbers)

- Groundwater is a 2023 snapshot carried as district context, not a monthly
  observation series; reservoir storage % and observed demand do not exist
  in the integrated data (null / estimated, labelled).
- WAI is a derived proxy index, not measured supply. See
  `docs/REAL_DATA_INTEGRATION.md` for the full list.
