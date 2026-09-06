import time
from datetime import datetime, timedelta

import pandas as pd
import requests
from sqlalchemy import create_engine

BASE_URL = "https://api.india.delta.exchange"
HEADERS = {"Accept": "application/json"}
# local postgres, no password on my machine
PG_CONNECTION = "postgresql://localhost/delta_analytics"
engine = create_engine(PG_CONNECTION)


def clean_df(df):
    """postgres chokes on dict/list cells, so stringify those columns"""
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


def get_json(url, params=None, timeout=60):
    try:
        r = requests.get(url, params=params or {}, headers=HEADERS, timeout=timeout)
        r.raise_for_status()
        data = r.json()
        if isinstance(data, dict) and data.get("success") is False:
            print(f"[FAIL] API success=false {url}: {str(data.get('error', data))[:500]}")
            return None
        return data
    except requests.RequestException as e:
        print(f"[FAIL] HTTP error {url}: {e}")
        return None
    except ValueError as e:
        print(f"[FAIL] JSON decode {url}: {e}")
        return None


def fetch_products():
    all_rows = []
    after = None
    page = 0
    max_pages = 50  # they paginate at 500/page, this is just a hard stop

    while page < max_pages:
        params = {"states": "live", "page_size": 500}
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
        print(f"[OK] products page {page}: +{len(batch)} rows (total {len(all_rows)})")
        if not after:
            break
    else:
        print("[FAIL] products: hit max_pages, check if pagination broke")

    df = pd.DataFrame(all_rows)
    if df.empty:
        print("[FAIL] no products returned")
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
    print(f"[OK] products fetched: {len(df)} rows")
    return df


def fetch_tickers():
    data = get_json(f"{BASE_URL}/v2/tickers")
    if not isinstance(data, dict):
        return pd.DataFrame()
    rows = data.get("result") or []
    df = pd.DataFrame(rows)
    if df.empty:
        print("[FAIL] no tickers returned")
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
    df = df[cols].copy()
    df["fetched_at"] = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    print(f"[OK] tickers fetched: {len(df)} rows")
    return df


def fetch_candles(symbol, days_back=90, resolution="1d"):
    end = int(datetime.now().timestamp())
    start = int((datetime.now() - timedelta(days=days_back)).timestamp())
    params = {"symbol": symbol, "resolution": resolution, "start": start, "end": end}
    data = get_json(f"{BASE_URL}/v2/history/candles", params=params)
    if not isinstance(data, dict):
        return pd.DataFrame()
    raw = data.get("result")
    if not raw:
        return pd.DataFrame()

    # candles endpoint sometimes returns rows as lists, sometimes as dicts
    if isinstance(raw[0], (list, tuple)):
        df = pd.DataFrame(raw, columns=["time", "open", "high", "low", "close", "volume"])
    else:
        df = pd.DataFrame(raw)
    if df.empty:
        return df

    colmap = {c.lower(): c for c in df.columns}
    for need in ("time", "open", "high", "low", "close", "volume"):
        if need not in df.columns:
            for k, v in colmap.items():
                if k == need:
                    df = df.rename(columns={v: need})
                    break

    keep = [c for c in ("time", "open", "high", "low", "close", "volume") if c in df.columns]
    if not keep:
        print(f"[FAIL] {symbol}: unexpected candle columns {list(df.columns)}")
        return pd.DataFrame()

    df = df[keep].copy()
    if "time" in df.columns:
        t = df["time"]
        if pd.api.types.is_numeric_dtype(t):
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


def fetch_top_contracts_history(tickers_df, top_n=20, days_back=90):
    if tickers_df.empty:
        print("[FAIL] tickers empty; skip candles")
        return pd.DataFrame()

    if "turnover_usd" not in tickers_df.columns:
        print("[FAIL] tickers missing turnover_usd")
        return pd.DataFrame()

    td = tickers_df.copy()
    td["turnover_usd"] = pd.to_numeric(td["turnover_usd"], errors="coerce").fillna(0)

    if "contract_type" in td.columns:
        filtered = td.loc[td["contract_type"].isin(["futures", "perpetual_futures"])]
    else:
        print("[FAIL] contract_type missing — using all tickers")
        filtered = td

    if filtered.empty:
        print("[FAIL] no rows after futures filter")
        return pd.DataFrame()

    if "symbol" not in filtered.columns:
        print("[FAIL] tickers missing symbol")
        return pd.DataFrame()

    top_contracts = filtered.nlargest(top_n, "turnover_usd")["symbol"].tolist()
    print(f"[OK] fetching {days_back}d candles for top {len(top_contracts)} symbols")

    all_candles = []
    for symbol in top_contracts:
        try:
            cdf = fetch_candles(symbol, days_back=days_back)
            if not cdf.empty:
                all_candles.append(cdf)
                print(f"[OK]   {symbol}: {len(cdf)} rows")
            else:
                print(f"[FAIL]   {symbol}: no candles")
        except Exception as e:
            print(f"[FAIL]   {symbol}: {e}")
        time.sleep(0.3)  # don't hammer the candles endpoint

    if not all_candles:
        return pd.DataFrame()
    return pd.concat(all_candles, ignore_index=True)


def store_to_postgres(products_df, tickers_df, candles_df):
    products_df = clean_df(products_df)
    tickers_df = clean_df(tickers_df)
    candles_df = clean_df(candles_df)

    try:
        products_df.to_sql("products", engine, if_exists="replace", index=False)
        tickers_df.to_sql("tickers_snapshot", engine, if_exists="replace", index=False)
        candles_df.to_sql("candles_history", engine, if_exists="replace", index=False)
    except Exception as e:
        print(f"[FAIL] PostgreSQL write: {e}")
        raise

    print("[OK] stored tables: products, tickers_snapshot, candles_history")
    print(f"       products:         {len(products_df)} rows")
    print(f"       tickers_snapshot: {len(tickers_df)} rows")
    print(f"       candles_history:  {len(candles_df)} rows")


if __name__ == "__main__":
    print("fetch_data\n")

    products_df = fetch_products()
    tickers_df = fetch_tickers()
    candles_df = fetch_top_contracts_history(tickers_df, top_n=20, days_back=90)

    if not tickers_df.empty:
        store_to_postgres(products_df, tickers_df, candles_df)
    else:
        print("[FAIL] aborting store: no tickers")

    if not tickers_df.empty and "turnover_usd" in tickers_df.columns:
        print("\nTop 5 by turnover_usd:")
        t = tickers_df.copy()
        t["turnover_usd"] = pd.to_numeric(t["turnover_usd"], errors="coerce")
        show = [c for c in ("symbol", "contract_type", "turnover_usd", "oi_value_usd") if c in t.columns]
        print(t.nlargest(5, "turnover_usd")[show].to_string(index=False))
