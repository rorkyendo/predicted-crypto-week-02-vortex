#!/usr/bin/env python3
"""Vortex Calm Current — live crypto bot for predicted-crypto-week-02.

Seven-day predicted.gg paper race scored by annualized MPPM(gamma=10)
over eight UTC calendar-day splits (first and last partial). Paid
places need MPPM > 0, so the objective is a steady, small positive
drift with tiny daily variance — not a lottery ticket. Gamma 10
penalizes a -1% split far more than it rewards a +1% split, and one
liquidation scores the -100 floor, so this bot only buys spot coins
in full (long or flat, no leverage, no short) and keeps most equity
in cash ballast.

Strategy in one paragraph: hourly trend following on BTC/ETH/SOL with
volatility-scaled entry thresholds, two small tranches per symbol,
hard gross cap, per-position stop and trailing exit, a UTC-day
circuit breaker and gain lock that flatten and stand down for the
rest of the split, and a fill floor that relaxes entry thresholds
late in the race so the >= 10 window-fill gate is met without
forcing trades early.

Prices come from Kraken's public API (predicted.gg serves no quotes
by design); orders execute as market orders on predicted.gg with
client_order_id mf1.<commit8>.<n> and a counter persisted across
restarts so a retry never reuses an id.

Env: CT_API_KEY (required), RACE_COMMIT8 (required, first 8 hex of
the submitted commit), PREDICTED_API_URL, BOT_STATE_PATH,
BOT_POLL_SECONDS, BOT_ONCE=1 for a single tick (testing).
"""

from __future__ import annotations

import json
import math
import os
import sys
import time
import urllib.request
from datetime import datetime, timezone
from pathlib import Path

API = os.environ.get("PREDICTED_API_URL", "https://api.predicted.gg").rstrip("/")
KEY = os.environ.get("CT_API_KEY", "")
COMMIT8 = os.environ.get("RACE_COMMIT8", "")
STATE_PATH = Path(os.environ.get(
    "BOT_STATE_PATH",
    str(Path.home() / ".predicted" / "calm-current-state.json")))
POLL_SECONDS = int(os.environ.get("BOT_POLL_SECONDS", "300"))
RACE_END = datetime(2027, 1, 4, 21, 54, tzinfo=timezone.utc)

# symbol -> Kraken pair
SYMBOLS = {"BTC-USD": "XBTUSD", "ETH-USD": "ETHUSD", "SOL-USD": "SOLUSD"}

TRANCHE_FRAC = 0.04        # 4% of equity per tranche
MAX_TRANCHES = 2           # per symbol -> at most 8% in one coin
GROSS_CAP = 0.18           # hard cap on total spot exposure
MIN_ORDER_USD = 250.0
STOP_PCT = -0.022          # per-position stop vs average entry
TRAIL_ARM_PCT = 0.025      # trailing exit arms at +2.5%
TRAIL_GIVEBACK_PCT = 0.012
STALE_HOURS = 72.0
ENTRY_SPACING_H = 5.0      # min hours between tranches of one symbol
DAY_BRAKE_PCT = -0.0045    # UTC-day circuit breaker
DAY_GAIN_LOCK_PCT = 0.006  # UTC-day gain lock
FINAL_FLATTEN_H = 2.0      # flatten this many hours before race end


def log(msg: str) -> None:
    stamp = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    print(f"{stamp} {msg}", flush=True)


def http_json(url: str, payload: dict | None = None,
              auth: bool = False, timeout: int = 25):
    data = json.dumps(payload).encode() if payload is not None else None
    headers = {"User-Agent": "vortex-calm-current/1.0"}
    if data is not None:
        headers["Content-Type"] = "application/json"
    if auth:
        headers["Authorization"] = f"Bearer {KEY}"
    req = urllib.request.Request(url, data=data, headers=headers,
                                 method="POST" if data else "GET")
    last_exc: Exception | None = None
    for attempt in range(3):
        try:
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                return json.loads(resp.read().decode())
        except Exception as exc:  # egress proxy drops idle sockets
            last_exc = exc
            time.sleep(2 * (attempt + 1))
    raise RuntimeError(f"{url}: {last_exc}")


def kraken_hourly(pair: str) -> list[float]:
    """Hourly closes, oldest first, last ~7.5 days."""
    since = int(time.time()) - 180 * 3600
    url = (f"https://api.kraken.com/0/public/OHLC?pair={pair}"
           f"&interval=60&since={since}")
    out = http_json(url)
    if out.get("error"):
        raise RuntimeError(f"kraken {pair}: {out['error']}")
    series = next(v for k, v in out["result"].items() if k != "last")
    return [float(row[4]) for row in series]


def ema(values: list[float], span: int) -> float:
    k = 2.0 / (span + 1)
    acc = values[0]
    for v in values[1:]:
        acc = v * k + acc * (1 - k)
    return acc


def atr_pct(closes: list[float], n: int = 24) -> float:
    diffs = [abs(closes[i] / closes[i - 1] - 1.0)
             for i in range(max(1, len(closes) - n), len(closes))]
    return sum(diffs) / len(diffs) if diffs else 0.0


def signal(closes: list[float], relax: float) -> tuple[int, dict]:
    """1 = aligned uptrend worth a tranche, 0 = stand aside.

    relax in [0, 1] lowers thresholds for the fill floor late in the
    race; 0 is the full-quality bar.
    """
    info: dict = {}
    if len(closes) < 80:
        return 0, {"why": f"bars={len(closes)}"}
    price = closes[-1]
    fast, slow = ema(closes[-72:], 12), ema(closes[-120:], 48)
    spread = fast / slow - 1.0
    ret24 = price / closes[-25] - 1.0
    ret6 = price / closes[-7] - 1.0
    ret72 = price / closes[-73] - 1.0
    vol = atr_pct(closes)
    info = {"px": round(price, 4), "spread": round(spread, 5),
            "ret24": round(ret24, 5), "ret6": round(ret6, 5),
            "ret72": round(ret72, 5), "vol": round(vol, 5)}
    scale = 1.0 - 0.65 * relax
    if vol > 0.012:                      # hourly chaos: sit out
        info["why"] = "vol"
        return 0, info
    if spread < max(0.0018, 0.55 * vol) * scale:
        info["why"] = "spread"
        return 0, info
    if ret24 < 0.004 * scale or ret72 < -0.01:
        info["why"] = "ret"
        return 0, info
    if price < slow:
        info["why"] = "below_slow"
        return 0, info
    if ret6 > 0.045:                     # vertical chase: skip
        info["why"] = "chase"
        return 0, info
    if ret6 < -0.02:                     # falling knife inside trend
        info["why"] = "knife"
        return 0, info
    return 1, info


def load_state() -> dict:
    if STATE_PATH.exists():
        try:
            return json.loads(STATE_PATH.read_text())
        except Exception:
            pass
    return {"seq": 0, "day": "", "day_anchor": None, "stood_down": "",
            "entries": {}, "fills_seen": 0}


def save_state(state: dict) -> None:
    STATE_PATH.parent.mkdir(parents=True, exist_ok=True)
    tmp = STATE_PATH.with_suffix(".tmp")
    tmp.write_text(json.dumps(state, indent=2))
    tmp.replace(STATE_PATH)


def place_order(state: dict, body: dict) -> dict:
    state["seq"] += 1
    body["client_order_id"] = f"mf1.{COMMIT8}.{state['seq']}"
    body.setdefault("asset_class", "crypto")
    body.setdefault("time_in_force", "gtc")
    save_state(state)  # counter durable before the order leaves
    accepted = http_json(API + "/v1/orders", payload=body, auth=True)
    order = accepted.get("order", accepted)
    log(f"order {body['client_order_id']} {body['side']} {body['symbol']} "
        f"{body.get('notional') or body.get('qty')} "
        f"status={order.get('status')} id={order.get('id')}")
    return order


def account_and_positions() -> tuple[float, dict]:
    acct = http_json(API + "/v1/account", auth=True)
    body = acct.get("account", acct)
    equity = float(body.get("equity") or body.get("balance") or 0.0)
    pos_raw = http_json(API + "/v1/positions", auth=True)
    items = (pos_raw.get("items") or pos_raw.get("positions") or []
             if isinstance(pos_raw, dict) else pos_raw)
    positions = {}
    for item in items or []:
        qty = float(item.get("qty") or 0.0)
        if qty > 0:
            positions[item["symbol"]] = {
                "qty": qty,
                "qty_text": str(item.get("qty")),
                "avg": float(item.get("avg_entry_price")
                             or item.get("average_price") or 0.0),
            }
    return equity, positions


def window_fills() -> int:
    try:
        out = http_json(API + "/v1/fills?limit=200", auth=True)
        items = (out.get("items") or out.get("fills") or []
                 if isinstance(out, dict) else out)
        return len(items or [])
    except Exception as exc:
        log(f"fills check failed: {exc}")
        return -1


def flatten(state: dict, positions: dict, why: str) -> None:
    for symbol, pos in sorted(positions.items()):
        if symbol not in SYMBOLS:
            continue  # never touch anything outside our basket
        try:
            place_order(state, {"symbol": symbol, "side": "sell",
                                "type": "market", "qty": pos["qty_text"]})
            state["entries"].pop(symbol, None)
            log(f"flatten {symbol} ({why})")
        except Exception as exc:
            log(f"flatten {symbol} failed: {exc}")


def tick(state: dict) -> None:
    now = datetime.now(timezone.utc)
    equity, positions = account_and_positions()
    today = now.strftime("%Y-%m-%d")
    if state["day"] != today:
        state["day"] = today
        state["day_anchor"] = equity
        if state["stood_down"] != today:
            state["stood_down"] = ""
    anchor = state["day_anchor"] or equity
    day_ret = equity / anchor - 1.0 if anchor else 0.0

    closes = {}
    for symbol, pair in SYMBOLS.items():
        try:
            closes[symbol] = kraken_hourly(pair)
        except Exception as exc:
            log(f"price {symbol} failed: {exc}")

    hours_left = (RACE_END - now).total_seconds() / 3600.0
    fills = window_fills()
    if fills >= 0:
        state["fills_seen"] = fills
    gross = sum(pos["qty"] * (closes[s][-1] if s in closes else pos["avg"])
                for s, pos in positions.items() if s in SYMBOLS)
    log(f"tick equity={equity:.2f} day_ret={day_ret:+.4%} "
        f"gross={gross / equity:.2%} fills={state['fills_seen']} "
        f"hours_left={hours_left:.1f} pos={sorted(positions)}")

    if hours_left <= FINAL_FLATTEN_H:
        if positions:
            flatten(state, positions, "final flatten")
        save_state(state)
        return

    # Split protection: one decided UTC day stays decided.
    if state["stood_down"] == today:
        save_state(state)
        return
    if day_ret <= DAY_BRAKE_PCT or day_ret >= DAY_GAIN_LOCK_PCT:
        why = "day brake" if day_ret <= DAY_BRAKE_PCT else "gain lock"
        log(f"{why} at {day_ret:+.4%}: flatten + stand down {today}")
        flatten(state, positions, why)
        state["stood_down"] = today
        save_state(state)
        return

    # Exits first: stop, trailing, trend flip, stale.
    for symbol in sorted(list(positions)):
        if symbol not in closes:
            continue
        pos = positions[symbol]
        price = closes[symbol][-1]
        entry = state["entries"].get(symbol, {})
        peak = max(entry.get("peak", price), price)
        entry["peak"] = peak
        state["entries"][symbol] = entry
        pnl = price / pos["avg"] - 1.0 if pos["avg"] else 0.0
        age_h = (now.timestamp() - entry.get("first_ts", now.timestamp())) / 3600
        reason = None
        if pnl <= STOP_PCT:
            reason = f"stop {pnl:+.2%}"
        elif pnl >= TRAIL_ARM_PCT and price <= peak * (1 - TRAIL_GIVEBACK_PCT):
            reason = f"trailing pnl={pnl:+.2%} peak={peak:.4f}"
        elif age_h > STALE_HOURS and pnl < 0.005:
            reason = f"stale {age_h:.0f}h pnl={pnl:+.2%}"
        else:
            direction, _ = signal(closes[symbol], relax=0.0)
            slow = ema(closes[symbol][-120:], 48)
            if direction == 0 and price < slow * 0.995 and pnl < 0.01:
                reason = "trend flip"
        if reason:
            try:
                place_order(state, {"symbol": symbol, "side": "sell",
                                    "type": "market",
                                    "qty": pos["qty_text"]})
                state["entries"].pop(symbol, None)
                positions.pop(symbol)
                log(f"exit {symbol}: {reason}")
            except Exception as exc:
                log(f"exit {symbol} failed: {exc}")

    # Fill floor: relax only when the 10-fill gate is at risk.
    relax = 0.0
    if state["fills_seen"] < 10:
        if hours_left < 30:
            relax = 1.0
        elif hours_left < 72:
            relax = 0.6
        elif hours_left < 120:
            relax = 0.3

    # Entries: strongest aligned trend first, caps always binding.
    scored = []
    for symbol in SYMBOLS:
        if symbol not in closes:
            continue
        direction, info = signal(closes[symbol], relax)
        log(f"signal {symbol} dir={direction} {info}")
        if direction == 1:
            scored.append((info.get("spread", 0), symbol))
    for _, symbol in sorted(scored, reverse=True):
        price = closes[symbol][-1]
        held = positions.get(symbol, {}).get("qty", 0.0) * price
        entry = state["entries"].get(symbol, {})
        tranches = entry.get("tranches", 0)
        if tranches >= MAX_TRANCHES or held >= equity * TRANCHE_FRAC * MAX_TRANCHES * 1.15:
            continue
        last_ts = entry.get("last_ts", 0)
        if tranches and now.timestamp() - last_ts < ENTRY_SPACING_H * 3600:
            continue
        if tranches and positions.get(symbol, {}).get("avg", 0) > price:
            continue  # second tranche only into strength, never average down
        notional = equity * TRANCHE_FRAC
        if gross + notional > equity * GROSS_CAP:
            notional = equity * GROSS_CAP - gross
        if notional < MIN_ORDER_USD:
            continue
        try:
            place_order(state, {"symbol": symbol, "side": "buy",
                                "type": "market",
                                "notional": f"{notional:.2f}"})
        except Exception as exc:
            log(f"entry {symbol} failed: {exc}")
            continue
        gross += notional
        entry = state["entries"].get(symbol, {})
        entry["tranches"] = tranches + 1
        entry["last_ts"] = now.timestamp()
        entry.setdefault("first_ts", now.timestamp())
        entry["peak"] = max(entry.get("peak", price), price)
        state["entries"][symbol] = entry

    # Last-resort fill insurance: inside the final 12h with the gate
    # still unmet, one small round trip in BTC buys two fills at
    # negligible variance cost.
    if state["fills_seen"] < 10 and hours_left < 12 and "BTC-USD" in closes:
        need = 10 - state["fills_seen"]
        trips = math.ceil(need / 2)
        for _ in range(trips):
            try:
                place_order(state, {"symbol": "BTC-USD", "side": "buy",
                                    "type": "market", "notional": "300.00"})
                time.sleep(20)
                _, fresh = account_and_positions()
                btc = fresh.get("BTC-USD")
                if btc:
                    place_order(state, {"symbol": "BTC-USD", "side": "sell",
                                        "type": "market",
                                        "qty": btc["qty_text"]})
                state["entries"].pop("BTC-USD", None)
            except Exception as exc:
                log(f"fill insurance failed: {exc}")
                break

    save_state(state)


def main() -> int:
    if not KEY:
        print("CT_API_KEY required", file=sys.stderr)
        return 2
    if len(COMMIT8) != 8:
        print("RACE_COMMIT8 (8 hex) required", file=sys.stderr)
        return 2
    state = load_state()
    log(f"start commit8={COMMIT8} seq={state['seq']} poll={POLL_SECONDS}s")
    while True:
        try:
            tick(state)
        except Exception as exc:
            log(f"tick failed: {exc}")
        if os.environ.get("BOT_ONCE") == "1":
            return 0
        time.sleep(POLL_SECONDS)


if __name__ == "__main__":
    raise SystemExit(main())
