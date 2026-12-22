"""Train HydroVision XGBoost on the integrated REAL monthly dataset.

Target: NEXT month's Water Availability Index (WAI v2, a derived proxy -
see src/target_definition.py). Features at month t only (lags/rolling are
strictly historical), so there is no same-month target leakage.

Splits are chronological across all districts:
  comparison models : train < 2023-01-01, validation 2023-01-01..2024-12-31
  final XGBoost     : train+validation < 2025-01-01, test >= 2025-01-01
WAI normalisation parameters are fitted on the final training period
(< 2025-01-01) only and saved for inference in models/preprocessing_params.json.

Groundwater: the NWIC export has no station for Hyderabad, Mulugu and
Yadadri Bhuvanagiri. Their groundwater covariate is filled with the median
of the other 30 districts and flagged via `groundwater_imputed` (a model
feature), never presented as an observation.

Run:  python -m src.pipeline_execution
"""
import json
import os

import numpy as np
import pandas as pd

from config.config import Config
from src.feature_engineering import FeatureEngineer
from src.target_definition import WaterAvailabilityIndex
from src.train_models import ModelTrainer

INPUT = "data/processed/water_resources_real_monthly.csv"
VAL_START = pd.Timestamp("2023-01-01")
TEST_START = pd.Timestamp("2025-01-01")
BASE_FEATURES = ["rainfall", "temperature", "humidity", "groundwater_level",
                 "population", "water_demand", "groundwater_imputed"]
TEMPORAL_FEATURES = ["month", "quarter", "season_code"]


def load_real():
    df = pd.read_csv(INPUT, parse_dates=["date"])
    df = df.sort_values(["location", "date"]).reset_index(drop=True)
    df["groundwater_imputed"] = df["groundwater_level"].isna().astype(int)
    median_gw = df["groundwater_level"].median()
    df["groundwater_level"] = df["groundwater_level"].fillna(median_gw)
    return df, float(median_gw)


def run_full_pipeline():
    config = Config()
    print("Step 1: Loading real integrated monthly data...")
    df, median_gw = load_real()
    print(f"  rows={len(df)} locations={df['location'].nunique()} "
          f"{df['date'].min().date()}..{df['date'].max().date()} gw_median_fill={median_gw:.2f}m")

    print("Step 2: Fit WAI normalisation on training period only (<2025)...")
    train_all = df[df["date"] < TEST_START]
    norm_params = {
        'rainfall': {'min': float(train_all['rainfall'].min()), 'max': float(train_all['rainfall'].max())},
        'groundwater_level': {'min': float((-train_all['groundwater_level']).min()),
                              'max': float((-train_all['groundwater_level']).max())},
        'reservoir_storage': {'min': 0.0, 'max': 100.0},
        'water_demand': {'min': float(train_all['water_demand'].min()), 'max': float(train_all['water_demand'].max())},
    }
    with open('models/preprocessing_params.json', 'w') as f:
        json.dump(norm_params, f, indent=4)

    print("Step 3: Compute WAI and next-month target...")
    wai_engine = WaterAvailabilityIndex(norm_params=norm_params)
    df['water_availability'] = wai_engine.calculate_wai(df)
    df['target_next_month'] = df.groupby('location')['water_availability'].shift(-1)

    print("Step 4: Feature engineering...")
    fe = FeatureEngineer()
    df_featured = fe.engineer_all(df)
    derived = ['rainfall_lag_1', 'rainfall_lag_3', 'rainfall_lag_6',
               'rainfall_roll_3', 'rainfall_roll_6', 'groundwater_level_lag_1',
               'temperature_lag_1', 'temperature_roll_3', 'humidity_lag_1']
    feature_cols = [c for c in BASE_FEATURES + TEMPORAL_FEATURES + derived
                    if c in df_featured.columns]
    modelled = df_featured.dropna(subset=feature_cols + ['target_next_month']).copy()
    X, y = modelled[feature_cols], modelled['target_next_month']

    trainer = ModelTrainer(config)
    print("Step 5: Baseline comparison (train <2023, validation 2023-2024)...")
    tr = modelled['date'] < VAL_START
    va = (modelled['date'] >= VAL_START) & (modelled['date'] < TEST_START)
    # Evaluate every baseline on the chronological validation window:
    from sklearn.ensemble import RandomForestRegressor, GradientBoostingRegressor
    from sklearn.linear_model import LinearRegression
    from xgboost import XGBRegressor
    baselines = {
        "LinearRegression": LinearRegression(),
        "RandomForest": RandomForestRegressor(n_estimators=150, random_state=config.RANDOM_STATE, n_jobs=-1),
        "GradientBoosting": GradientBoostingRegressor(random_state=config.RANDOM_STATE),
        "XGBoost": XGBRegressor(n_estimators=300, learning_rate=0.05, max_depth=4,
                                subsample=0.9, colsample_bytree=0.9,
                                random_state=config.RANDOM_STATE),
    }
    rows = []
    for name, model in baselines.items():
        model.fit(X[tr], y[tr])
        m = trainer.evaluate_model(y[va], model.predict(X[va]))
        m['model'] = name
        m['eval_period'] = 'validation_2023_2024'
        rows.append(m)
    comparison_df = pd.DataFrame(rows)
    os.makedirs('reports/metrics', exist_ok=True)
    comparison_df.to_csv('reports/metrics/model_comparison.csv', index=False)
    print(comparison_df.to_string(index=False))

    print("Step 6: Train final XGBoost on <2025, test >=2025...")
    te = modelled['date'] >= TEST_START
    trainval = modelled['date'] < TEST_START
    best_model, metrics = trainer.train_final_xgboost(
        X[trainval], y[trainval], X[te], y[te])
    print(f"Final test metrics: {metrics}")

    importance = {c: float(v) for c, v in
                  zip(feature_cols, best_model.feature_importances_)}
    extra = {
        "model_name": "XGBoost",
        "target": "next_month_water_availability_index_v2_derived_proxy",
        "feature_importance": importance,
        "training_info": {
            "input_file": INPUT,
            "rows_total": int(len(df)),
            "rows_modelled": int(len(modelled)),
            "train_rows_lt_2025": int(trainval.sum()),
            "test_rows_ge_2025": int(te.sum()),
            "validation_window": "2023-01-01..2024-12-31 (baseline comparison)",
            "test_window": ">=2025-01-01",
            "groundwater_median_fill_m": median_gw,
            "groundwater_imputed_districts": sorted(
                df.loc[df["groundwater_imputed"] == 1, "location"].unique().tolist()),
            "reservoir_note": "reservoir_storage (%) has no district series and is not a "
                              "feature; reservoir_water_level_m (NWIC SCADA, 3 districts, "
                              "2026) is stored in the DB but not used as a model feature.",
            "params": {"n_estimators": 300, "learning_rate": 0.05, "max_depth": 4,
                       "subsample": 0.9, "colsample_bytree": 0.9, "reg_lambda": 1.0,
                       "random_state": config.RANDOM_STATE},
        },
    }
    print("Step 7: Saving model + metadata...")
    trainer.save_model(best_model, metrics, feature_cols=feature_cols, extra=extra)

    modelled[['date', 'location', 'water_availability']].to_csv(
        'data/processed/water_resources_modelled_wai.csv', index=False)
    print("\nPipeline complete. Test metrics:", metrics)
    return metrics


if __name__ == "__main__":
    run_full_pipeline()
