import os
from datetime import datetime, timezone
import requests

TRADE = "https://paper-api.alpaca.markets/v2"
DATA = "https://data.alpaca.markets"
H = {
    "APCA-API-KEY-ID": os.environ["ALPACA_KEY"].strip(),
    "APCA-API-SECRET-KEY": os.environ["ALPACA_SECRET"].strip(),
}
NOTIONAL = "1000"    # max dollars per short position
MIN_PRICE = 10.0     # skip cheap, spiky stocks
TAKE_PROFIT = 0.01   # close at +1% profit
STOP_LOSS = -0.02    # close at -2% loss
MAX_DAYS = 3         # close after 3 days


def get(url, **params):
    r = requests.get(url, headers=H, params=params, timeout=30)
    r.raise_for_status()
    return r.json()


def days_held(sym, open_side):
    orders = get(f"{TRADE}/orders", status="closed", symbols=sym,
                 direction="desc", limit=50)
    for o in orders:
        if o["side"] == open_side and o["filled_at"]:
            t = datetime.strptime(o["filled_at"][:19], "%Y-%m-%dT%H:%M:%S")
            t = t.replace(tzinfo=timezone.utc)
            return (datetime.now(timezone.utc) - t).days
    return 0


def check_sells():
    for p in get(f"{TRADE}/positions"):
        sym = p["symbol"]
        pl = float(p["unrealized_plpc"])
        open_side = "sell" if p["side"] == "short" else "buy"
        days = days_held(sym, open_side)
        print(f"{sym} ({p['side']}): P/L {pl:.2%}, held {days} days")
        reason = None
        if pl >= TAKE_PROFIT:
            reason = "take profit"
        elif pl <= STOP_LOSS:
            reason = "stop loss"
        elif days >= MAX_DAYS:
            reason = "time limit"
        if reason:
            r = requests.delete(f"{TRADE}/positions/{sym}",
                                headers=H, timeout=30)
            print(f"Closing {sym} ({reason}):", r.status_code, r.text[:200])


def opened_today():
    midnight = datetime.now(timezone.utc).strftime("%Y-%m-%dT00:00:00Z")
    orders = get(f"{TRADE}/orders", status="all", after=midnight, limit=50)
    return any(o.get("position_intent") == "sell_to_open"
               and o["status"] not in ("canceled", "expired", "rejected")
               for o in orders)


def pick_ticker(held):
    data = get(f"{DATA}/v1beta1/screener/stocks/movers", top=20)
    for item in data["gainers"]:
        sym = item["symbol"]
        price = item["price"]
        if sym in held or not sym.isalpha() or len(sym) > 5:
            continue
        if price < MIN_PRICE or price > float(NOTIONAL):
            continue
        asset = get(f"{TRADE}/assets/{sym}")
        if not (asset["tradable"] and asset["shortable"]
                and asset["easy_to_borrow"]):
            continue
        if asset.get("borrow_status", "easy_to_borrow") != "easy_to_borrow":
            continue
        print(f"Top gainer: {sym} up {item['percent_change']}%")
        return sym, price
    return None, None

if not get(f"{TRADE}/clock")["is_open"]:
    print("Market closed, skipping")
    raise SystemExit
check_sells()

if opened_today():
    print("Already opened a short today, skipping")
    raise SystemExit

held = {p["symbol"] for p in get(f"{TRADE}/positions")}
sym, price = pick_ticker(held)
if not sym:
    print("No suitable shortable ticker found")
    raise SystemExit

qty = int(float(NOTIONAL) // price)
print(f"Shorting {qty} shares of {sym} at about {price}")
order = requests.post(
    f"{TRADE}/orders", headers=H, timeout=30,
    json={"symbol": sym, "qty": str(qty), "side": "sell",
          "type": "market", "time_in_force": "day"},
)
print(order.status_code, order.json())
