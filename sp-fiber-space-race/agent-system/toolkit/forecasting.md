# Forecasting and regression (`lake/forecast.py`)

Pure Python, deterministic. Pull data with the terminal (`--json`), then:

```python
from lake.forecast import forecast, regress
forecast([(tick, value), ...], horizon_ticks=160)   # picks naive/mean/drift/linear/holt/ar by backtest
regress(columns, rows, target="price")              # linear, scored on the most recent 25% held out
```
Every forecast reports `skill_vs_baseline` and a `verdict`. "no trend signal" means no better than assuming no change
or a return to average: do not act on a direction. Aggregate in SQL first (e.g. median price per tick across hubs).
Keep experiments small and say what the data cannot show.

## Rival growth forecast (tried at tick ~4250; it doesn't beat persistence)

`experiments/rival_growth_forecast.py` predicts each rival's NEV growth over the next 300 ticks from visible holdings,
walk-forward. It doesn't beat "growth stays what it was" (gradient boosting −3%, ridge −47%). The visible data hides
what actually drives step changes. Better signals to build into the terminal: contracts completed per company (Starbound
went from 3 to 12 while its NEV rose by $20M), broadcasts and listings (new businesses), and asset build-ups followed
by flat assets (stations coming online). Treat any forecast as a screen, and always compare it with persistence.
