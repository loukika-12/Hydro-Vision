import os
from dotenv import load_dotenv

load_dotenv()

BASE_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
# SQLite needs its directory to exist on a fresh clone.
os.makedirs(os.path.join(BASE_DIR, 'instance'), exist_ok=True)


class Config:
    SECRET_KEY = os.environ.get('SECRET_KEY', 'hydro-vision-secret-key')
    # Local development: SQLite. Deployment: set DATABASE_URL, e.g.
    # postgresql://user:password@host:5432/hydrovision
    SQLALCHEMY_DATABASE_URI = os.environ.get(
        'DATABASE_URL', 'sqlite:///' + os.path.join(BASE_DIR, 'instance', 'hydrovision.db'))
    SQLALCHEMY_TRACK_MODIFICATIONS = False

    BASE_DIR = BASE_DIR
    DATA_RAW = os.path.join(BASE_DIR, 'data', 'raw')
    DATA_PROCESSED = os.path.join(BASE_DIR, 'data', 'processed')
    DATA_FEATURES = os.path.join(BASE_DIR, 'data', 'features')
    MODEL_PATH = os.path.join(BASE_DIR, 'models')
    REPORT_PATH = os.path.join(BASE_DIR, 'reports')

    PRIMARY_MODEL = 'xgboost'
    RANDOM_STATE = 42

    GIS_CONFIG_PATH = os.path.join(BASE_DIR, 'gis', 'config.json')
    RISK_THRESHOLDS_PATH = os.path.join(BASE_DIR, 'config', 'risk_thresholds.json')
