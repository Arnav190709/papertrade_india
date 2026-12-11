# PaperTrade India: mock trading for NSE and BSE

## Run it
1. Install Python 3.8 or newer (python.org). Nothing else to install.
2. In this folder, run:   python3 server.py      (on Windows: python server.py)
3. Open http://localhost:8000

Demo mode (simulated prices, handy when the market is closed): python3 server.py --demo
Different port: PORT=9000 python3 server.py

## Features
- Live prices from Yahoo Finance, refreshed every 4 seconds (can lag by up to a minute or so).
- Search and add any NSE (.NS) or BSE (.BO) stock to the watchlist.
- Market, Limit and Stop-loss/Stop-buy orders. Pending orders fill automatically
  while the server is running and the market is open.
- Holdings with live P&L, order history, trade history with realised P&L.
- Starts with Rs 10,00,000 virtual cash. Use "Reset account" to start over.
- Your account is saved in paper_state.json next to server.py.

## Notes
- Market hours: 9:15 AM to 3:30 PM IST, Mon to Fri. When closed, market orders use the last traded price.
  Limit and stop orders only trigger on live prices.
- Pending orders only trigger while server.py is running.
- No brokerage, taxes or slippage are simulated. No short selling.
- Yahoo's feed is unofficial, so it can occasionally fail or change.
