"""Download real external datasets for HydroVision (no fabricated values).

Sources fetched here:
  1. NASA POWER monthly point API (MERRA-2) - precipitation, temperature,
     relative humidity for each Telangana district point, 2015-2026.
     https://power.larc.nasa.gov/api/temporal/monthly/point
  2. Census of India 2011 district population for the present 33 Telangana
     districts (Population (2011 census) and Urban % columns tabulated from
     Census 2011). The official Census portal (censusindia.gov.in) serves
     the PCA workbooks only through interactive download; this script reads
     the same published table from https://en.wikipedia.org/wiki/List_of_districts_of_Telangana
     and records that provenance in data/metadata/dataset_sources.json.
     If the network is unavailable, re-running prepare_water_dataset.py
     uses the already-downloaded CSV in data/raw/sources/.

The NWIC groundwater / rainfall / SCADA files are *not* fetched here: they
were exported from https://nwdp.nwic.gov.in/ , are stored unchanged under
data/raw/nwic/ (except the 162 MB SCADA hourly file, see README), and their
SHA-256 hashes are recorded by scripts/prepare_water_dataset.py.

Usage:  python scripts/download_datasets.py [--start 2015] [--end 2026]
"""
from __future__ import annotations

import argparse
import calendar
import io
import json
import time
import urllib.request
from datetime import datetime, timezone
from pathlib import Path

import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
RAW_SOURCES = ROOT / "data" / "raw" / "sources"
GW_DISTRICT_SOURCE = {
    "Adilabad": "ADILABAD", "Komaram Bheem Asifabad": "KUMURAM BHEEM",
    "Mancherial": "MANCHERIAL", "Nirmal": "NIRMAL", "Nizamabad": "NIZAMABAD",
    "Jagtial": "JAGITYAL", "Peddapalli": "PEDDAPALLY", "Kamareddy": "KAMAREDDY",
    "Rajanna Sircilla": "SIRCILLA", "Karimnagar": "KARIMNAGAR",
    "Jayashankar Bhupalpally": "BHUPALPALLY", "Sangareddy": "SANGA REDDY",
    "Medak": "MEDAK", "Siddipet": "SIDDIPET", "Jangaon": "JANGAON",
    "Hanamkonda": "WARANGAL URBAN", "Warangal": "WARANGAL RURAL",
    "Mahabubabad": "MAHABUBABAD", "Bhadradri Kothagudem": "BHADRADRI",
    "Khammam": "KHAMMAM", "Mulugu": None, "Suryapet": "SURYAPET",
    "Nalgonda": "NALGONDA", "Yadadri Bhuvanagiri": None, "Hyderabad": None,
    "Medchal-Malkajgiri": "MEDCHAL", "Ranga Reddy": "RANGA REDDY",
    "Vikarabad": "VIKARABAD", "Narayanpet": "NARAYANPET",
    "Mahabubnagar": "MAHBUBNAGAR", "Nagarkurnool": "NAGARKURNOOL",
    "Wanaparthy": "WANAPARTHY", "Jogulamba Gadwal": "JOGULAMBA(GADWAL)",
}
# District headquarters coordinates for the 3 districts absent from the NWIC
# groundwater export (approximate HQ town location, used only as the NASA
# POWER point for that district; POWER grid is ~0.5 degree).
HQ_COORDS = {
    "Hyderabad": (17.3850, 78.4867),
    "Mulugu": (18.2333, 80.4000),
    "Yadadri Bhuvanagiri": (17.5167, 78.8833),  # Bhuvanagiri HQ
}
NASA_PARAMS = "PRECTOTCORR,T2M,RH2M"


def district_points() -> dict[str, tuple[float, float]]:
    """Point per district: mean lat/lon of its NWIC GW stations, else HQ."""
    points: dict[str, tuple[float, float]] = {}
    gw_file = ROOT / "data" / "raw" / "nwic" / "gwl_manual_quarterly_telangana_gw_ts_2021_2025.csv"
    if gw_file.exists():
        gw = pd.read_csv(gw_file, usecols=["District", "Latitude", "Longitude"])
        means = gw.groupby("District")[["Latitude", "Longitude"]].mean()
        for canonical, source_name in GW_DISTRICT_SOURCE.items():
            if source_name and source_name in means.index:
                points[canonical] = (float(means.loc[source_name, "Latitude"]),
                                     float(means.loc[source_name, "Longitude"]))
    for name, coord in HQ_COORDS.items():
        points.setdefault(name, coord)
    missing = set(GW_DISTRICT_SOURCE) - set(points)
    if missing:
        raise RuntimeError(f"No point for districts: {sorted(missing)}")
    return points


def fetch_json(url: str, retries: int = 3) -> dict:
    last = None
    for attempt in range(retries):
        try:
            req = urllib.request.Request(url, headers={"User-Agent": "HydroVisionResearch/1.0"})
            with urllib.request.urlopen(req, timeout=60) as resp:
                return json.loads(resp.read().decode("utf-8"))
        except Exception as exc:  # noqa: BLE001 - retry then fail loudly
            last = exc
            time.sleep(2 * (attempt + 1))
    raise RuntimeError(f"Failed {url}: {last}")


def download_nasa(start: int, end: int) -> pd.DataFrame:
    cache = RAW_SOURCES / "nasa_power_monthly_raw.json"
    rows = []
    raw_store = {}
    for district, (lat, lon) in district_points().items():
        url = (
            "https://power.larc.nasa.gov/api/temporal/monthly/point"
            f"?parameters={NASA_PARAMS}&community=AG&longitude={lon:.4f}&latitude={lat:.4f}"
            f"&start={start}&end={end}&format=JSON"
        )
        payload = fetch_json(url)
        raw_store[district] = {"url": url, "lat": lat, "lon": lon, "response": payload}
        params = payload["properties"]["parameter"]
        for yyyymm, mm_day in params["PRECTOTCORR"].items():
            year, month = int(yyyymm[:4]), int(yyyymm[4:6])
            if month == 13:  # annual average row in monthly API
                continue
            if not (start <= year <= end):
                continue
            days = calendar.monthrange(year, month)[1]
            rows.append({
                "date": f"{year:04d}-{month:02d}-01",
                "location": district,
                "latitude": lat, "longitude": lon,
                # PRECTOTCORR in the monthly API is mm/day; convert to mm/month.
                "rainfall_mm_per_month": None if mm_day == -999 else mm_day * days,
                "rainfall_mm_per_day": None if mm_day == -999 else mm_day,
                "temperature_c": params["T2M"].get(yyyymm),
                "humidity_pct": params["RH2M"].get(yyyymm),
            })
        print(f"NASA {district}: ok")
    RAW_SOURCES.mkdir(parents=True, exist_ok=True)
    cache.write_text(json.dumps(raw_store, indent=1), encoding="utf-8")
    df = pd.DataFrame(rows).sort_values(["location", "date"])
    df.to_csv(RAW_SOURCES / "nasa_power_monthly_telangana_districts.csv", index=False)
    return df


def download_census() -> pd.DataFrame:
    url = "https://en.wikipedia.org/wiki/List_of_districts_of_Telangana"
    req = urllib.request.Request(url, headers={"User-Agent": "HydroVisionResearch/1.0"})
    html = urllib.request.urlopen(req, timeout=60).read()
    tables = pd.read_html(io.BytesIO(html))
    target = None
    for t in tables:
        cols = [str(c) for c in t.columns]
        if any("Population (2011" in c for c in cols):
            target = t
            break
    if target is None:
        raise RuntimeError("Census population table not found on source page")
    pop_col = [c for c in target.columns if "Population (2011" in str(c)][0]
    urban_col = [c for c in target.columns if "Urban" in str(c)][0]
    name_col = target.columns[1]
    out = pd.DataFrame({
        "district_raw": target[name_col].astype(str).str.strip(),
        "population_2011_census": pd.to_numeric(
            target[pop_col].astype(str).str.replace(",", "", regex=False), errors="coerce"),
        "urban_percent_2011_census": pd.to_numeric(
            target[urban_col].astype(str).str.replace("%", "", regex=False)
            .str.replace("\\.", ".", regex=False), errors="coerce"),
    })
    out = out[out["district_raw"].str.lower() != "total"].dropna(subset=["population_2011_census"])
    out.to_csv(RAW_SOURCES / "census_2011_population_telangana_districts.csv", index=False)
    return out


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--start", type=int, default=2015)
    ap.add_argument("--end", type=int, default=2026)
    args = ap.parse_args()
    nasa = download_nasa(args.start, args.end)
    census = download_census()
    meta = {
        "downloaded_at_utc": datetime.now(timezone.utc).isoformat(),
        "nasa_power": {
            "source_url": "https://power.larc.nasa.gov/api/temporal/monthly/point",
            "parameters": NASA_PARAMS,
            "period": f"{args.start}-{args.end}",
            "rows": int(len(nasa)),
            "locations": sorted(nasa["location"].unique().tolist()),
            "units": "PRECTOTCORR mm/day converted to mm/month via days-in-month; "
                     "T2M degC monthly mean; RH2M % monthly mean",
            "license_note": "NASA POWER data are publicly available; see https://power.larc.nasa.gov/ "
                            "for citation/terms. Verify before redistribution outside research.",
        },
        "census_2011_population": {
            "source_url": "https://en.wikipedia.org/wiki/List_of_districts_of_Telangana "
                          "(table headed 'Population (2011 census)', figures sourced to Census of India 2011; "
                          "official portal https://censusindia.gov.in/)",
            "rows": int(len(census)),
            "note": "District boundaries are the present 33 Telangana districts; the 2011 Census "
                    "published the then-undivided districts, so these are the Census-2011 figures "
                    "re-aggregated to present boundaries as published in the cited table. "
                    "Verify against the official PCA workbook before official use.",
        },
    }
    (ROOT / "data" / "metadata").mkdir(parents=True, exist_ok=True)
    (ROOT / "data" / "metadata" / "download_log.json").write_text(
        json.dumps(meta, indent=2), encoding="utf-8")
    print(json.dumps(meta, indent=2))


if __name__ == "__main__":
    main()
