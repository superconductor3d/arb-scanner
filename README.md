# Paper Arbitrage Scanner
Kalshi vs Polymarket public prices. Paper trading only: no accounts, no orders, no money.
GitHub Actions runs scan.py every 15 minutes and commits data.json; GitHub Pages serves index.html.
A candidate is only a real arbitrage if both contracts have the exact same question, date, and settlement rules, and total cost after fees is under $1.00.
