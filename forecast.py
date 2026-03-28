"""
XGBoost next-day volume forecast for top 5 contracts by total candle volume.
"""
from __future__ import annotations

import os

import numpy as np
import pandas as pd
from sqlalchemy import create_engine, inspect, text
from xgboost import XGBRegressor

PG_CONNECTION = "postgresql://localhost/delta_analytics"
engine = create_engine(PG_CONNECTION)
OUT_DIR = "analytics_output"
TABLEAU_DIR = os.path.join(OUT_DIR, "tableau")
OUT_CSV = os.path.join(OUT_DIR, "forecasts.csv")


def table_ok() -> bool:
    try:
        insp = inspect(engine)
        return "candles_history" in insp.get_table_names()
    except Exception:
        return False


def load_candles() -> pd.DataFrame:
    sql = """
        SELECT symbol, time, volume::NUMERIC AS volume
        FROM candles_history
        ORDER BY symbol, time
    """
    with engine.connect() as conn:
        return pd.read_sql_query(text(sql), conn)


def load_launch_dates() -> pd.Series:
    """symbol -> first launch_time if column exists on products."""
    try:
        insp = inspect(engine)
        if "products" not in insp.get_table_names():
            return pd.Series(dtype="datetime64[ns, UTC]")
        cols = {c["name"] for c in insp.get_columns("products")}
        if "symbol" not in cols or "launch_time" not in cols:
            return pd.Series(dtype="datetime64[ns, UTC]")
        df = pd.read_sql_query(
            text("SELECT symbol, launch_time FROM products"),
            engine,
        )
        df["launch_time"] = pd.to_datetime(df["launch_time"], utc=True, errors="coerce")
        return df.dropna(subset=["launch_time"]).drop_duplicates("symbol").set_index("symbol")["launch_time"]
    except Exception:
        return pd.Series(dtype="datetime64[ns, UTC]")


def top_n_symbols(df: pd.DataFrame, n: int = 5) -> list[str]:
    vol = df.groupby("symbol")["volume"].sum().sort_values(ascending=False)
    return vol.head(n).index.tolist()


def build_features(g: pd.DataFrame, launch: pd.Timestamp | None) -> pd.DataFrame:
    g = g.sort_values("time").copy()
    g["volume"] = pd.to_numeric(g["volume"], errors="coerce").fillna(0.0)
    g["dow"] = g["time"].dt.dayofweek.astype(float)
    g["roll7"] = g["volume"].rolling(7, min_periods=1).mean()
    g["roll30"] = g["volume"].rolling(30, min_periods=1).mean()
    if launch is not None and pd.notna(launch):
        g["days_since_launch"] = (g["time"] - launch).dt.days.clip(lower=0).astype(float)
    else:
        first = g["time"].min()
        g["days_since_launch"] = (g["time"] - first).dt.days.astype(float)
    g["y_next"] = g["volume"].shift(-1)
    return g.dropna(subset=["y_next"])


def train_and_predict_last_14(g: pd.DataFrame) -> tuple[pd.DataFrame, float]:
    """
    Train on all rows except last 14 (by time), predict those 14 next-day volumes.
    Features exclude target; predict y_next for last 14 rows using prior history only.
    """
    g = g.sort_values("time").reset_index(drop=True)
    if len(g) < 30:
        return pd.DataFrame(), float("nan")

    feature_cols = ["volume", "dow", "roll7", "roll30", "days_since_launch"]
    last_14_idx = g.index[-14:]

    preds = []
    y_true = []
    dates = []

    for i in last_14_idx:
        train = g.loc[: i - 1]
        if len(train) < 10:
            continue
        X_tr = train[feature_cols].fillna(0.0).values
        y_tr = train["y_next"].values
        row = g.loc[[i]][feature_cols].fillna(0.0).values
        model = XGBRegressor(
            n_estimators=80,
            max_depth=4,
            learning_rate=0.1,
            subsample=0.9,
            random_state=42,
            n_jobs=-1,
        )
        model.fit(X_tr, y_tr)
        pred = float(model.predict(row)[0])
        preds.append(pred)
        y_true.append(float(g.loc[i, "y_next"]))
        dates.append(g.loc[i, "time"])

    if not preds:
        return pd.DataFrame(), float("nan")

    out = pd.DataFrame(
        {
            "time": dates,
            "actual_next_day_volume": y_true,
            "predicted_next_day_volume": preds,
        }
    )
    mae = float(np.mean(np.abs(np.array(y_true) - np.array(preds))))
    return out, mae


def write_tableau_forecasts(out: pd.DataFrame, mae_by_symbol: pd.DataFrame) -> None:
    """Tableau-friendly CSVs: labeled columns, ISO dates, error metrics."""
    os.makedirs(TABLEAU_DIR, exist_ok=True)
    t = out.copy()
    t["Feature_Date"] = pd.to_datetime(t["time"], utc=True, errors="coerce").dt.strftime("%Y-%m-%d")
    t["Target_Date"] = (pd.to_datetime(t["time"], utc=True, errors="coerce") + pd.Timedelta(days=1)).dt.strftime(
        "%Y-%m-%d"
    )
    t["Abs_Error"] = (t["actual_next_day_volume"] - t["predicted_next_day_volume"]).abs()
    act = t["actual_next_day_volume"].astype(float)
    pred = t["predicted_next_day_volume"].astype(float)
    t["Pct_Error"] = np.where(
        np.abs(act) > 1e-9,
        100.0 * (act - pred) / act,
        np.nan,
    )
    t = t.rename(
        columns={
            "symbol": "Symbol",
            "actual_next_day_volume": "Actual Next Day Volume",
            "predicted_next_day_volume": "Predicted Next Day Volume",
        }
    )
    t = t.drop(columns=["time"], errors="ignore")
    cols = [
        "Symbol",
        "Feature_Date",
        "Target_Date",
        "Actual Next Day Volume",
        "Predicted Next Day Volume",
        "Abs_Error",
        "Pct_Error",
    ]
    cols = [c for c in cols if c in t.columns]
    t[cols].to_csv(os.path.join(TABLEAU_DIR, "forecasts_detail_tableau.csv"), index=False)

    if not mae_by_symbol.empty:
        mae_by_symbol.to_csv(os.path.join(TABLEAU_DIR, "forecast_mae_summary_tableau.csv"), index=False)

    pd.DataFrame(
        [
            {
                "Tableau_File": "forecasts_detail_tableau.csv",
                "Use_In_Tableau": "Actual vs predicted next-day volume (dual axis / scatter)",
                "Rows": len(out),
            },
            {
                "Tableau_File": "forecast_mae_summary_tableau.csv",
                "Use_In_Tableau": "Bar chart: MAE by contract",
                "Rows": len(mae_by_symbol),
            },
        ]
    ).to_csv(os.path.join(TABLEAU_DIR, "forecast_tableau_data_dictionary.csv"), index=False)

    print(f"[OK] Tableau forecast CSVs: ./{TABLEAU_DIR}/")


def main() -> None:
    print("Delta Exchange — forecast\n")

    if not table_ok():
        print("[FAIL] candles_history missing — run fetch_data.py first")
        raise SystemExit(1)

    os.makedirs(OUT_DIR, exist_ok=True)

    df = load_candles()
    if df.empty:
        print("[FAIL] candles_history empty")
        raise SystemExit(1)

    df["time"] = pd.to_datetime(df["time"], utc=True, errors="coerce")
    df = df.dropna(subset=["time", "symbol"])
    launches = load_launch_dates()

    symbols = top_n_symbols(df, 5)
    if not symbols:
        print("[FAIL] no symbols")
        raise SystemExit(1)

    all_rows: list[pd.DataFrame] = []
    mae_rows: list[dict] = []
    for sym in symbols:
        sub = df[df["symbol"] == sym]
        launch = launches.get(sym) if sym in launches.index else None
        feat = build_features(sub, launch)
        pred_df, mae = train_and_predict_last_14(feat)
        if pred_df.empty:
            print(f"[{sym}] MAE=n/a (insufficient rows)")
            continue
        pred_df.insert(0, "symbol", sym)
        all_rows.append(pred_df)
        mae_rows.append({"Symbol": sym, "MAE_Last_14_Next_Day": mae, "Forecast_Rows": len(pred_df)})
        print(f"[{sym}] MAE (last-14 next-day): {mae:.4f}")
        print(pred_df.head(3).to_string(index=False))

    if not all_rows:
        print("[FAIL] no forecasts produced")
        raise SystemExit(1)

    out = pd.concat(all_rows, ignore_index=True)
    out.to_csv(OUT_CSV, index=False)
    print(f"\n[OK] wrote {OUT_CSV} ({len(out)} rows)")

    mae_df = pd.DataFrame(mae_rows)
    write_tableau_forecasts(out, mae_df)


if __name__ == "__main__":
    main()
