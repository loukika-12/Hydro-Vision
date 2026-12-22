import json
import logging
from typing import Any, Dict

import numpy as np
import pandas as pd

from config.config import Config

logging.basicConfig(level=logging.INFO, format='%(levelname)s: %(message)s')


class GISSuitabilityAnalyzer:
    """Weighted Overlay Analysis (WOA) for rainwater-harvesting suitability.

    Real-data mode (data/processed/gis_sites_real.csv): each site is an NWIC
    groundwater monitoring station (real latitude/longitude and measured
    depth on 2023-07-25) with NASA POWER district mean annual rainfall.
    Slope and land-use layers were not obtainable, so those weights are
    simply not applied and the remaining weights are renormalised; the
    resulting score is a DERIVED suitability score, not an observation.

    Demo mode (legacy gis_sites_demo.csv) keeps the old rainfall/slope/
    land_use/groundwater_condition inputs working.
    """

    def __init__(self, config: Config):
        self.config = config
        self.weights = self._load_gis_config()

    def _load_gis_config(self) -> Dict[str, Any]:
        try:
            with open(self.config.GIS_CONFIG_PATH, 'r') as f:
                return json.load(f)['layers']
        except Exception as e:
            logging.error(f"Error loading GIS config: {e}. Using defaults.")
            return {
                "rainfall": {"weight": 0.4},
                "slope": {"weight": 0.2},
                "land_use": {"weight": 0.2},
                "groundwater_condition": {"weight": 0.2}
            }

    def normalize_factor(self, value: float, inverse: bool = False) -> float:
        norm = np.clip(value / 100.0, 0, 1) if not inverse else np.clip(1 - (value / 100.0), 0, 1)
        return float(norm)

    def calculate_suitability(self, site_data: Dict[str, float]) -> float:
        """Legacy four-layer score (demo sites). Kept for compatibility."""
        score = 0.0
        for layer, params in self.weights.items():
            if layer in site_data and site_data[layer] is not None:
                val = site_data[layer]
                is_inverse = (layer == 'slope')
                score += self.normalize_factor(val, inverse=is_inverse) * params['weight']
        return score * 100

    def classify_suitability(self, score: float) -> str:
        if score >= 80: return "Very High"
        if score >= 60: return "High"
        if score >= 40: return "Moderate"
        if score >= 20: return "Low"
        return "Very Low"

    def _real_score(self, row) -> float:
        """Rainfall (NASA annual mm, /1500) + inverted GW depth (0-20 m),
        weights renormalised over the layers present in gis/config.json."""
        parts = []
        weights = self.weights
        rainfall_w = weights.get("rainfall", {}).get("weight")
        gw_w = (weights.get("groundwater_condition", {}).get("weight")
                or weights.get("groundwater_depth", {}).get("weight"))
        rainfall = row.get("rainfall_annual_mm", row.get("rainfall"))
        depth = row.get("groundwater_depth_m", row.get("groundwater_condition"))
        if rainfall is not None and not pd.isna(rainfall) and rainfall_w:
            parts.append((float(np.clip(rainfall / 1500.0, 0, 1)), rainfall_w))
        if depth is not None and not pd.isna(depth) and gw_w:
            # Depth to water: shallower is better for harvesting/recharge.
            parts.append((float(np.clip(1 - float(depth) / 20.0, 0, 1)), gw_w))
        if not parts:
            return 0.0
        total_w = sum(w for _, w in parts)
        return sum(v * w for v, w in parts) / total_w * 100

    def analyze_region(self, region_df: pd.DataFrame) -> pd.DataFrame:
        logging.info("Analyzing regional suitability for rainwater harvesting...")
        has_real = "groundwater_depth_m" in region_df.columns or "rainfall_annual_mm" in region_df.columns
        results = []
        for _, row in region_df.iterrows():
            if pd.isna(row.get('latitude')) or pd.isna(row.get('longitude')):
                continue
            if has_real:
                score = self._real_score(row)
                results.append({
                    'lat': float(row['latitude']), 'lon': float(row['longitude']),
                    'score': round(float(score), 2),
                    'class': self.classify_suitability(score),
                    'district': row.get('location'),
                    'station': row.get('station'),
                    'groundwater_depth_m': (None if pd.isna(row.get("groundwater_depth_m"))
                                            else float(row["groundwater_depth_m"])),
                    'rainfall_annual_mm': (None if pd.isna(row.get("rainfall_annual_mm"))
                                           else float(row["rainfall_annual_mm"])),
                    'source_date': row.get('source_date'),
                })
            else:
                site_data = {
                    'rainfall': row.get('rainfall', 0),
                    'slope': row.get('slope', 0),
                    'land_use': row.get('land_use', 0),
                    'groundwater_condition': row.get('groundwater_condition', 0)
                }
                score = self.calculate_suitability(site_data)
                results.append({
                    'lat': float(row['latitude']), 'lon': float(row['longitude']),
                    'score': round(float(score), 2),
                    'class': self.classify_suitability(score),
                })
        return pd.DataFrame(results)
