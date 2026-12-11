#!/usr/bin/env python3
"""
PaperTrade India - a local mock (paper) trading site for NSE / BSE stocks.

Run:   python3 server.py          (live prices from Yahoo Finance)
       python3 server.py --demo   (simulated prices, handy when the market is closed)
Open:  http://localhost:8000

Uses only the Python standard library. No installs needed.
"""
import json
import os
import random
import re
import sys
import threading
import time
import urllib.parse
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

PORT = int(os.environ.get("PORT", "8000"))
DEMO = "--demo" in sys.argv
BASE = os.path.dirname(os.path.abspath(__file__))
STATE_FILE = os.path.join(BASE, "paper_state_demo.json" if DEMO else "paper_state.json")
START_CASH = 1_000_000.0      # Rs 10 lakh of virtual money
QUOTE_TTL = 4                 # seconds to cache a quote
CHART_TTL = 10                # seconds to cache a chart
FRESH_SECS = 15 * 60          # a price older than this means the market is closed
UA = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
                  "(KHTML, like Gecko) Chrome/124.0 Safari/537.36",
    "Accept": "application/json",
}
SYM_RE = re.compile(r"^[A-Za-z0-9&\-\._\^]{1,25}$")
POOL = ThreadPoolExecutor(8)

DEFAULT_WATCH = [
    ("RELIANCE.NS", "Reliance Industries"), ("TCS.NS", "Tata Consultancy Services"),
    ("HDFCBANK.NS", "HDFC Bank"), ("INFY.NS", "Infosys"), ("ICICIBANK.NS", "ICICI Bank"),
    ("SBIN.NS", "State Bank of India"), ("BHARTIARTL.NS", "Bharti Airtel"), ("ITC.NS", "ITC"),
    ("LT.NS", "Larsen & Toubro"), ("HINDUNILVR.NS", "Hindustan Unilever"),
    ("BAJFINANCE.NS", "Bajaj Finance"), ("TATASTEEL.NS", "Tata Steel"),
    ("RELIANCE.BO", "Reliance Industries (BSE)"), ("SBIN.BO", "State Bank of India (BSE)"),("GOLDBEES.NS", "Nippon India Gold BeES (gold ETF)"), ("SILVERBEES.NS", "Nippon India Silver BeES (silver ETF)"),
    ("HINDCOPPER.NS", "Hindustan Copper"), ("NATIONALUM.NS", "National Aluminium (NALCO)"),
    ("HINDZINC.NS", "Hindustan Zinc"), ("VEDL.NS", "Vedanta"),
]


def short(sym):
    return re.sub(r"\.(NS|BO)$", "", sym)


# ---------------------------------------------------------------- market data
def yahoo(path):
    last = None
    for host in ("query1", "query2"):
        try:
            req = urllib.request.Request(f"https://{host}.finance.yahoo.com{path}", headers=UA)
            with urllib.request.urlopen(req, timeout=8) as r:
                return json.loads(r.read().decode())
        except Exception as e:  # try the other host
            last = e
    raise last


def build_quote(sym, name, price, prev, hi, lo, vol, t):
    ch = (price - prev) if prev else 0
    return {"symbol": sym, "name": name, "price": price, "prevClose": prev, "change": ch,
            "pct": (ch / prev * 100) if prev else 0, "dayHigh": hi, "dayLow": lo,
            "volume": vol, "time": t}


_demo = {}


def demo_state(sym):
    d = _demo.get(sym)
    if not d:
        base = round(random.Random(sym).uniform(150, 4500), 2)
        d = _demo[sym] = {"p": base, "prev": base, "hi": base, "lo": base}
    return d


def demo_quote(sym):
    d = demo_state(sym)
    d["p"] = round(d["p"] * (1 + random.gauss(0, 0.0006)), 2)
    d["hi"], d["lo"] = max(d["hi"], d["p"]), min(d["lo"], d["p"])
    return build_quote(sym, short(sym) + " (demo)", d["p"], d["prev"], d["hi"], d["lo"], 0, time.time())


_qcache = {}


def fetch_quote(sym):
    c = _qcache.get(sym)
    if c and time.time() - c[0] < QUOTE_TTL:
        return c[1]
    try:
        if DEMO:
            q = demo_quote(sym)
        else:
            d = yahoo(f"/v8/finance/chart/{urllib.parse.quote(sym)}?interval=1m&range=1d")
            m = d["chart"]["result"][0]["meta"]
            price = m.get("regularMarketPrice")
            prev = m.get("chartPreviousClose") or m.get("previousClose")
            if price is None:
                raise ValueError("no price")
            q = build_quote(sym, m.get("shortName") or m.get("longName") or sym, price, prev,
                            m.get("regularMarketDayHigh"), m.get("regularMarketDayLow"),
                            m.get("regularMarketVolume"), m.get("regularMarketTime"))
        _qcache[sym] = (time.time(), q)
        return q
    except Exception as e:
        if c:
            return c[1]  # stale is better than nothing
        return {"symbol": sym, "error": str(e)}


def quotes_for(syms):
    syms = list(dict.fromkeys(s for s in syms if SYM_RE.match(s)))[:60]
    res = list(POOL.map(fetch_quote, syms))
    now = time.time()
    out = {}
    for s, q in zip(syms, res):
        q = dict(q)
        q["live"] = bool(not q.get("error") and q.get("time") and now - q["time"] < FRESH_SECS)
        out[s] = q
    return out


RANGES = {"1d": ("1m", "1d"), "5d": ("15m", "5d"), "1mo": ("1d", "1mo"),
          "6mo": ("1d", "6mo"), "1y": ("1d", "1y")}
_ccache = {}


def demo_chart(sym, rng):
    d = demo_state(sym)
    n = {"1d": 120, "5d": 150, "1mo": 22, "6mo": 125, "1y": 250}[rng]
    step = {"1d": 60, "5d": 900}.get(rng, 86400)
    now, p, c = int(time.time()), d["p"], []
    for _ in range(n):
        c.append(p)
        p = p / (1 + random.gauss(0, 0.002))
    c.reverse()
    return {"t": [now - (n - 1 - i) * step for i in range(n)], "c": [round(x, 2) for x in c],
            "prevClose": d["prev"] if rng == "1d" else None}


def fetch_chart(sym, rng):
    key = (sym, rng)
    c = _ccache.get(key)
    if c and time.time() - c[0] < CHART_TTL:
        return c[1]
    try:
        if DEMO:
            out = demo_chart(sym, rng)
        else:
            iv, rg = RANGES[rng]
            d = yahoo(f"/v8/finance/chart/{urllib.parse.quote(sym)}?interval={iv}&range={rg}")
            r = d["chart"]["result"][0]
            pts = [(t, x) for t, x in zip(r.get("timestamp") or [], r["indicators"]["quote"][0]["close"])
                   if x is not None]
            out = {"t": [p[0] for p in pts], "c": [round(p[1], 2) for p in pts],
                   "prevClose": r["meta"].get("chartPreviousClose") if rng == "1d" else None}
        _ccache[key] = (time.time(), out)
        return out
    except Exception:
        if c:
            return c[1]
        raise


def search(q):
    if DEMO:
        ql = q.lower()
        return [{"symbol": s, "name": n, "exchange": "NSE" if s.endswith(".NS") else "BSE"}
                for s, n in DEFAULT_WATCH if ql in s.lower() or ql in n.lower()]
    d = yahoo("/v1/finance/search?q=" + urllib.parse.quote(q) + "&quotesCount=20&newsCount=0&listsCount=0")
    out = []
    for x in d.get("quotes", []):
        s = x.get("symbol", "")
        if s.endswith((".NS", ".BO")):
            out.append({"symbol": s, "name": x.get("shortname") or x.get("longname") or s,
                        "exchange": "NSE" if s.endswith(".NS") else "BSE"})
    return out


# ------------------------------------------------------------- trading engine
lock = threading.RLock()


class ApiError(Exception):
    pass


def default_state(cash=START_CASH, watch=None):
    return {"cash": cash, "start_cash": cash, "realized": 0.0, "holdings": {}, "orders": [],
            "trades": [], "next_id": 1,
            "watchlist": watch or [{"symbol": s, "name": n} for s, n in DEFAULT_WATCH]}


def load_state():
    if os.path.exists(STATE_FILE):
        try:
            with open(STATE_FILE) as f:
                s = json.load(f)
            base = default_state()
            base.update(s)
            return base
        except Exception:
            pass
    return default_state()


S = load_state()


def save():
    tmp = STATE_FILE + ".tmp"
    with open(tmp, "w") as f:
        json.dump(S, f)
    os.replace(tmp, STATE_FILE)


def reserved():
    cash, shares = 0.0, {}
    for o in S["orders"]:
        if o["status"] != "OPEN":
            continue
        if o["side"] == "BUY":
            cash += o["qty"] * o["price"]
        else:
            shares[o["symbol"]] = shares.get(o["symbol"], 0) + o["qty"]
    return cash, shares


def execute(order, price):
    """Fill an order at `price`. Returns True on success. Caller holds the lock."""
    sym, qty = order["symbol"], order["qty"]
    pnl = None
    if order["side"] == "BUY":
        cost = qty * price
        if cost > S["cash"] + 1e-6:
            order["status"], order["note"] = "REJECTED", "Insufficient funds at execution"
            return False
        S["cash"] -= cost
        h = S["holdings"].setdefault(sym, {"qty": 0, "avg": 0.0, "name": order["name"]})
        h["avg"] = (h["qty"] * h["avg"] + cost) / (h["qty"] + qty)
        h["qty"] += qty
    else:
        h = S["holdings"].get(sym)
        if not h or h["qty"] < qty:
            order["status"], order["note"] = "REJECTED", "Insufficient shares at execution"
            return False
        pnl = (price - h["avg"]) * qty
        S["cash"] += qty * price
        S["realized"] += pnl
        h["qty"] -= qty
        if h["qty"] == 0:
            del S["holdings"][sym]
    order["status"], order["fill_price"], order["filled_ts"] = "FILLED", price, time.time()
    S["trades"].append({"id": len(S["trades"]) + 1, "order_id": order["id"], "ts": time.time(),
                        "symbol": sym, "name": order["name"], "side": order["side"],
                        "qty": qty, "price": price, "pnl": pnl})
    return True


def process_pending():
    with lock:
        syms = [o["symbol"] for o in S["orders"] if o["status"] == "OPEN"]
    if not syms:
        return
    qs = quotes_for(syms)
    with lock:
        changed = False
        for o in S["orders"]:
            if o["status"] != "OPEN":
                continue
            q = qs.get(o["symbol"])
            if not q or not q.get("live") or not q.get("price"):
                continue  # only trigger on live prices (market hours)
            p, t, side = q["price"], o["type"], o["side"]
            hit = (t == "LIMIT" and ((side == "BUY" and p <= o["price"]) or (side == "SELL" and p >= o["price"]))) or \
                  (t == "STOP" and ((side == "SELL" and p <= o["price"]) or (side == "BUY" and p >= o["price"])))
            if hit:
                execute(o, p)
                changed = True
        if changed:
            save()


def place_order(b):
    sym = str(b.get("symbol", ""))
    if not SYM_RE.match(sym):
        raise ApiError("Invalid symbol")
    side, typ = b.get("side"), b.get("type")
    if side not in ("BUY", "SELL"):
        raise ApiError("Invalid side")
    if typ not in ("MARKET", "LIMIT", "STOP"):
        raise ApiError("Invalid order type")
    try:
        qty = int(b.get("qty"))
    except (TypeError, ValueError):
        raise ApiError("Enter a valid quantity")
    if qty <= 0:
        raise ApiError("Quantity must be at least 1")
    price = 0.0
    if typ != "MARKET":
        try:
            price = float(b.get("price"))
        except (TypeError, ValueError):
            raise ApiError("Enter a valid price")
        if price <= 0:
            raise ApiError("Price must be greater than 0")
    q = quotes_for([sym])[sym]
    if q.get("error") or not q.get("price"):
        raise ApiError(f"Couldn't get a price for {short(sym)} right now. Try again in a moment.")
    ltp = q["price"]
    with lock:
        cash_res, sh_res = reserved()
        if side == "BUY":
            need = qty * (ltp if typ == "MARKET" else price)
            avail = S["cash"] - cash_res
            if need > avail + 1e-6:
                raise ApiError(f"Insufficient funds: need Rs {need:,.2f}, available Rs {avail:,.2f}")
        else:
            have = S["holdings"].get(sym, {}).get("qty", 0) - sh_res.get(sym, 0)
            if qty > have:
                raise ApiError(f"You can sell at most {max(have, 0)} share(s) of {short(sym)} (no short selling)")
        if typ == "STOP":
            if side == "SELL" and price >= ltp:
                raise ApiError("Stop-loss trigger must be below the current price")
            if side == "BUY" and price <= ltp:
                raise ApiError("Stop-buy trigger must be above the current price")
        order = {"id": S["next_id"], "ts": time.time(), "symbol": sym, "name": q.get("name") or sym,
                 "side": side, "type": typ, "qty": qty, "price": price, "status": "OPEN"}
        S["next_id"] += 1
        S["orders"].append(order)
        if typ == "MARKET":
            ok = execute(order, ltp)
            save()
            if not ok:
                raise ApiError(order.get("note", "Order rejected"))
            msg = f"{side} {qty} {short(sym)} filled at Rs {ltp:,.2f}"
            if not q["live"]:
                msg += " (market closed, so this used the last traded price)"
            return msg
        save()
    process_pending()
    with lock:
        if order["status"] == "FILLED":
            return f"{side} {qty} {short(sym)} filled at Rs {order['fill_price']:,.2f}"
    label = "limit" if typ == "LIMIT" else "trigger"
    return f"Order placed. Waiting for {label} price Rs {price:,.2f}"


def cancel_order(oid):
    with lock:
        for o in S["orders"]:
            if o["id"] == oid and o["status"] == "OPEN":
                o["status"] = "CANCELLED"
                save()
                return
    raise ApiError("Order not found or already completed")


def state_view():
    with lock:
        cash_res, _ = reserved()
        v = dict(S)
        v["reserved_cash"] = cash_res
        v["demo"] = DEMO
        return json.loads(json.dumps(v))


def watchlist(b):
    action, sym = b.get("action"), str(b.get("symbol", ""))
    if not SYM_RE.match(sym):
        raise ApiError("Invalid symbol")
    with lock:
        S["watchlist"] = [w for w in S["watchlist"] if w["symbol"] != sym]
        if action == "add":
            S["watchlist"].append({"symbol": sym, "name": str(b.get("name") or sym)[:80]})
        save()


def reset(b):
    global S
    try:
        cash = float(b.get("cash") or START_CASH)
    except (TypeError, ValueError):
        cash = START_CASH
    if cash <= 0:
        raise ApiError("Starting cash must be positive")
    with lock:
        S = default_state(cash, S["watchlist"])
        save()


def bg_loop():
    while True:
        time.sleep(3)
        try:
            process_pending()
        except Exception as e:
            print("pending-order check failed:", e)


# ----------------------------------------------------------------- http layer
class Handler(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def send(self, code, body, ctype="application/json"):
        data = body if isinstance(body, bytes) else json.dumps(body).encode()
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self):
        u = urllib.parse.urlparse(self.path)
        qs = urllib.parse.parse_qs(u.query)
        try:
            if u.path in ("/", "/index.html"):
                with open(os.path.join(BASE, "index.html"), "rb") as f:
                    return self.send(200, f.read(), "text/html; charset=utf-8")
            if u.path == "/api/state":
                return self.send(200, state_view())
            if u.path == "/api/quotes":
                syms = (qs.get("symbols") or [""])[0].split(",")
                return self.send(200, {"quotes": quotes_for(syms), "now": time.time()})
            if u.path == "/api/chart":
                sym, rng = (qs.get("symbol") or [""])[0], (qs.get("range") or ["1d"])[0]
                if not SYM_RE.match(sym) or rng not in RANGES:
                    raise ApiError("Bad chart request")
                return self.send(200, fetch_chart(sym, rng))
            if u.path == "/api/search":
                q = (qs.get("q") or [""])[0].strip()
                return self.send(200, {"results": search(q) if q else []})
            self.send(404, {"error": "Not found"})
        except ApiError as e:
            self.send(400, {"error": str(e)})
        except Exception as e:
            self.send(502, {"error": f"Data fetch failed: {e}"})

    def do_POST(self):
        try:
            n = int(self.headers.get("Content-Length") or 0)
            b = json.loads(self.rfile.read(n) or b"{}")
            if self.path == "/api/order":
                return self.send(200, {"ok": True, "message": place_order(b)})
            if self.path == "/api/cancel":
                cancel_order(int(b.get("id")))
                return self.send(200, {"ok": True})
            if self.path == "/api/watchlist":
                watchlist(b)
                return self.send(200, {"ok": True})
            if self.path == "/api/reset":
                reset(b)
                return self.send(200, {"ok": True})
            self.send(404, {"error": "Not found"})
        except ApiError as e:
            self.send(400, {"error": str(e)})
        except Exception as e:
            self.send(500, {"error": str(e)})


if __name__ == "__main__":
    threading.Thread(target=bg_loop, daemon=True).start()
    srv = ThreadingHTTPServer(("127.0.0.1", PORT), Handler)
    print(f"PaperTrade India running at http://localhost:{PORT}" + ("  [DEMO MODE: simulated prices]" if DEMO else ""))
    print("Press Ctrl+C to stop.")
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        print("\nStopped.")
