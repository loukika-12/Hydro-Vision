"""Build the integrated real monthly dataset from raw sources.

Inputs (unchanged originals):
  data/raw/nwic/gwl_manual_quarterly_telangana_gw_ts_2021_2025.csv  (NWIC/CGWB)
  data/raw/nwic/rainfall_manual_daily_telangana-sw_ap_1991_2020.csv (NWIC)
  data/raw/nwic/gwl_manual_quarterly_telangana_gw_ts_2026_2030.csv  (NWIC, empty)
  SCADA hourly reservoir file (162 MB, not committed to Git - see README);
  searched in data/raw/nwic/ then ../Datasets/ then --scada argument.
  data/raw/sources/nasa_power_monthly_telangana_districts.csv (scripts/download_datasets.py)
  data/raw/sources/census_2011_population_telangana_districts.csv

Outputs:
  data/processed/water_resources_real_monthly.csv
  data/processed/groundwater_district_snapshot_2023-07-25.csv
  data/processed/reservoir_scada_monthly.csv
  data/processed/rainfall_nwic_khammam_station_monthly.csv
  data/processed/gis_sites_real.csv
  data/metadata/dataset_sources.json
  reports/data_quality_report.json / .md

No synthetic values are created. District-constant context variables
(groundwater snapshot, Census population, estimated demand) are labelled
as such in quality columns and in docs/REAL_DATA_INTEGRATION.md.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import re
import calendar
from pathlib import Path

import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
NWIC = ROOT / "data" / "raw" / "nwic"
GW_CANONICAL = {
    "ADILABAD": "Adilabad", "KUMURAM BHEEM": "Komaram Bheem Asifabad",
    "MANCHERIAL": "Mancherial", "NIRMAL": "Nirmal", "NIZAMABAD": "Nizamabad",
    "JAGITYAL": "Jagtial", "PEDDAPALLY": "Peddapalli", "KAMAREDDY": "Kamareddy",
    "SIRCILLA": "Rajanna Sircilla", "KARIMNAGAR": "Karimnagar",
    "BHUPALPALLY": "Jayashankar Bhupalpally", "SANGA REDDY": "Sangareddy",
    "MEDAK": "Medak", "SIDDIPET": "Siddipet", "JANGAON": "Jangaon",
    "WARANGAL URBAN": "Hanamkonda", "WARANGAL RURAL": "Warangal",
    "MAHABUBABAD": "Mahabubabad", "BHADRADRI": "Bhadradri Kothagudem",
    "KHAMMAM": "Khammam", "SURYAPET": "Suryapet", "NALGONDA": "Nalgonda",
    "MEDCHAL": "Medchal-Malkajgiri", "RANGA REDDY": "Ranga Reddy",
    "VIKARABAD": "Vikarabad", "NARAYANPET": "Narayanpet",
    "MAHBUBNAGAR": "Mahabubnagar", "NAGARKURNOOL": "Nagarkurnool",
    "WANAPARTHY": "Wanaparthy", "JOGULAMBA(GADWAL)": "Jogulamba Gadwal",
}
CENSUS_ALIASES = {
    "kumuram bheem asifabad": "Komaram Bheem Asifabad",
    "hanumakonda": "Hanamkonda", "hanamkonda": "Hanamkonda",
    "bhadradri kothagudem": "Bhadradri Kothagudem",
    "medchal malkajgiri": "Medchal-Malkajgiri",
    "medchal–malkajgiri": "Medchal-Malkajgiri",
    "medchal�malkajgiri": "Medchal-Malkajgiri",
    "yadadri bhuvanagiri": "Yadadri Bhuvanagiri",
}
FT_TO_M = 0.3048
scada_original_sha256 = None  # filled when the file is found locally


def sha256(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def clean_census_name(raw: str) -> str:
    s = re.sub(r"\[.*?\]", "", str(raw)).strip()
    s = s.replace("�", "–")
    key = s.lower().replace("-", " ").replace("–", " ").strip()
    key = re.sub(r"\s+", " ", key)
    if key in CENSUS_ALIASES:
        return CENSUS_ALIASES[key]
    if "medchal" in key:
        return "Medchal-Malkajgiri"
    return " ".join(w if w.isupper() or len(w) == 1 else w.capitalize()
                    for w in s.replace("-", " ").split()).replace(" Bhuvanagiri", " Bhuvanagiri") \
        if False else s.title().replace("Medchal-Malkajgiri", "Medchal-Malkajgiri")


def profile(path: Path, df: pd.DataFrame) -> dict:
    return {
        "file": str(path.relative_to(ROOT)) if path.is_relative_to(ROOT) else str(path),
        "sha256": sha256(path) if path.exists() else None,
        "bytes": path.stat().st_size if path.exists() else None,
        "rows": int(len(df)),
        "columns": [str(c) for c in df.columns],
        "duplicate_rows": int(df.duplicated().sum()),
        "missing_cells": int(df.isna().sum().sum()),
    }


def load_groundwater(report: dict):
    path = NWIC / "gwl_manual_quarterly_telangana_gw_ts_2021_2025.csv"
    df = pd.read_csv(path, low_memory=False)
    value_col = "Groundwater Level Quarterly Manual (meter)"
    df["date"] = pd.to_datetime(df["Data Acquisition Time"], dayfirst=True, errors="coerce")
    df["depth"] = pd.to_numeric(df[value_col], errors="coerce")
    df["location"] = df["District"].astype(str).str.strip().str.upper().map(GW_CANONICAL)
    report["groundwater_nwic"] = {
        **profile(path, df),
        "date_min": str(df["date"].min()), "date_max": str(df["date"].max()),
        "unique_acquisition_times": sorted(df["date"].dropna().astype(str).unique().tolist()),
        "districts_in_source": sorted(df["District"].dropna().unique().tolist()),
        "unmapped_districts": sorted(df.loc[df["location"].isna(), "District"].dropna().unique().tolist()),
        "depth_m_missing": int(df["depth"].isna().sum()),
        "depth_m_describe": {k: (None if pd.isna(v) else float(v))
                             for k, v in df["depth"].describe().items()},
        "finding": "Despite the 2021_2025 filename, every row has the single "
                   "acquisition time 2023-07-25 12:00 - it is a one-date snapshot "
                   "of 888 stations, not a quarterly time series.",
    }
    stations = df.dropna(subset=["depth", "Latitude", "Longitude"]).copy()
    district = (stations.groupby("location")
                .agg(stations=("Station", "count"), groundwater_level_mean_m=("depth", "mean"),
                     groundwater_level_median_m=("depth", "median"),
                     latitude=("Latitude", "mean"), longitude=("Longitude", "mean"))
                .reset_index())
    district["groundwater_source_date"] = district["date"] if "date" in district else "2023-07-25"
    district["groundwater_quality"] = "snapshot_2023-07-25_district_mean_of_NWIC_stations"
    out = ROOT / "data" / "processed" / "groundwater_district_snapshot_2023-07-25.csv"
    district.to_csv(out, index=False)
    report["groundwater_district_snapshot"] = {"rows": int(len(district)), "file": str(out.relative_to(ROOT))}
    return district, stations


def load_rainfall_station(report: dict):
    path = NWIC / "rainfall_manual_daily_telangana-sw_ap_1991_2020.csv"
    df = pd.read_csv(path, low_memory=False)
    vcol = "Manual Daily Rainfall (mm)"
    df["date"] = pd.to_datetime(df["Data Acquisition Time"], dayfirst=True, errors="coerce")
    df["rainfall"] = pd.to_numeric(df[vcol], errors="coerce")
    report["rainfall_nwic_station"] = {
        **profile(path, df),
        "date_min": str(df["date"].min()), "date_max": str(df["date"].max()),
        "stations": sorted(df["Station"].dropna().unique().tolist()),
        "districts": sorted(df["District"].dropna().unique().tolist()),
        "finding": "Despite the 1991_2020 filename the export contains one station "
                   "(KSPDAMSITE, Khammam) with 771 sparse daily observations "
                   "2002-08-01..2015-09-29. Used only as a station record, not "
                   "as district rainfall (NASA POWER district series is used instead).",
    }
    monthly = (df.dropna(subset=["date", "rainfall"]).copy())
    monthly["month"] = monthly["date"].dt.to_period("M").dt.to_timestamp()
    agg = (monthly.groupby(["Station", "District", "month"])
           .agg(observed_days=("rainfall", "count"), rainfall_mm_observed_days_sum=("rainfall", "sum"))
           .reset_index())
    agg.to_csv(ROOT / "data" / "processed" / "rainfall_nwic_khammam_station_monthly.csv", index=False)
    return agg


def load_scada(report: dict, scada_path: Path | None):
    global scada_original_sha256
    empty = pd.DataFrame(columns=["date", "location", "station_code", "station_name",
                                  "reservoir_water_level_m", "pond_level_ft_mean",
                                  "pond_level_ft_max", "hourly_obs", "inflow_discharge_cusec_mean"])
    candidates = [scada_path] if scada_path else [
        NWIC / "water_level_and_dicharge_scada_hourly_telangana_2026.csv",
        ROOT.parent / "Datasets" / "water_level_and_dicharge_scada_hourly_telangana_2026.csv",
    ]
    path = next((p for p in candidates if p and Path(p).exists()), None)
    if path is None:
        report["reservoir_scada"] = {"found": False,
                                     "note": "Original 162 MB SCADA hourly file not found locally; "
                                             "processed CSV in repo (if present) is retained."}
        existing = ROOT / "data" / "processed" / "reservoir_scada_monthly.csv"
        return pd.read_csv(existing) if existing.exists() else empty
    scada_original_sha256 = sha256(Path(path))
    report["reservoir_scada"] = {
        "found": True, "original_path_when_processed": str(path),
        "original_sha256": scada_original_sha256, "original_bytes": Path(path).stat().st_size,
        "note": "Raw file exceeds GitHub 100 MB file limit, so it is not committed. "
                "The processed monthly extract below is committed; re-download from "
                "https://nwdp.nwic.gov.in/ (NWIC, Telangana SCADA hourly) and verify SHA-256.",
        "total_rows": 0, "pond_level_rows_used": 0}
    wanted_desc = {"Pond Level", "Inflow Discharge"}
    frames = []
    total = 0
    for chunk in pd.read_csv(path, usecols=["Station Code", "Station Name", "District",
                                            "Data Acquisition Time", "Description",
                                            "Data Value", "Unit"], chunksize=200_000, low_memory=False):
        total += len(chunk)
        keep = chunk[chunk["Description"].isin(wanted_desc)]
        if not keep.empty:
            frames.append(keep)
    report["reservoir_scada"]["total_rows"] = int(total)
    if not frames:
        return empty
    df = pd.concat(frames, ignore_index=True)
    report["reservoir_scada"]["pond_level_rows_used"] = int((df["Description"] == "Pond Level").sum())
    df["date"] = pd.to_datetime(df["Data Acquisition Time"], errors="coerce")
    df["value"] = pd.to_numeric(df["Data Value"], errors="coerce")
    df["month"] = df["date"].dt.to_period("M").dt.to_timestamp()
    df["location"] = df["District"].astype(str).str.strip().str.upper().map(GW_CANONICAL)
    pond = df[(df["Description"] == "Pond Level") & (df["value"] > 0) & df["month"].notna()]
    inflow = df[(df["Description"] == "Inflow Discharge")].groupby(
        ["Station Code", "month"], as_index=False)["value"].mean().rename(
        columns={"value": "inflow_discharge_cusec_mean"})
    monthly = (pond.groupby(["Station Code", "Station Name", "District", "location", "month"])
               .agg(pond_level_ft_mean=("value", "mean"), pond_level_ft_max=("value", "max"),
                    hourly_obs=("value", "count")).reset_index())
    monthly = monthly.merge(inflow, on=["Station Code", "month"], how="left")
    monthly["reservoir_water_level_m"] = monthly["pond_level_ft_mean"] * FT_TO_M
    monthly["reservoir_quality"] = "NWIC_SCADA_Pond_Level_monthly_mean_ft_converted_to_m"
    monthly = monthly.rename(columns={"month": "date"})[
        ["date", "location", "Station Code", "Station Name", "District",
         "reservoir_water_level_m", "pond_level_ft_mean", "pond_level_ft_max",
         "hourly_obs", "inflow_discharge_cusec_mean", "reservoir_quality"]]
    monthly.columns = [c.lower() if c not in ("Station Code", "Station Name", "District") else c
                       for c in monthly.columns]
    monthly = monthly.rename(columns={"Station Code": "station_code", "Station Name": "station_name",
                                      "District": "district"})
    monthly = monthly.sort_values(["location", "date"])
    out = ROOT / "data" / "processed" / "reservoir_scada_monthly.csv"
    monthly.to_csv(out, index=False)
    report["reservoir_scada"]["processed_rows"] = int(len(monthly))
    report["reservoir_scada"]["stations_used"] = sorted(monthly["station_code"].unique().tolist())
    report["reservoir_scada"]["excluded"] = ("Lower Manair Canal Head Regulator and Kaddam Head "
                                             "Regulator Pond Level series are identically 0 and were excluded.")
    return monthly


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--scada", default=None, help="Path to the 162 MB SCADA hourly CSV")
    args = ap.parse_args()
    (ROOT / "data" / "processed").mkdir(parents=True, exist_ok=True)
    (ROOT / "data" / "metadata").mkdir(parents=True, exist_ok=True)
    (ROOT / "reports").mkdir(parents=True, exist_ok=True)
    report: dict = {"generated_by": "scripts/prepare_water_dataset.py"}

    gw_district, gw_stations = load_groundwater(report)
    load_rainfall_station(report)
    empty_gw = NWIC / "gwl_manual_quarterly_telangana_gw_ts_2026_2030.csv"
    if empty_gw.exists():
        edf = pd.read_csv(empty_gw, low_memory=False)
        report["groundwater_2026_2030_file"] = {**profile(empty_gw, edf),
                                                "finding": "Header only, 0 data rows."}
    reservoir = load_scada(report, Path(args.scada) if args.scada else None)

    nasa = pd.read_csv(ROOT / "data" / "raw" / "sources" / "nasa_power_monthly_telangana_districts.csv")
    for col in ["rainfall_mm_per_month", "temperature_c", "humidity_pct"]:
        nasa[col] = pd.to_numeric(nasa[col], errors="coerce").replace(-999, pd.NA)
    nasa["date"] = pd.to_datetime(nasa["date"])
    missing_weather = int(nasa[["rainfall_mm_per_month", "temperature_c", "humidity_pct"]].isna().any(axis=1).sum())
    nasa = nasa.dropna(subset=["rainfall_mm_per_month", "temperature_c", "humidity_pct"])
    report["nasa_power_monthly"] = {
        "rows_before_drop_missing_weather": int(missing_weather + len(nasa)),
        "rows_dropped_missing_or_fill_-999": missing_weather,
        "rows_used": int(len(nasa)),
        "date_min": str(nasa["date"].min().date()), "date_max": str(nasa["date"].max().date()),
        "locations": int(nasa["location"].nunique()),
        "note": "NASA POWER monthly API returns -999 fill for not-yet-available months "
                "(e.g. Dec 2026); those rows are dropped, never imputed.",
    }

    census = pd.read_csv(ROOT / "data" / "raw" / "sources" / "census_2011_population_telangana_districts.csv")
    census["location"] = census["district_raw"].map(clean_census_name)
    census["location"] = census["location"].replace({
        "Kumuram Bheem Asifabad": "Komaram Bheem Asifabad", "Hanumakonda": "Hanamkonda"})
    report["census_2011"] = {
        "rows": int(len(census)), "sum_of_district_population": int(census["population_2011_census"].sum()),
        "unmapped": sorted(census.loc[~census["location"].isin(
            list(GW_CANONICAL.values()) + ["Hyderabad", "Mulugu", "Yadadri Bhuvanagiri"]),
            "district_raw"].tolist()),
        "note": "Sum of the 33 district rows (34,998,289) differs from the source table "
                "total (35,003,674) by 5,385 (0.015%); values are kept as downloaded "
                "and the discrepancy is flagged here rather than silently adjusted.",
    }
    census["urban_population"] = census["population_2011_census"] * census["urban_percent_2011_census"] / 100.0
    census["rural_population"] = census["population_2011_census"] - census["urban_population"]
    # Estimated demand (NOT an observation): rural 55 LPCD, urban 150 LPCD,
    # +20% conveyance loss - the method documented for water budgeting in
    # NITI Aayog (2025) 'Water Budgeting in Aspirational Blocks'.
    census["estimated_demand_m3_per_year"] = (
        (census["rural_population"] * 55 + census["urban_population"] * 150)
        * 365 / 1000.0 * 1.20)
    census["estimated_demand_m3_per_month"] = census["estimated_demand_m3_per_year"] / 12.0
    census.to_csv(ROOT / "data" / "processed" / "census_2011_population_and_estimated_demand.csv", index=False)

    df = nasa.rename(columns={"rainfall_mm_per_month": "rainfall",
                              "temperature_c": "temperature", "humidity_pct": "humidity"})
    df = df.merge(gw_district[["location", "groundwater_level_mean_m", "groundwater_quality"]],
                  on="location", how="left")
    df = df.merge(census[["location", "population_2011_census",
                          "estimated_demand_m3_per_month"]], on="location", how="left")
    df = df.rename(columns={"population_2011_census": "population",
                            "estimated_demand_m3_per_month": "water_demand"})
    if not reservoir.empty:
        res = reservoir[["date", "location", "reservoir_water_level_m", "reservoir_quality"]].copy()
        res["date"] = pd.to_datetime(res["date"])
        df = df.merge(res, on=["date", "location"], how="left")
        df["reservoir_quality"] = df["reservoir_quality"].fillna(
            "unavailable_no_district_storage_percent_series")
    else:
        df["reservoir_water_level_m"] = pd.NA
        df["reservoir_quality"] = "unavailable_no_district_storage_percent_series"
    df["groundwater_quality"] = df["groundwater_quality"].fillna(
        "unavailable_no_NWIC_station_in_supplied_export")
    df["demand_quality"] = "estimated_Census2011_pop_x_(rural55/urban150_LPCD)_+20pct_loss_NOT_observed"
    df["evaporation"] = pd.NA
    df["reservoir_storage"] = pd.NA  # no district-scale storage-% series was obtainable; see report
    df["water_availability"] = pd.NA  # derived WAI is computed in the training pipeline
    df["data_mode"] = "real_observations_with_labelled_estimates_and_context"
    df = df.sort_values(["location", "date"])
    cols = ["date", "location", "latitude", "longitude", "rainfall", "temperature",
            "humidity", "evaporation", "groundwater_level", "reservoir_storage",
            "reservoir_water_level_m", "population", "water_demand", "water_availability",
            "groundwater_quality", "demand_quality", "reservoir_quality", "data_mode"]
    df = df.rename(columns={"groundwater_level_mean_m": "groundwater_level"})
    out = ROOT / "data" / "processed" / "water_resources_real_monthly.csv"
    df[cols].to_csv(out, index=False)
    report["integrated"] = {
        "file": str(out.relative_to(ROOT)), "rows": int(len(df)),
        "date_min": str(df["date"].min().date()), "date_max": str(df["date"].max().date()),
        "locations": sorted(df["location"].unique().tolist()),
        "missing_by_column": {c: int(df[c].isna().sum()) for c in cols},
        "duplicate_location_date": int(df.duplicated(["location", "date"]).sum()),
    }

    # Real GIS sites: NWIC groundwater stations (real lat/lon + measured depth).
    annual_rain = (nasa.assign(y=nasa["date"].dt.year)
                   .query("y >= 2015 and y <= 2024")
                   .groupby("location")["rainfall_mm_per_month"].sum() / 10.0)
    gis = gw_stations.copy()
    gis["rainfall_annual_mm"] = gis["location"].map(annual_rain)
    gis["source_date"] = gis["date"].dt.strftime("%Y-%m-%d")
    gis_out = gis.rename(columns={"Station": "station", "depth": "groundwater_depth_m",
                                  "Latitude": "latitude", "Longitude": "longitude"})[
        ["station", "location", "latitude", "longitude", "groundwater_depth_m",
         "rainfall_annual_mm", "source_date"]]
    gis_out.to_csv(ROOT / "data" / "processed" / "gis_sites_real.csv", index=False)
    report["gis_sites_real"] = {"rows": int(len(gis_out)),
                                "file": "data/processed/gis_sites_real.csv",
                                "note": "Station locations/depths are NWIC observations; "
                                        "rainfall_annual_mm is the NASA POWER district mean "
                                        "(2015-2024). Slope and land-use layers were not "
                                        "available, so the suitability score uses rainfall + "
                                        "groundwater only and is a derived score, not an observation."}

    sources = {
        "description": "Provenance for every dataset used by HydroVision. No demo/synthetic "
                       "values are present in data/processed/water_resources_real_monthly.csv.",
        "datasets": {
            "groundwater_nwic_snapshot": {
                "source": "Telangana Ground Water Dept / NWIC GW Manual Quarterly",
                "url": "https://nwdp.nwic.gov.in/dataset/gwl-manual-quarterly-central-ground-water-board-department",
                "file": "data/raw/nwic/gwl_manual_quarterly_telangana_gw_ts_2021_2025.csv",
                "sha256": sha256(NWIC / "gwl_manual_quarterly_telangana_gw_ts_2021_2025.csv"),
                "rows": int(report["groundwater_nwic"]["rows"]),
                "coverage": "888 stations, 30 districts, single date 2023-07-25",
                "units": "Groundwater Level Quarterly Manual (meter) - depth to water level",
                "license": "Not programmatically verified; check NWIC portal terms before redistribution beyond research.",
            },
            "rainfall_nwic_station": {
                "source": "Telangana Surface Water Dept / NWIC Manual Daily Rainfall",
                "url": "https://nwdp.nwic.gov.in/",
                "file": "data/raw/nwic/rainfall_manual_daily_telangana-sw_ap_1991_2020.csv",
                "sha256": sha256(NWIC / "rainfall_manual_daily_telangana-sw_ap_1991_2020.csv"),
                "rows": int(report["rainfall_nwic_station"]["rows"]),
                "coverage": "1 station (KSPDAMSITE, Khammam), 2002-08-01..2015-09-29, 771 daily obs",
                "units": "mm/day",
                "license": "Not programmatically verified; check NWIC portal terms.",
            },
            "reservoir_scada": {
                "source": "NWIC SCADA hourly water level & discharge, Telangana",
                "url": "https://nwdp.nwic.gov.in/",
                "raw_committed": False,
                "raw_note": "162 MB original exceeds GitHub file-size limit; processed monthly "
                            "extract is in data/processed/reservoir_scada_monthly.csv. "
                            "SHA-256 of original at processing time is in the quality report.",
                "sha256_original_when_processed": scada_original_sha256,
                "units": "Pond Level in ft in source, converted to m (x0.3048) in processed file",
                "license": "Not programmatically verified; check NWIC portal terms.",
            },
            "weather_nasa_power": {
                "source": "NASA POWER (MERRA-2) monthly point API",
                "url": "https://power.larc.nasa.gov/api/temporal/monthly/point?parameters=PRECTOTCORR,T2M,RH2M",
                "file": "data/raw/sources/nasa_power_monthly_telangana_districts.csv",
                "rows": int(report["nasa_power_monthly"]["rows_used"]),
                "coverage": f"{report['nasa_power_monthly']['locations']} districts, "
                            f"{report['nasa_power_monthly']['date_min']}..{report['nasa_power_monthly']['date_max']}",
                "units": "rainfall mm/month (mm/day x days), temperature degC, humidity %",
                "license": "NASA POWER public data; cite NASA POWER project. See https://power.larc.nasa.gov/",
            },
            "population_census_2011": {
                "source": "Census of India 2011 district population (present 33 Telangana districts)",
                "url": "https://censusindia.gov.in/ ; table retrieved from "
                       "https://en.wikipedia.org/wiki/List_of_districts_of_Telangana",
                "file": "data/raw/sources/census_2011_population_telangana_districts.csv",
                "rows": int(report["census_2011"]["rows"]),
                "units": "persons (2011), urban % (2011)",
                "license": "Census of India publications are public; verify official PCA workbook before official use.",
            },
            "water_demand_estimated": {
                "source": "ESTIMATED - not observed. Census 2011 population x "
                          "(rural 55 LPCD / urban 150 LPCD) + 20% conveyance loss, "
                          "method as in NITI Aayog (2025) Water Budgeting in Aspirational Blocks.",
                "file": "data/processed/census_2011_population_and_estimated_demand.csv",
                "units": "m3/month (annual estimate / 12)",
            },
        },
    }
    (ROOT / "data" / "metadata" / "dataset_sources.json").write_text(
        json.dumps(sources, indent=2), encoding="utf-8")
    (ROOT / "reports" / "data_quality_report.json").write_text(
        json.dumps(report, indent=2, default=str), encoding="utf-8")
    lines = ["# Data quality report (generated by scripts/prepare_water_dataset.py)", "",
             f"- Integrated rows: **{report['integrated']['rows']}** "
             f"({report['integrated']['date_min']} .. {report['integrated']['date_max']}, "
             f"{len(report['integrated']['locations'])} districts)",
             f"- Groundwater NWIC finding: {report['groundwater_nwic']['finding']}",
             f"- Rainfall NWIC finding: {report['rainfall_nwic_station']['finding']}",
             f"- NASA rows dropped for -999/missing weather: {report['nasa_power_monthly']['rows_dropped_missing_or_fill_-999']}",
             f"- Census sum discrepancy: {report['census_2011']['note']}",
             f"- Missing cells in integrated file by column: "
             f"`{json.dumps(report['integrated']['missing_by_column'])}`",
             "- reservoir_storage (%): no district-scale series was obtainable, left null "
             "for every row (never fabricated). Reservoir pond levels (m) are integrated "
             "for Karimnagar/Nirmal/Nizamabad, Mar-Aug 2026, from NWIC SCADA.",
             "- groundwater_level: NWIC 2023-07-25 district mean carried as a labelled "
             "district-context covariate, null for Hyderabad/Mulugu/Yadadri Bhuvanagiri "
             "(absent from the supplied export).",
             "- water_demand: ESTIMATED from Census 2011 population (see dataset_sources.json), "
             "not an observation.",
             "- water_availability: left null in this file; the derived WAI target is "
             "computed in src/pipeline_execution.py with train-only normalisation."]
    (ROOT / "reports" / "data_quality_report.md").write_text("\n".join(lines) + "\n", encoding="utf-8")
    print("\n".join(lines))


if __name__ == "__main__":
    main()
