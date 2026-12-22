"""Idempotent import of the REAL integrated dataset into the database.

Rows come from data/processed/water_resources_real_monthly.csv
(NASA POWER weather + Census 2011 population + NWIC groundwater snapshot
+ estimated demand + NWIC SCADA reservoir levels). Historical
water_availability is the derived WAI v2 computed with the saved
training-period normalisation parameters (models/preprocessing_params.json),
merged from data/processed/water_resources_modelled_wai.csv when present.

Re-running this script updates rows in place (key: location + date) and
never duplicates. ModelMetric rows are refreshed from
models/model_metadata.json (actual held-out test metrics).

Usage:  python -m database.seed        (or: python database/seed.py)
"""
import json
import os
import sys

import pandas as pd

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from config.config import Config
from database.models import ModelMetric, WaterData, db


def _num(v):
    return None if pd.isna(v) else float(v)


def seed_database(session=None):
    session = session or db.session
    processed = os.path.join(Config.DATA_PROCESSED, 'water_resources_real_monthly.csv')
    df = pd.read_csv(processed, parse_dates=['date'])
    wai_path = os.path.join(Config.DATA_PROCESSED, 'water_resources_modelled_wai.csv')
    if os.path.exists(wai_path):
        wai = pd.read_csv(wai_path, parse_dates=['date'])
        df = df.merge(wai[['date', 'location', 'water_availability']],
                      on=['date', 'location'], how='left', suffixes=('', '_derived'))
        if 'water_availability_derived' in df.columns:
            df['water_availability'] = df['water_availability_derived']
            df = df.drop(columns=['water_availability_derived'])

    # Fill any remaining WAI gaps (first lag months / last month) with the
    # same derived WAI v2, using the saved training-period normalisation.
    params_path = os.path.join(Config.MODEL_PATH, 'preprocessing_params.json')
    if os.path.exists(params_path):
        with open(params_path) as fh:
            norm_params = json.load(fh)
        from src.target_definition import WaterAvailabilityIndex
        tmp = df.copy()
        tmp['groundwater_level'] = tmp['groundwater_level'].fillna(tmp['groundwater_level'].median())
        computed = WaterAvailabilityIndex(norm_params=norm_params).calculate_wai(tmp)
        df['water_availability'] = df['water_availability'].fillna(computed)

    gw_median = df['groundwater_level'].median()
    inserted = updated = 0
    for _, row in df.iterrows():
        gw_imputed = 1 if pd.isna(row['groundwater_level']) else 0
        gw_value = float(gw_median) if gw_imputed else float(row['groundwater_level'])
        existing = session.query(WaterData).filter_by(
            location=row['location'], date=row['date']).first()
        values = dict(
            latitude=_num(row.get('latitude')), longitude=_num(row.get('longitude')),
            rainfall=_num(row.get('rainfall')), temperature=_num(row.get('temperature')),
            humidity=_num(row.get('humidity')), evaporation=_num(row.get('evaporation')),
            groundwater_level=gw_value, groundwater_imputed=gw_imputed,
            reservoir_storage=_num(row.get('reservoir_storage')),
            reservoir_water_level_m=_num(row.get('reservoir_water_level_m')),
            population=_num(row.get('population')), water_demand=_num(row.get('water_demand')),
            water_availability=_num(row.get('water_availability')),
        )
        if existing:
            for k, v in values.items():
                setattr(existing, k, v)
            updated += 1
        else:
            session.add(WaterData(date=row['date'], location=row['location'], **values))
            inserted += 1
    session.commit()
    print(f"WaterData import: {inserted} inserted, {updated} updated, total rows={len(df)}")

    meta_path = os.path.join(Config.MODEL_PATH, 'model_metadata.json')
    if os.path.exists(meta_path):
        with open(meta_path) as fh:
            meta = json.load(fh)
        m = meta.get('metrics', {})
        session.query(ModelMetric).filter_by(model_name='XGBoost').delete()
        session.add(ModelMetric(model_name='XGBoost', mae=m.get('MAE'), mse=m.get('MSE'),
                                rmse=m.get('RMSE'), r2=m.get('R2')))
        session.commit()
        print(f"ModelMetric refreshed from model_metadata.json: {m}")
    return inserted, updated


def generate_predictions_and_alerts():
    """Run the production prediction for every location; store Prediction
    and deduped Alert rows (same code path as GET /api/prediction/<loc>)."""
    from app import predict_latest, store_prediction_and_alert
    from database.models import Alert, Prediction

    # Refresh: drop previously generated predictions/alerts so a threshold
    # or model change cannot leave stale alerts behind.
    db.session.query(Prediction).delete()
    db.session.query(Alert).filter(Alert.id.like('ALT_%')).delete()
    db.session.commit()

    locations = [loc[0] for loc in db.session.query(WaterData.location).distinct().all()]
    ok = failed = 0
    for loc in locations:
        try:
            payload, latest_date = predict_latest(loc)
            store_prediction_and_alert(payload, latest_date)
            ok += 1
            print(f"  {loc}: {payload['predicted_availability']}% {payload['risk_level']} "
                  f"({payload['prediction_period']})")
        except Exception as exc:  # noqa: BLE001
            failed += 1
            print(f"  {loc}: FAILED {exc}")
    print(f"Predictions generated for {ok} locations, {failed} failed")
    return ok, failed


if __name__ == "__main__":
    from app import app
    with app.app_context():
        db.create_all()
        seed_database()
        generate_predictions_and_alerts()
    print("Database seeded successfully!")
