# Theme engine

Finds durable, investable themes early from the user's research systems, scores them, and keeps a
weekly theme board (new / strengthening / weakening / dead, with evidence).

Pipeline: harvest mentions -> cluster into themes -> evidence ledger (who, when, verified?, opinion /
data / action) -> score (independent breadth, conviction, acceleration, expert backing, data/action,
minus crowding and AI/semis correlation) -> map tickers -> kill criteria -> board.

v0 inputs (read-only): the X consensus system's `reports/*.insights.json`, `reports/*.calls.json`,
`reports/theses.json` and `config/handles.json`. Works with none of them present.

```
python run.py doctor
python run.py board [--as-of YYYY-MM-DD] [--fetch-prices] [--x-root PATH]
python -m pytest -q
```

Config: `config/settings.json` (windows, weights, independence groups), `config/tags.json`
(tag aliases, market-context tags), `config/universe.json` (AI/semis basket, second-order map).
Outputs go to `data/` (git-ignored, private).
