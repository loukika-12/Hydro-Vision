import pandas as pd
import numpy as np


class WaterAvailabilityIndex:
    """Water Availability Index (WAI) v2 - a DERIVED PROXY target.

    WAI is not an observed supply measurement. It is a documented
    composite of the real input series:

        supply = wr*norm(rainfall) + wg*norm(-groundwater_depth)
                 [+ wres*norm(reservoir_storage) if a real series is present]
        WAI = supply / (0.5*norm(water_demand) + 1) * 100, clipped to [0, 100]

    Weights (renormalised over the components actually present):
      rainfall 0.45, groundwater 0.30, reservoir_storage 0.25.
    In the current real dataset reservoir_storage (%) has no district-scale
    series (left null, never fabricated), so the renormalised weights are
    rainfall 0.6 / groundwater 0.4.

    Groundwater is depth-to-water (m below ground): lower depth = more
    water, hence the sign inversion before normalisation.

    Normalisation parameters must be fitted on the training period only
    (see src/pipeline_execution.py) and reused at inference; if no
    parameters are supplied they are fitted on the series passed in
    (training-time use only).
    """

    def __init__(self, weights: dict = None, norm_params: dict = None):
        self.weights = weights or {
            "rainfall": 0.45,
            "groundwater": 0.30,
            "reservoir": 0.25,
            "demand": 0.5,
        }
        self.norm_params = norm_params

    def normalize(self, series: pd.Series, col_name: str) -> pd.Series:
        """Normalizes using provided parameters to prevent leakage."""
        if self.norm_params and col_name in self.norm_params:
            p = self.norm_params[col_name]
            denom = p['max'] - p['min']
            if denom == 0:
                return series * 0 + 1.0
            return (series - p['min']) / denom

        if series.max() == series.min():
            return series * 0 + 1.0
        return (series - series.min()) / (series.max() - series.min())

    def calculate_wai(self, df: pd.DataFrame) -> pd.Series:
        """Expected columns: rainfall, groundwater_level, water_demand.

        reservoir_storage is optional: it is used only when the column is
        present and contains at least one observed (non-null) value.
        """
        required = ['rainfall', 'groundwater_level', 'water_demand']
        for col in required:
            if col not in df.columns:
                raise ValueError(f"Missing required column for WAI: {col}")

        use_reservoir = (
            'reservoir_storage' in df.columns
            and df['reservoir_storage'].notna().any()
        )
        w = dict(self.weights)
        if use_reservoir:
            total = w['rainfall'] + w['groundwater'] + w['reservoir']
            w_rain, w_gw, w_res = w['rainfall'] / total, w['groundwater'] / total, w['reservoir'] / total
        else:
            total = w['rainfall'] + w['groundwater']
            w_rain, w_gw, w_res = w['rainfall'] / total, w['groundwater'] / total, 0.0

        gw_inverted = -df['groundwater_level']
        norm_rain = self.normalize(df['rainfall'], 'rainfall')
        norm_gw = self.normalize(gw_inverted, 'groundwater_level')
        norm_demand = self.normalize(df['water_demand'], 'water_demand')

        supply_score = w_rain * norm_rain + w_gw * norm_gw
        if use_reservoir:
            norm_res = self.normalize(df['reservoir_storage'], 'reservoir_storage')
            supply_score = supply_score + w_res * norm_res

        wai = (supply_score / (norm_demand * self.weights['demand'] + 1)) * 100
        return wai.clip(0, 100)
