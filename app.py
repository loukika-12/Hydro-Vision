import json
import os
import re
from datetime import datetime

import joblib
import pandas as pd
from flask import Flask, jsonify, render_template, request
from flask_caching import Cache
from flask_cors import CORS

from config.config import Config
from database.models import Alert, ModelMetric, Prediction, WaterData, db
from gis.suitability import GISSuitabilityAnalyzer
from src.alert_engine import AlertEngine
from src.feature_engineering import FeatureEngineer
from src.recommendation_engine import RecommendationEngine
from src.risk_classifier import RiskClassifier

app = Flask(__name__)
app.config.from_object(Config)
CORS(app)
cache = Cache(app, config={'CACHE_TYPE': 'SimpleCache', 'CACHE_DEFAULT_TIMEOUT': 300})
db.init_app(app)
with app.app_context():
    db.create_all()

MODEL_PATH = os.path.join(Config.MODEL_PATH, 'xgboost_water_availability.pkl')
METADATA_PATH = os.path.join(Config.MODEL_PATH, 'model_metadata.json')
try:
    model = joblib.load(MODEL_PATH)
except Exception as exc:  # app must still serve health/data without a model
    print(f"WARNING: could not load model {MODEL_PATH}: {exc}")
    model = None
risk_classifier = RiskClassifier(Config())
alert_engine = AlertEngine()
rec_engine = RecommendationEngine()
feature_eng = FeatureEngineer()
gis_analyzer = GISSuitabilityAnalyzer(Config())


def load_metadata():
    """Read metadata fresh each request so a corrupted/missing schema is
    reported by the prediction endpoint instead of silently used."""
    with open(METADATA_PATH) as fh:
        return json.load(fh)


def _slug(text: str) -> str:
    return re.sub(r'[^A-Za-z0-9]+', '_', text).strip('_')


def predict_latest(location: str):
    """Core prediction for a location. Returns (payload, status_code).

    Raises ValueError with a user-facing message for 400-class problems.
    """
    if model is None:
        raise RuntimeError("Trained model is not loaded; run src.pipeline_execution first")
    data = WaterData.query.filter_by(location=location).order_by(WaterData.date.asc()).all()
    if not data:
        raise LookupError("No data available for this location")
    df = pd.DataFrame([{
        "date": d.date,
        "rainfall": d.rainfall,
        "temperature": d.temperature,
        "humidity": d.humidity,
        "groundwater_level": d.groundwater_level,
        "groundwater_imputed": d.groundwater_imputed or 0,
        "reservoir_storage": d.reservoir_storage,
        "population": d.population,
        "water_demand": d.water_demand,
        "location": d.location,
    } for d in data])
    df_features = feature_eng.engineer_all(df)
    if df_features.empty:
        raise ValueError("Insufficient historical data to generate features")
    latest = df_features.iloc[[-1]]
    metadata = load_metadata()
    feature_cols = metadata.get("feature_columns") or []
    missing = [c for c in feature_cols if c not in latest.columns]
    if missing:
        raise ValueError(f"Feature mismatch: model expects columns not produced by feature engineering: {missing}")
    X = latest[feature_cols]
    if X.isna().any(axis=None):
        raise ValueError("Insufficient historical data to generate features")
    pred_val = float(model.predict(X)[0])
    pred_val = max(0.0, min(100.0, pred_val))
    risk = risk_classifier.classify(pred_val)
    latest_date = pd.Timestamp(df["date"].iloc[-1])
    next_month = latest_date + pd.offsets.MonthBegin(1)
    period_label = next_month.strftime("%B %Y")
    payload = {
        "location": location,
        "predicted_availability": round(pred_val, 2),
        "risk_level": risk,
        "prediction_period": period_label,
        "target_month": next_month.strftime("%Y-%m-%d"),
        "latest_data_date": latest_date.strftime("%Y-%m-%d"),
        "model": "XGBoost",
        "target_definition": metadata.get("target", "next-month WAI v2 (derived proxy)"),
        "groundwater_imputed": bool(int(latest["groundwater_imputed"].iloc[0])),
    }
    return payload, latest_date


def store_prediction_and_alert(payload, latest_date):
    """Persist prediction + (deduped) alert. Safe to call repeatedly."""
    period = payload["target_month"]
    version = "xgboost_real_v2"
    exists = Prediction.query.filter_by(
        location=payload["location"], model_version=version).filter(
        Prediction.prediction_date == pd.Timestamp(period)).first()
    if not exists:
        db.session.add(Prediction(
            prediction_date=pd.Timestamp(period),
            location=payload["location"],
            predicted_availability=payload["predicted_availability"],
            risk_level=payload["risk_level"],
            model_version=version,
        ))
    alert_dict = alert_engine.generate_alert(
        payload["location"], payload["prediction_period"],
        payload["predicted_availability"], payload["risk_level"],
        ["derived WAI from rainfall/groundwater/demand inputs"])
    if alert_dict:
        alert_id = f"ALT_{_slug(payload['location'])}_{period.replace('-', '')}_{payload['risk_level']}"
        if not db.session.get(Alert, alert_id):
            db.session.add(Alert(
                id=alert_id,
                location=payload["location"],
                risk_level=payload["risk_level"],
                predicted_value=payload["predicted_availability"],
                reason="; ".join(alert_dict["top_factors"]),
                recommended_action=alert_dict["recommended_action"],
                message=f"{alert_dict['headline']}: predicted water availability "
                        f"{payload['predicted_availability']}% ({payload['risk_level']}) "
                        f"for {payload['prediction_period']}. {alert_dict['recommended_action']}",
                status="ACTIVE",
            ))
    db.session.commit()


@app.route('/api/health', methods=['GET'])
def health():
    try:
        meta = load_metadata()
        metrics = meta.get("metrics", {})
    except Exception:
        metrics = {}
    return jsonify({
        "status": "healthy",
        "system": "HydroVision API",
        "model_loaded": model is not None,
        "model_metrics_test_holdout": metrics,
        "data_mode": "real_observations_with_labelled_estimates",
    })


@app.route('/', methods=['GET'])
def index():
    return render_template('index.html')


@app.route('/api/locations', methods=['GET'])
def get_locations():
    locations = db.session.query(WaterData.location).distinct().order_by(WaterData.location).all()
    return jsonify([loc[0] for loc in locations])


@app.route('/api/water-data/<location>', methods=['GET'])
def get_water_data(location):
    data = WaterData.query.filter_by(location=location).order_by(WaterData.date.desc()).all()
    if not data:
        return jsonify({"error": "No data available for this location"}), 404
    results = [{
        "date": d.date.isoformat(),
        "rainfall": d.rainfall,
        "temperature": d.temperature,
        "humidity": d.humidity,
        "groundwater": d.groundwater_level,
        "groundwater_level": d.groundwater_level,
        "groundwater_imputed": bool(d.groundwater_imputed),
        "reservoir": d.reservoir_storage,
        "reservoir_storage": d.reservoir_storage,
        "reservoir_water_level_m": d.reservoir_water_level_m,
        "population": d.population,
        "water_demand": d.water_demand,
        "water_demand_quality": "estimated_from_census2011_LPCD_norms",
        "availability": d.water_availability,
        "water_availability": d.water_availability,
    } for d in data]
    return jsonify(results)


@app.route('/api/prediction/<location>', methods=['GET'])
def get_prediction(location):
    try:
        payload, latest_date = predict_latest(location)
    except LookupError:
        return jsonify({"error": "No data available for this location"}), 404
    except ValueError as exc:
        return jsonify({"error": str(exc)}), 400
    except FileNotFoundError:
        return jsonify({"error": "Model metadata not found"}), 503
    except RuntimeError as exc:
        return jsonify({"error": str(exc)}), 503
    except Exception as exc:  # noqa: BLE001 - surface as 500 JSON
        return jsonify({"error": str(exc)}), 500
    try:
        store_prediction_and_alert(payload, latest_date)
    except Exception as exc:  # prediction itself succeeded; persistence is best-effort here
        app.logger.warning("Could not persist prediction for %s: %s", location, exc)
        db.session.rollback()
    return jsonify(payload)


@app.route('/api/alerts', methods=['GET'])
def get_alerts():
    alerts = Alert.query.filter_by(status='ACTIVE').order_by(Alert.created_at.desc()).all()
    out = []
    for a in alerts:
        details = risk_classifier.get_risk_details(a.risk_level or "LOW")
        out.append({
            "id": a.id,
            "location": a.location,
            "risk_level": a.risk_level,
            "severity": details.get("severity"),
            "message": a.message,
            "reason": a.reason,
            "recommended_action": a.recommended_action,
            "predicted_value": a.predicted_value,
            "created_at": a.created_at.isoformat() if a.created_at else None,
        })
    return jsonify(out)


@app.route('/api/gis/suitability', methods=['GET'])
def get_gis_suitability():
    try:
        real_path = os.path.join(Config.DATA_PROCESSED, 'gis_sites_real.csv')
        if os.path.exists(real_path):
            df_sites = pd.read_csv(real_path)
            source = "real_nwic_stations_plus_nasa_district_rainfall"
        else:
            return jsonify({"error": "Real GIS sites file not found; run "
                                     "python scripts/prepare_water_dataset.py first"}), 404
        suitability_df = gis_analyzer.analyze_region(df_sites)
        suitability_df["data_mode"] = source
        return jsonify(suitability_df.to_dict(orient='records'))
    except Exception as exc:  # noqa: BLE001
        return jsonify({"error": str(exc)}), 500


@app.route('/api/model-metrics', methods=['GET'])
def get_metrics():
    metrics = ModelMetric.query.all()
    return jsonify([{
        "model": m.model_name,
        "mae": m.mae,
        "mse": m.mse,
        "rmse": m.rmse,
        "r2": m.r2,
        "training_date": m.training_date.isoformat() if m.training_date else None,
    } for m in metrics])


@app.route('/api/feature-importance', methods=['GET'])
def get_feature_importance():
    try:
        meta = load_metadata()
        return jsonify({
            "feature_importance": meta.get("feature_importance", {}),
            "metrics": meta.get("metrics", {}),
            "target": meta.get("target"),
            "training_info": meta.get("training_info", {}),
        })
    except Exception as exc:  # noqa: BLE001
        return jsonify({"error": str(exc)}), 503


if __name__ == "__main__":
    app.run(debug=True, port=5000)
