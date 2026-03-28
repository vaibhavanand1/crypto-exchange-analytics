"""
Delta Exchange — fetch products, tickers, and 90d daily candles for top contracts.
"""
from __future__ import annotations

import time
from datetime import datetime, timedelta

import pandas as pd
import requests
from sqlalchemy import create_engine

# ─────────────────────────────────────────
# CONFIGURATION
# ─────────────────────────────────────────
BASE_URL = "https://api.india.delta.exchange"
HEADERS = {"Accept": "application/json"}
PG_CONNECTION = "postgresql://localhost/delta_analytics"
engine = create_engine(PG_CONNECTION)


def _log_ok(msg: str) -> None:
    print(f"[OK] {msg}")


def _log_fail(msg: str) -> None:
    print(f"[FAIL] {msg}")


def clean_df(df: pd.DataFrame) -> pd.DataFrame:
    """Convert dict/list columns to strings for PostgreSQL."""
    if df.empty:
        return df
    df = df.copy()
    for col in df.columns:
        try:
            if df[col].apply(lambda x: isinstance(x, (dict, list))).any():
                df[col] = df[col].astype(str)
        except Exception:
            df[col] = df[col].astype(str)
    return df


def get_json(url: str, params: dict | None = None, timeout: int = 60) -> dict | list | None:
    try:
        r = requests.get(url, params=params or {}, headers=HEADERS, timeout=timeout)
        r.raise_for_status()
        data = r.json()
        if isinstance(data, dict) and data.get("success") is False:
            err = data.get("error", data)
            _log_fail(f"API success=false {url}: {str(err)[:500]}")
            return None
        return data
    except requests.RequestException as e:
        _log_fail(f"HTTP error {url}: {e}")
        return None
    except ValueError as e:
        _log_fail(f"JSON decode {url}: {e}")
        return None


# ─────────────────────────────────────────
# 1. PRODUCTS (paginated)
# ─────────────────────────────────────────
def fetch_products() -> pd.DataFrame:
    all_rows: list = []
    after: str | None = None
    page = 0
    max_pages = 50  # safety: ~25k products at 500/page
    while page < max_pages:
        params: dict = {"states": "live", "page_size": 500}
        if after:
            params["after"] = after
        data = get_json(f"{BASE_URL}/v2/products", params=params)
        if not isinstance(data, dict):
            break
        batch = data.get("result") or []
        if not batch:
            break
        all_rows.extend(batch)
        meta = data.get("meta") or {}
        after = meta.get("after")
        page += 1
        _log_ok(f"products page {page}: +{len(batch)} rows (total {len(all_rows)})")
        if not after:
            break
    else:
        _log_fail("products: stopped at max_pages (pagination safety)")

    df = pd.DataFrame(all_rows)
    if df.empty:
        _log_fail("no products returned")
        return df

    want = [
        "id",
        "symbol",
        "contract_type",
        "underlying_asset",
        "launch_time",
        "settlement_time",
        "description",
    ]
    cols = [c for c in want if c in df.columns]
    df = df[cols]
    _log_ok(f"products fetched: {len(df)} rows, columns={cols}")
    return df


# ─────────────────────────────────────────
# 2. TICKERS
# ─────────────────────────────────────────
def fetch_tickers() -> pd.DataFrame:
    data = get_json(f"{BASE_URL}/v2/tickers")
    if not isinstance(data, dict):
        return pd.DataFrame()
    rows = data.get("result") or []
    df = pd.DataFrame(rows)
    if df.empty:
        _log_fail("no tickers returned")
        return df

    want = [
        "symbol",
        "contract_type",
        "turnover_usd",
        "volume",
        "oi_value_usd",
        "close",
        "high",
        "low",
        "open",
        "timestamp",
        "product_id",
    ]
    cols = [c for c in want if c in df.columns]
    df = df[cols]
    df = df.copy()
    df["fetched_at"] = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    _log_ok(f"tickers fetched: {len(df)} rows")
    return df


# ─────────────────────────────────────────
# 3. CANDLES (single symbol)
# ─────────────────────────────────────────
def fetch_candles(symbol: str, days_back: int = 90, resolution: str = "1d") -> pd.DataFrame:
    end = int(datetime.now().timestamp())
    start = int((datetime.now() - timedelta(days=days_back)).timestamp())
    params = {"symbol": symbol, "resolution": resolution, "start": start, "end": end}
    data = get_json(f"{BASE_URL}/v2/history/candles", params=params)
    if not isinstance(data, dict):
        return pd.DataFrame()
    raw = data.get("result")
    if not raw:
        return pd.DataFrame()

    # API returns list[dict]; older clients assumed list[list] — handle both
    if isinstance(raw[0], (list, tuple)):
        df = pd.DataFrame(raw, columns=["time", "open", "high", "low", "close", "volume"])
    else:
        df = pd.DataFrame(raw)
    if df.empty:
        return df

    # Normalize expected OHLCV names
    colmap = {c.lower(): c for c in df.columns}
    for need in ("time", "open", "high", "low", "close", "volume"):
        if need not in df.columns:
            # try case-insensitive
            for k, v in colmap.items():
                if k == need:
                    df = df.rename(columns={v: need})
                    break
    keep = [c for c in ("time", "open", "high", "low", "close", "volume") if c in df.columns]
    if not keep:
        _log_fail(f"{symbol}: unexpected candle columns {list(df.columns)}")
        return pd.DataFrame()

    df = df[keep].copy()
    if "time" in df.columns:
        t = df["time"]
        if pd.api.types.is_numeric_dtype(t):
            # ms vs s heuristic (Delta uses unix seconds)
            mx = float(t.max()) if len(t) else 0
            unit = "ms" if mx > 1e12 else "s"
            df["time"] = pd.to_datetime(df["time"], unit=unit, utc=True)
        else:
            df["time"] = pd.to_datetime(df["time"], utc=True, errors="coerce")
    for c in ("open", "high", "low", "close", "volume"):
        if c in df.columns:
            df[c] = pd.to_numeric(df[c], errors="coerce")

    df["symbol"] = symbol
    return df


# ─────────────────────────────────────────
# 4. TOP-N FUTURES / PERPETUALS — CANDLE HISTORY
# ─────────────────────────────────────────
def fetch_top_contracts_history(tickers_df: pd.DataFrame, top_n: int = 20, days_back: int = 90) -> pd.DataFrame:
    if tickers_df.empty:
        _log_fail("tickers empty; skip candles")
        return pd.DataFrame()

    if "turnover_usd" not in tickers_df.columns:
        _log_fail("tickers missing turnover_usd")
        return pd.DataFrame()

    td = tickers_df.copy()
    td["turnover_usd"] = pd.to_numeric(td["turnover_usd"], errors="coerce").fillna(0)

    if "contract_type" in td.columns:
        mask = td["contract_type"].isin(["futures", "perpetual_futures"])
        filtered = td.loc[mask]
    else:
        _log_fail("contract_type missing — using all tickers (not ideal)")
        filtered = td

    if filtered.empty:
        _log_fail("no rows after futures filter")
        return pd.DataFrame()

    if "symbol" not in filtered.columns:
        _log_fail("tickers missing symbol")
        return pd.DataFrame()

    top_contracts = filtered.nlargest(top_n, "turnover_usd")["symbol"].tolist()
    _log_ok(f"fetching {days_back}d candles for top {len(top_contracts)} symbols (by turnover_usd)")

    all_candles: list[pd.DataFrame] = []
    for symbol in top_contracts:
        try:
            cdf = fetch_candles(symbol, days_back=days_back)
            if not cdf.empty:
                all_candles.append(cdf)
                _log_ok(f"  {symbol}: {len(cdf)} rows")
            else:
                _log_fail(f"  {symbol}: no candles")
        except Exception as e:
            _log_fail(f"  {symbol}: {e}")
        time.sleep(0.3)

    if not all_candles:
        return pd.DataFrame()
    return pd.concat(all_candles, ignore_index=True)


# ─────────────────────────────────────────
# 5. STORE
# ─────────────────────────────────────────
def store_to_postgres(products_df: pd.DataFrame, tickers_df: pd.DataFrame, candles_df: pd.DataFrame) -> None:
    products_df = clean_df(products_df)
    tickers_df = clean_df(tickers_df)
    candles_df = clean_df(candles_df)

    try:
        products_df.to_sql("products", engine, if_exists="replace", index=False)
        tickers_df.to_sql("tickers_snapshot", engine, if_exists="replace", index=False)
        candles_df.to_sql("candles_history", engine, if_exists="replace", index=False)
    except Exception as e:
        _log_fail(f"PostgreSQL write: {e}")
        raise

    _log_ok("stored tables: products, tickers_snapshot, candles_history")
    print(f"       products:         {len(products_df)} rows")
    print(f"       tickers_snapshot: {len(tickers_df)} rows")
    print(f"       candles_history:  {len(candles_df)} rows")


# ─────────────────────────────────────────
# MAIN
# ─────────────────────────────────────────
if __name__ == "__main__":
    print("Delta Exchange — fetch_data\n")

    products_df = fetch_products()
    tickers_df = fetch_tickers()
    candles_df = fetch_top_contracts_history(tickers_df, top_n=20, days_back=90)

    if not tickers_df.empty:
        store_to_postgres(products_df, tickers_df, candles_df)
    else:
        _log_fail("aborting store: no tickers")

    if not tickers_df.empty and "turnover_usd" in tickers_df.columns:
        print("\nTop 5 by turnover_usd (snapshot):")
        t = tickers_df.copy()
        t["turnover_usd"] = pd.to_numeric(t["turnover_usd"], errors="coerce")
        show = [c for c in ("symbol", "contract_type", "turnover_usd", "oi_value_usd") if c in t.columns]
        print(t.nlargest(5, "turnover_usd")[show].to_string(index=False))
