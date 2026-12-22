"""Tests for the real-data integration outputs (no demo/synthetic rows)."""
import json
import unittest
from pathlib import Path

import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
PROCESSED = ROOT / "data" / "processed" / "water_resources_real_monthly.csv"
DEMO_LOCATIONS = {"Bangalore", "Chennai", "Hyderabad "}
MODEL_META = ROOT / "models" / "model_metadata.json"


class TestRealDataETL(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.df = pd.read_csv(PROCESSED, parse_dates=["date"])

    def test_real_monthly_exists_and_covers_telangana(self):
        self.assertGreater(len(self.df), 4000)
        self.assertEqual(self.df["location"].nunique(), 33)
        self.assertIn("Hyderabad", set(self.df["location"]))
        self.assertTrue(DEMO_LOCATIONS.isdisjoint(set(self.df["location"])))
        self.assertEqual(int(self.df.duplicated(["location", "date"]).sum()), 0)

    def test_weather_observations_present_reservoir_percent_honestly_null(self):
        self.assertEqual(int(self.df["rainfall"].isna().sum()), 0)
        self.assertEqual(int(self.df["temperature"].isna().sum()), 0)
        self.assertEqual(int(self.df["humidity"].isna().sum()), 0)
        # No district storage-% series exists; must stay null, never fabricated.
        self.assertTrue(self.df["reservoir_storage"].isna().all())
        # SCADA pond levels integrated for 3 districts in 2026.
        self.assertGreater(int(self.df["reservoir_water_level_m"].notna().sum()), 0)

    def test_groundwater_missing_only_for_known_districts(self):
        missing_locations = set(self.df.loc[self.df["groundwater_level"].isna(), "location"])
        self.assertEqual(missing_locations, {"Hyderabad", "Mulugu", "Yadadri Bhuvanagiri"})
        self.assertTrue(str(self.df["groundwater_quality"].iloc[0]))

    def test_demand_labelled_estimated(self):
        self.assertTrue(
            self.df["demand_quality"].str.contains("estimated", case=False).all())

    def test_sources_metadata_and_quality_report(self):
        sources = json.loads((ROOT / "data" / "metadata" / "dataset_sources.json").read_text())
        self.assertIn("weather_nasa_power", sources["datasets"])
        self.assertIn("groundwater_nwic_snapshot", sources["datasets"])
        report = json.loads((ROOT / "reports" / "data_quality_report.json").read_text())
        self.assertGreater(report["integrated"]["rows"], 4000)
        self.assertIn("finding", report["groundwater_nwic"])

    def test_model_metadata_has_actual_metrics_and_features(self):
        meta = json.loads(MODEL_META.read_text())
        self.assertIn("feature_columns", meta)
        self.assertIn("groundwater_level_lag_1", meta["feature_columns"])
        self.assertNotIn("reservoir_storage", meta["feature_columns"])
        self.assertTrue(0 <= abs(meta["metrics"]["R2"]) <= 1)
        # Guard against the old hard-coded demo claim.
        self.assertNotEqual(round(meta["metrics"]["R2"], 2), 0.96)


if __name__ == "__main__":
    unittest.main()
