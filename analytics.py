"""
Delta Exchange — SQL analytics to CSV (tickers + candles).
"""
from __future__ import annotations

import os

import pandas as pd
from sqlalchemy import create_engine, inspect, text

# ─────────────────────────────────────────
# CONFIGURATION
# ─────────────────────────────────────────
PG_CONNECTION = "postgresql://localhost/delta_analytics"
engine = create_engine(PG_CONNECTION)
OUT_DIR = "analytics_output"
TABLEAU_DIR = os.path.join(OUT_DIR, "tableau")


def _iso_date_series(s: pd.Series) -> pd.Series:
    if s.empty:
        return s
    dt = pd.to_datetime(s, utc=True, errors="coerce")
    return dt.dt.strftime("%Y-%m-%d")


def write_tableau_analytics(
    concentration_df: pd.DataFrame,
    breakdown_df: pd.DataFrame,
    trends_df: pd.DataFrame,
    anomaly_df: pd.DataFrame,
    mom_df: pd.DataFrame,
) -> None:
    """Extra CSVs for Tableau: clear labels, ISO dates, under analytics_output/tableau/."""
    os.makedirs(TABLEAU_DIR, exist_ok=True)

    if not concentration_df.empty:
        t = concentration_df.copy()
        t = t.rename(
            columns={
                "symbol": "Symbol",
                "contract_type": "Contract Type",
                "turnover_usd": "Turnover USD",
                "volume": "Volume",
                "pct_of_total": "Pct of Total",
                "cumulative_pct": "Cumulative Pct",
            }
        )
        t.to_csv(os.path.join(TABLEAU_DIR, "revenue_concentration_tableau.csv"), index=False)

    if not breakdown_df.empty:
        t = breakdown_df.rename(
            columns={
                "contract_type": "Contract Type",
                "num_contracts": "Num Contracts",
                "total_turnover_usd": "Total Turnover USD",
                "avg_turnover_usd": "Avg Turnover USD",
                "pct_of_total": "Pct of Total",
            }
        )
        t.to_csv(os.path.join(TABLEAU_DIR, "contract_type_breakdown_tableau.csv"), index=False)

    if not trends_df.empty:
        t = trends_df.copy()
        if "date" in t.columns:
            t["Date"] = _iso_date_series(t["date"])
            t = t.drop(columns=["date"])
        t = t.rename(
            columns={
                "symbol": "Symbol",
                "volume": "Volume",
                "close_price": "Close Price",
                "rolling_7d_avg_volume": "Rolling 7D Avg Volume",
                "rolling_7d_avg_price": "Rolling 7D Avg Price",
            }
        )
        cols = ["Symbol", "Date", "Volume", "Close Price", "Rolling 7D Avg Volume", "Rolling 7D Avg Price"]
        cols = [c for c in cols if c in t.columns]
        t[cols].to_csv(os.path.join(TABLEAU_DIR, "daily_volume_trends_tableau.csv"), index=False)

    if not anomaly_df.empty:
        t = anomaly_df.copy()
        if "date" in t.columns:
            t["Date"] = _iso_date_series(t["date"])
            t = t.drop(columns=["date"])
        t = t.rename(
            columns={
                "symbol": "Symbol",
                "todays_volume": "Latest Day Volume",
                "prev_7d_avg_volume": "Prior 7D Avg Volume",
                "volume_spike_ratio": "Volume Spike Ratio",
            }
        )
        t.to_csv(os.path.join(TABLEAU_DIR, "anomaly_flags_tableau.csv"), index=False)

    if not mom_df.empty:
        t = mom_df.rename(
            columns={
                "symbol": "Symbol",
                "current_month_volume": "Current Month Volume",
                "prev_month_volume": "Prior Month Volume",
                "mom_change_pct": "MoM Change Pct",
            }
        )
        t.to_csv(os.path.join(TABLEAU_DIR, "month_over_month_tableau.csv"), index=False)

    index_rows = [
        {
            "Tableau_File": "revenue_concentration_tableau.csv",
            "Use_In_Tableau": "80/20 turnover concentration",
            "Rows": len(concentration_df),
        },
        {
            "Tableau_File": "contract_type_breakdown_tableau.csv",
            "Use_In_Tableau": "Futures vs options vs perpetuals mix",
            "Rows": len(breakdown_df),
        },
        {
            "Tableau_File": "daily_volume_trends_tableau.csv",
            "Use_In_Tableau": "Line charts: volume & 7D rolling by contract",
            "Rows": len(trends_df),
        },
        {
            "Tableau_File": "anomaly_flags_tableau.csv",
            "Use_In_Tableau": "Highlight contracts with volume spikes",
            "Rows": len(anomaly_df),
        },
        {
            "Tableau_File": "month_over_month_tableau.csv",
            "Use_In_Tableau": "MoM volume change by contract",
            "Rows": len(mom_df),
        },
    ]
    pd.DataFrame(index_rows).to_csv(
        os.path.join(TABLEAU_DIR, "tableau_data_dictionary.csv"), index=False
    )

    print(f"[OK] Tableau-ready CSVs: ./{TABLEAU_DIR}/")


def table_columns(table: str) -> set[str]:
    try:
        insp = inspect(engine)
        return {c["name"] for c in insp.get_columns(table)}
    except Exception:
        return set()


def run_query(sql: str) -> pd.DataFrame:
    with engine.connect() as conn:
        return pd.read_sql_query(text(sql), conn)


def require_columns(table: str, needed: list[str]) -> bool:
    have = table_columns(table)
    if not have:
        print(f"[FAIL] table '{table}' not found or empty metadata")
        return False
    missing = [c for c in needed if c not in have]
    if missing:
        print(f"[FAIL] '{table}' missing columns: {missing} (have: {sorted(have)})")
        return False
    return True


# ─────────────────────────────────────────
# ANALYTICS 1 — REVENUE CONCENTRATION
# ─────────────────────────────────────────
def revenue_concentration() -> pd.DataFrame:
    sql = """
        SELECT
            symbol,
            COALESCE(contract_type, '') AS contract_type,
            ROUND(turnover_usd::NUMERIC, 2) AS turnover_usd,
            ROUND(volume::NUMERIC, 2) AS volume,
            ROUND(
                100.0 * turnover_usd::NUMERIC
                / NULLIF(SUM(turnover_usd::NUMERIC) OVER (), 0),
                2
            ) AS pct_of_total,
            ROUND(
                SUM(turnover_usd::NUMERIC) OVER (
                    ORDER BY turnover_usd::NUMERIC DESC
                    ROWS BETWEEN UNBOUNDED PRECEDING AND CURRENT ROW
                ) * 100.0
                / NULLIF(SUM(turnover_usd::NUMERIC) OVER (), 0),
                2
            ) AS cumulative_pct
        FROM tickers_snapshot
        WHERE turnover_usd::NUMERIC > 0
        ORDER BY turnover_usd::NUMERIC DESC
        LIMIT 30
    """
    df = run_query(sql)
    print("\n[1] REVENUE CONCENTRATION (top 30)")
    print(f"    rows={len(df)}")
    if not df.empty:
        print(df.head(8).to_string(index=False))
    return df


# ─────────────────────────────────────────
# ANALYTICS 2 — CONTRACT TYPE BREAKDOWN
# ─────────────────────────────────────────
def contract_type_breakdown() -> pd.DataFrame:
    sql = """
        SELECT
            contract_type,
            COUNT(*) AS num_contracts,
            ROUND(SUM(turnover_usd::NUMERIC), 2) AS total_turnover_usd,
            ROUND(AVG(turnover_usd::NUMERIC), 2) AS avg_turnover_usd,
            ROUND(
                100.0 * SUM(turnover_usd::NUMERIC)
                / NULLIF(SUM(SUM(turnover_usd::NUMERIC)) OVER (), 0),
                2
            ) AS pct_of_total
        FROM tickers_snapshot
        WHERE turnover_usd::NUMERIC > 0
        GROUP BY contract_type
        ORDER BY total_turnover_usd DESC
    """
    df = run_query(sql)
    print("\n[2] CONTRACT TYPE BREAKDOWN")
    print(f"    rows={len(df)}")
    if not df.empty:
        print(df.to_string(index=False))
    return df


# ─────────────────────────────────────────
# ANALYTICS 3 — DAILY VOLUME + 7D ROLLING
# ─────────────────────────────────────────
def daily_volume_trends() -> pd.DataFrame:
    sql = """
        WITH daily AS (
            SELECT
                symbol,
                DATE(time) AS date,
                SUM(volume::NUMERIC) AS volume,
                AVG(close::NUMERIC) AS close_price
            FROM candles_history
            GROUP BY symbol, DATE(time)
        )
        SELECT
            symbol,
            date,
            ROUND(volume, 2) AS volume,
            ROUND(close_price, 2) AS close_price,
            ROUND(
                AVG(volume) OVER (
                    PARTITION BY symbol
                    ORDER BY date
                    ROWS BETWEEN 6 PRECEDING AND CURRENT ROW
                ),
                2
            ) AS rolling_7d_avg_volume,
            ROUND(
                AVG(close_price) OVER (
                    PARTITION BY symbol
                    ORDER BY date
                    ROWS BETWEEN 6 PRECEDING AND CURRENT ROW
                ),
                2
            ) AS rolling_7d_avg_price
        FROM daily
        ORDER BY symbol, date DESC
    """
    df = run_query(sql)
    n_sym = df["symbol"].nunique() if not df.empty and "symbol" in df.columns else 0
    print("\n[3] DAILY VOLUME TRENDS")
    print(f"    rows={len(df)}, symbols={n_sym}")
    if not df.empty:
        print(df.head(15).to_string(index=False))
    return df


# ─────────────────────────────────────────
# ANALYTICS 4 — ANOMALIES (latest day vs prior 7d avg)
# ─────────────────────────────────────────
def anomaly_detection() -> pd.DataFrame:
    sql = """
        WITH daily AS (
            SELECT
                symbol,
                DATE(time) AS date,
                SUM(volume::NUMERIC) AS volume
            FROM candles_history
            GROUP BY symbol, DATE(time)
        ),
        rolling AS (
            SELECT
                symbol,
                date,
                volume,
                AVG(volume) OVER (
                    PARTITION BY symbol
                    ORDER BY date
                    ROWS BETWEEN 7 PRECEDING AND 1 PRECEDING
                ) AS prev_7d_avg
            FROM daily
        ),
        latest AS (
            SELECT *,
                RANK() OVER (PARTITION BY symbol ORDER BY date DESC) AS rn
            FROM rolling
        )
        SELECT
            symbol,
            date,
            ROUND(volume, 2) AS todays_volume,
            ROUND(prev_7d_avg, 2) AS prev_7d_avg_volume,
            ROUND(volume / NULLIF(prev_7d_avg, 0), 2) AS volume_spike_ratio
        FROM latest
        WHERE rn = 1
          AND prev_7d_avg IS NOT NULL
          AND volume > 2 * NULLIF(prev_7d_avg, 0)
        ORDER BY volume_spike_ratio DESC NULLS LAST
    """
    df = run_query(sql)
    print("\n[4] ANOMALY DETECTION (latest > 2x prior-7d avg)")
    print(f"    rows={len(df)}")
    if not df.empty:
        print(df.to_string(index=False))
    return df


# ─────────────────────────────────────────
# ANALYTICS 5 — MONTH-OVER-MONTH
# ─────────────────────────────────────────
def month_over_month() -> pd.DataFrame:
    sql = """
        WITH monthly AS (
            SELECT
                symbol,
                TO_CHAR(time, 'YYYY-MM') AS month,
                SUM(volume::NUMERIC) AS monthly_volume
            FROM candles_history
            GROUP BY symbol, TO_CHAR(time, 'YYYY-MM')
        ),
        ranked AS (
            SELECT *,
                RANK() OVER (PARTITION BY symbol ORDER BY month DESC) AS rn
            FROM monthly
        ),
        current_month AS (
            SELECT symbol, monthly_volume AS curr_vol FROM ranked WHERE rn = 1
        ),
        previous_month AS (
            SELECT symbol, monthly_volume AS prev_vol FROM ranked WHERE rn = 2
        )
        SELECT
            c.symbol,
            ROUND(c.curr_vol, 2) AS current_month_volume,
            ROUND(p.prev_vol, 2) AS prev_month_volume,
            ROUND(
                100.0 * (c.curr_vol - p.prev_vol) / NULLIF(p.prev_vol, 0),
                2
            ) AS mom_change_pct
        FROM current_month c
        JOIN previous_month p ON c.symbol = p.symbol
        ORDER BY mom_change_pct DESC NULLS LAST
    """
    df = run_query(sql)
    print("\n[5] MONTH-OVER-MONTH VOLUME")
    print(f"    rows={len(df)}")
    if not df.empty:
        print(df.head(20).to_string(index=False))
    return df


# ─────────────────────────────────────────
# MAIN
# ─────────────────────────────────────────
if __name__ == "__main__":
    print("Delta Exchange — analytics\n")

    os.makedirs(OUT_DIR, exist_ok=True)

    if not require_columns(
        "tickers_snapshot", ["symbol", "contract_type", "turnover_usd", "volume"]
    ):
        raise SystemExit(1)
    if not require_columns("candles_history", ["symbol", "time", "volume", "close"]):
        raise SystemExit(1)

    concentration_df = revenue_concentration()
    breakdown_df = contract_type_breakdown()
    trends_df = daily_volume_trends()
    anomaly_df = anomaly_detection()
    mom_df = month_over_month()

    concentration_df.to_csv(os.path.join(OUT_DIR, "revenue_concentration.csv"), index=False)
    breakdown_df.to_csv(os.path.join(OUT_DIR, "contract_type_breakdown.csv"), index=False)
    trends_df.to_csv(os.path.join(OUT_DIR, "daily_volume_trends.csv"), index=False)
    anomaly_df.to_csv(os.path.join(OUT_DIR, "anomaly_flags.csv"), index=False)
    mom_df.to_csv(os.path.join(OUT_DIR, "month_over_month.csv"), index=False)

    print(f"\n[OK] CSVs written to ./{OUT_DIR}/")
    write_tableau_analytics(
        concentration_df, breakdown_df, trends_df, anomaly_df, mom_df
    )
