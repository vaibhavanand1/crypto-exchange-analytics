# Delta Exchange — Revenue & Contract Analytics Pipeline

An end-to-end analytics pipeline built on Delta Exchange's public REST API. Fetches live and historical trading data, stores it in PostgreSQL, runs SQL-based analytics, forecasts next-day volume using XGBoost, and exports Tableau-ready CSVs for dashboard publishing.

---

## Project Structure

```
├── fetch_data.py              # Fetches data from Delta Exchange API → PostgreSQL
├── analytics.py               # SQL analytics layer → CSVs
├── forecast.py                # XGBoost next-day volume forecasting
├── requirements.txt           # Python dependencies
└── analytics_output/
    ├── revenue_concentration.csv
    ├── contract_type_breakdown.csv
    ├── daily_volume_trends.csv
    ├── anomaly_flags.csv
    ├── month_over_month.csv
    ├── forecasts.csv
    └── tableau/               # Tableau-ready CSVs (labeled columns, ISO dates)
        ├── revenue_concentration_tableau.csv
        ├── contract_type_breakdown_tableau.csv
        ├── daily_volume_trends_tableau.csv
        ├── anomaly_flags_tableau.csv
        ├── month_over_month_tableau.csv
        ├── forecasts_detail_tableau.csv
        ├── forecast_mae_summary_tableau.csv
        ├── tableau_data_dictionary.csv
        └── forecast_tableau_data_dictionary.csv
```

---

## What It Does

### Data Pipeline (`fetch_data.py`)
- Fetches all live contracts via paginated `/v2/products` endpoint
- Fetches live tickers (volume, OI, turnover) from `/v2/tickers`
- Fetches 90 days of daily OHLCV history for top 20 contracts by `turnover_usd` (futures + perpetuals only)
- Handles both dict and list API response formats for candles
- Cleans nested dict/list columns before PostgreSQL storage
- Stores three tables: `products`, `tickers_snapshot`, `candles_history`

### Analytics Layer (`analytics.py`)
Runs 5 SQL analytics queries, exports raw CSVs and Tableau-ready CSVs:

| View | Description |
|------|-------------|
| Revenue Concentration | Top 30 contracts by turnover with cumulative % — Pareto analysis |
| Contract Type Breakdown | Volume split across perpetuals, call/put options, move options |
| Daily Volume Trends | Daily volume + 7-day rolling average per contract |
| Anomaly Detection | Contracts where latest day volume > 2x prior 7-day average |
| Month-over-Month | MoM volume change % per contract |

### Forecasting (`forecast.py`)
- Loads `candles_history` from PostgreSQL
- Selects top 5 contracts by total historical volume
- Engineers features: volume, day of week, 7d rolling avg, 30d rolling avg, days since launch
- Trains a separate XGBoost model per contract using walk-forward validation (trains on all rows before each of the last 14 days, predicts next-day volume)
- Outputs: actual vs predicted + absolute error + % error for last 14 days
- Reports MAE per contract

### Tableau Dashboard
Interactive dashboard published on Tableau Public covering revenue concentration, contract type breakdown, volume trends, MoM change, and volume forecast.

🔗 **[View Live Dashboard](#)** ← add your Tableau Public link here

---

## Setup

### Prerequisites
- Python 3.9+
- PostgreSQL installed and running locally
- Tableau Public account (for dashboard publishing)

### 1. Clone the repo
```bash
git clone https://github.com/yourusername/delta-exchange-analytics.git
cd delta-exchange-analytics
```

### 2. Create virtual environment
```bash
python -m venv venv
source venv/bin/activate  # Mac/Linux
```

### 3. Install dependencies
```bash
pip install -r requirements.txt
```

### 4. Set up PostgreSQL
```bash
brew install postgresql@15       # Mac only
brew services start postgresql@15
createdb delta_analytics
```

### 5. Run the pipeline
```bash
# Step 1 — Fetch data from API → PostgreSQL
python fetch_data.py

# Step 2 — Run SQL analytics → export CSVs
python analytics.py

# Step 3 — Run XGBoost forecasting model
python forecast.py
```

All CSVs appear in `analytics_output/`. Tableau-ready CSVs are in `analytics_output/tableau/`.

---

## API Reference

Base URL: `https://api.india.delta.exchange`

| Endpoint | Description |
|----------|-------------|
| `GET /v2/products` | All live contracts (paginated, 500/page) |
| `GET /v2/tickers` | Live snapshot — volume, OI, turnover per contract |
| `GET /v2/history/candles` | Historical OHLCV (params: symbol, resolution, start, end as unix timestamps) |

No authentication required for these endpoints.

---

## Key Findings

- **Revenue is hyper-concentrated** — top 5 contracts drive ~80% of total turnover, stronger than the classic 80/20 rule
- **BTCUSD + ETHUSD alone = ~40%** of all trading volume
- **Perpetual futures dominate** at ~48% of revenue despite being one contract type among many
- **PAXGUSD and SLVONUSD** showed massive MoM spikes — likely driven by gold/silver macro events

---

## Tech Stack

- **Python** — data pipeline, feature engineering, ML
- **PostgreSQL** — data warehouse and SQL analytics layer
- **SQLAlchemy** — database ORM and query execution
- **XGBoost** — walk-forward next-day volume forecasting
- **Pandas** — data transformation and feature engineering
- **Tableau Public** — interactive analytics dashboard
- **Delta Exchange REST API** — live and historical market data

---

## Author

**Vaibhav Anand**
[LinkedIn](https://linkedin.com/in/vaibhavanand1) · [GitHub](https://github.com/vaibhavanand1)