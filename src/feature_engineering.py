import pandas as pd
import numpy as np


class FeatureEngineer:
    """
    Generates temporal and environmental features for water prediction.
    Prevents data leakage by using strictly historical windows.

    engineer_all() does NOT drop rows: callers decide. Training drops rows
    whose required features/target are NaN; the prediction API checks the
    latest row and returns HTTP 400 when history is insufficient.
    Lag/rolling features are only created for columns that are present
    and not entirely null (e.g. reservoir_storage is all-null in the real
    dataset and is skipped instead of poisoning every row with NaN).
    """

    SEASON_CODES = {'Winter': 0, 'Spring': 1, 'Summer': 2, 'Autumn': 3}

    def add_temporal_features(self, df: pd.DataFrame) -> pd.DataFrame:
        df = df.copy()
        if 'date' in df.columns:
            df['date'] = pd.to_datetime(df['date'])
            df['year'] = df['date'].dt.year
            df['month'] = df['date'].dt.month
            df['quarter'] = df['date'].dt.quarter
            df['season'] = df['month'].apply(
                lambda x: 'Winter' if x in [12, 1, 2]
                else 'Spring' if x in [3, 4, 5]
                else 'Summer' if x in [6, 7, 8]
                else 'Autumn'
            )
            df['season_code'] = df['season'].map(self.SEASON_CODES)
        return df

    def _usable(self, df: pd.DataFrame, col: str) -> bool:
        return col in df.columns and df[col].notna().any()

    def add_lag_features(self, df: pd.DataFrame, columns: list, lags: list) -> pd.DataFrame:
        df = df.copy()
        for col in columns:
            if not self._usable(df, col):
                continue
            for lag in lags:
                if 'location' in df.columns:
                    df[f"{col}_lag_{lag}"] = df.groupby('location')[col].shift(lag)
                else:
                    df[f"{col}_lag_{lag}"] = df[col].shift(lag)
        return df

    def add_rolling_features(self, df: pd.DataFrame, columns: list, windows: list) -> pd.DataFrame:
        df = df.copy()
        for col in columns:
            if not self._usable(df, col):
                continue
            for window in windows:
                if 'location' in df.columns:
                    df[f"{col}_roll_{window}"] = (
                        df.groupby('location')[col].transform(
                            lambda x: x.rolling(window=window).mean()))
                else:
                    df[f"{col}_roll_{window}"] = df[col].rolling(window=window).mean()
        return df

    def engineer_all(self, df: pd.DataFrame) -> pd.DataFrame:
        df = self.add_temporal_features(df)
        # Lags: rainfall keeps the original 1/3/6-month history; slower
        # variables get lag 1. Columns absent/all-null are skipped.
        if self._usable(df, 'rainfall'):
            df = self.add_lag_features(df, ['rainfall'], [1, 3, 6])
            df = self.add_rolling_features(df, ['rainfall'], [3, 6])
        for col in ['groundwater_level', 'reservoir_storage', 'temperature', 'humidity']:
            if self._usable(df, col):
                df = self.add_lag_features(df, [col], [1])
        if self._usable(df, 'temperature'):
            df = self.add_rolling_features(df, ['temperature'], [3])
        return df
