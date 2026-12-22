"""Minimal, idempotent migration for pre-existing databases.

db.create_all() creates missing tables but does not add columns to
existing tables. This script adds the columns introduced with the
real-data integration (WaterData.groundwater_imputed,
WaterData.reservoir_water_level_m, Alert.predicted_value / reason /
recommended_action) when they are missing. Safe to run repeatedly
against SQLite or PostgreSQL (via DATABASE_URL).

Usage:  python scripts/apply_migrations.py
"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from sqlalchemy import inspect, text

from config.config import Config
from database.models import db

ADDITIONS = {
    "water_data": [
        ("groundwater_imputed", "INTEGER DEFAULT 0"),
        ("reservoir_water_level_m", "FLOAT"),
    ],
    "alerts": [
        ("predicted_value", "FLOAT"),
        ("reason", "TEXT"),
        ("recommended_action", "TEXT"),
    ],
}


def main() -> None:
    from app import app  # noqa: F401  (configures db with DATABASE_URL)

    with app.app_context():
        db.create_all()
        inspector = inspect(db.engine)
        for table, columns in ADDITIONS.items():
            if not inspector.has_table(table):
                continue
            existing = {c["name"] for c in inspector.get_columns(table)}
            for name, ddl_type in columns:
                if name not in existing:
                    db.session.execute(
                        text(f'ALTER TABLE {table} ADD COLUMN {name} {ddl_type}'))
                    print(f"added {table}.{name}")
                else:
                    print(f"present {table}.{name}")
        db.session.commit()
    print("Migrations applied.")


if __name__ == "__main__":
    main()
