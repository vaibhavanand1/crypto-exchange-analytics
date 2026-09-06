# Delta Exchange analytics

I pulled Delta Exchange market data into Postgres, ran a few SQL views on turnover and volume, then trained a next-day volume model on the top contracts. Charts are in Tableau Public.

Data comes from the public REST API (`https://api.india.delta.exchange`). No auth needed for the endpoints I used.

## Files

- `fetch_data.py` — products, tickers, 90d daily candles for top 20 futures/perps → Postgres
- `analytics.py` — SQL queries, writes CSVs
- `forecast.py` — XGBoost next-day volume on top 5 contracts by candle volume
- `analytics_output/` — CSVs. Tableau copies are under `tableau/` with nicer column names

Tables in `delta_analytics`:

- `products`
- `tickers_snapshot`
- `candles_history`

## Queries

1. Revenue concentration — top 30 by turnover, running % of total
2. Mix by contract type
3. Daily volume + 7d rolling average
4. Spikes — latest day > 2x the previous 7-day average
5. Month-over-month volume change

Forecast features: same-day volume, day of week, 7d/30d rolling volume, days since listing. Walk-forward over the last 14 days (train on everything before that day, predict next-day volume). MAE is printed per symbol.

## Setup

Python 3.9+, local Postgres.

```bash
git clone https://github.com/vaibhavanand1/crypto-exchange-analytics.git
cd crypto-exchange-analytics
python -m venv venv
source venv/bin/activate
pip install -r requirements.txt
```

```bash
brew services start postgresql@15
createdb delta_analytics
```

Connection string is hardcoded as `postgresql://localhost/delta_analytics` in all three scripts. Change that if your Postgres is different.

```bash
python fetch_data.py
python analytics.py
python forecast.py
```

## Notes

- Tickers snapshot is whatever the API returns at run time, so concentration numbers move day to day.
- Candle history is only the top 20 by turnover (futures + perpetuals). Options are in the tickers table but I didn't pull OHLCV for them.
- `time.sleep(0.3)` between candle requests so I don't get rate-limited.
When I last ran this, turnover was very concentrated (BTC/ETH perps did a lot of the volume). PAXG / silver names showed big MoM jumps around the same time gold/silver moved.

Vaibhav Anand — [LinkedIn](https://linkedin.com/in/vaibhavanand1) · [GitHub](https://github.com/vaibhavanand1)
