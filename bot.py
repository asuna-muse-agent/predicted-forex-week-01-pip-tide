"""PIP TIDE — live forex bot for predicted-forex-week-01 (Python stdlib only).

Per-pair 96h volatility-normalized time-series momentum on the Kraken-listed
USD majors, gross ~4x equity split across active pairs, with a daily-split
risk governor tuned for MPPM gamma=10: bank a split at +1.2%, flatten and
halt at -0.6%, trailing lock after a +0.8% peak. Orders are clipped to
<=20% of equity and tagged mf1.<commit8>.<n>. Tune via PT_* env only after
submit (a new commit orphans tagged orders).

Env: CT_API_KEY, RACE_COMMIT8 required. PT_STATE state file path.
PT_DRY_RUN=1 prints targets without ordering.
"""
from __future__ import annotations

import json
import math
import os
import statistics
import subprocess
import sys
import time
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

API = os.environ.get("PREDICTED_API_URL", "https://api.predicted.gg").rstrip("/")
KEY = os.environ.get("CT_API_KEY", "")
COMMIT8 = os.environ.get("RACE_COMMIT8", "").lower()
STATE_PATH = os.environ.get("PT_STATE", "pip-tide-state.json")
DRY = os.environ.get("PT_DRY_RUN", "") == "1"

GROSS = float(os.environ.get("PT_GROSS", "4.0"))
LOOK_H = int(os.environ.get("PT_LOOK_H", "96"))
THRESH = float(os.environ.get("PT_THRESH", "0.2"))
LOCK = float(os.environ.get("PT_LOCK", "0.012"))
STOP = float(os.environ.get("PT_STOP", "-0.006"))
TRAIL_PEAK = float(os.environ.get("PT_TRAIL_PEAK", "0.008"))
TRAIL_FLOOR = float(os.environ.get("PT_TRAIL_FLOOR", "0.003"))
CLIP = float(os.environ.get("PT_CLIP", "0.20"))
PER_PAIR_CAP = float(os.environ.get("PT_PER_PAIR_CAP", "1.2"))
POLL = int(os.environ.get("PT_POLL", "60"))
REBAL = int(os.environ.get("PT_REBAL", "300"))
THIN_MULT = float(os.environ.get("PT_THIN_MULT", "0.75"))
MAX_SPREAD = float(os.environ.get("PT_MAX_SPREAD", "0.0008"))

NY = ZoneInfo("America/New_York")
# symbol -> Kraken public pair name
PAIRS = {
    "EUR-USD.KRAKEN": "EURUSD",
    "GBP-USD.KRAKEN": "GBPUSD",
    "AUD-USD.KRAKEN": "AUDUSD",
    "USD-CAD.KRAKEN": "USDCAD",
    "USD-CHF.KRAKEN": "USDCHF",
}
DEADLINE = datetime(2027, 1, 4, 17, 0, tzinfo=NY)


def log(msg: str) -> None:
    print(f"[{datetime.now().isoformat(timespec='seconds')}] {msg}", flush=True)


def curl_json(url: str, payload: dict | None = None, auth: bool = False) -> dict:
    cmd = ["curl", "-sS", "--max-time", "25", "-H", "Accept: application/json",
           "-H", "User-Agent: pip-tide-fx"]
    if auth:
        cmd += ["-H", f"Authorization: Bearer {KEY}"]
    if payload is not None:
        cmd += ["-X", "POST", "-H", "Content-Type: application/json",
                "-d", json.dumps(payload)]
    cmd.append(url)
    out = subprocess.run(cmd, capture_output=True, text=True, timeout=35)
    if out.returncode != 0:
        raise RuntimeError(f"curl {url}: {out.stderr[:200]}")
    return json.loads(out.stdout)


def unit_value(symbol: str, price: float) -> float:
    base, _, quote = symbol.split(".")[0].partition("-")
    if quote == "USD":
        return price
    if base == "USD":
        return 1.0
    raise ValueError(symbol)


def load_state() -> dict:
    try:
        with open(STATE_PATH) as f:
            return json.load(f)
    except Exception:
        return {"seq": int(time.time()), "split_key": None,
                "split_start_equity": None, "halted": False,
                "locked": False, "peak": 0.0, "last_rebal": 0}


def save_state(st: dict) -> None:
    tmp = STATE_PATH + ".tmp"
    with open(tmp, "w") as f:
        json.dump(st, f)
    os.replace(tmp, STATE_PATH)


def split_key(now_ny: datetime) -> str:
    """Forex split id: the 17:00 NY boundary that most recently passed."""
    boundary = now_ny.replace(hour=17, minute=0, second=0, microsecond=0)
    if now_ny < boundary:
        boundary -= timedelta(days=1)
    return boundary.date().isoformat()


def market_state(now_ny: datetime) -> str:
    """open | pause | closed | flatten (pre-close lock windows)."""
    if now_ny >= DEADLINE:
        return "closed"
    # New Year / weekend closure Dec 31 17:00 NY -> Jan 3 17:00 NY
    if datetime(2026, 12, 31, 16, 30, tzinfo=NY) <= now_ny < datetime(2027, 1, 3, 18, 0, tzinfo=NY):
        return "flatten" if now_ny < datetime(2026, 12, 31, 16, 55, tzinfo=NY) else "closed"
    if now_ny >= datetime(2027, 1, 4, 16, 30, tzinfo=NY):
        return "flatten"
    wd = now_ny.weekday()  # Mon=0 .. Sun=6
    mins = now_ny.hour * 60 + now_ny.minute
    if wd == 5:  # Saturday
        return "closed"
    if wd == 6 and mins < 17 * 60:  # Sunday before open
        return "closed"
    if wd == 4 and mins >= 17 * 60:  # Friday after close
        return "closed"
    if 16 * 60 + 55 <= mins < 17 * 60 + 15:  # daily rollover pause
        return "pause"
    if 16 * 60 + 40 <= mins < 17 * 60 + 20:  # no new risk around rollover
        return "norisk"
    return "open"


def fetch_prices() -> tuple[dict[str, float], dict[str, float], dict[str, float], dict[str, float]]:
    """Returns (mid, spread_frac, score, weight) per symbol from Kraken public API."""
    mids: dict[str, float] = {}
    spreads: dict[str, float] = {}
    query = ",".join(PAIRS.values())
    doc = curl_json(f"https://api.kraken.com/0/public/Ticker?assetVersion=1&pair={query}")
    for sym, pair in PAIRS.items():
        name = pair[:3] + "/" + pair[3:]
        t = doc.get("result", {}).get(name)
        if not t:
            continue
        ask, bid = float(t["a"][0]), float(t["b"][0])
        if ask > 0 and bid > 0:
            mids[sym] = (ask + bid) / 2.0
            spreads[sym] = (ask - bid) / mids[sym]
    scores: dict[str, float] = {}
    weights: dict[str, float] = {}
    for sym, pair in PAIRS.items():
        doc = curl_json(
            f"https://api.kraken.com/0/public/OHLC?assetVersion=1&pair={pair}&interval=60")
        candles = None
        for k, v in doc.get("result", {}).items():
            if k != "last":
                candles = v
        if not candles or len(candles) < LOOK_H + 1:
            continue
        last_ts = candles[-1][0]
        if time.time() - last_ts > 3 * 3600:
            log(f"{sym} stale candles, skipped")
            continue
        closes = [float(c[4]) for c in candles[-(LOOK_H + 1):]]
        rets = [math.log(closes[i] / closes[i - 1]) for i in range(1, len(closes))]
        vol = statistics.pstdev(rets) * math.sqrt(LOOK_H) or 1e-9
        scores[sym] = sum(rets) / vol
        # vol-regime: recent 24h hourly vol vs full-window hourly vol
        recent = statistics.pstdev(rets[-24:]) if len(rets) >= 24 else 0.0
        base_vol = statistics.pstdev(rets) or 1e-9
        weights[sym] = 0.5 if recent > 1.5 * base_vol else 1.0
    return mids, spreads, scores, weights


def get_account() -> tuple[float, dict[str, float]]:
    acc = curl_json(f"{API}/v1/account", auth=True)
    equity = float(acc.get("equity") or 0.0)
    pos_doc = curl_json(f"{API}/v1/positions", auth=True)
    positions: dict[str, float] = {}
    for item in pos_doc.get("items", []):
        sym = str(item.get("symbol", ""))
        qty = float(item.get("qty") or 0.0)
        side = str(item.get("side", "")).lower()
        if side in ("short", "sell") and qty > 0:
            qty = -qty
        if sym:
            positions[sym] = qty
    return equity, positions


def place_order(st: dict, symbol: str, side: str, notional: float) -> bool:
    st["seq"] += 1
    cid = f"mf1.{COMMIT8}.{st['seq']}"
    body = {"client_order_id": cid, "symbol": symbol, "asset_class": "fx",
            "side": side, "type": "market", "notional": f"{notional:.2f}",
            "time_in_force": "gtc"}
    if DRY:
        log(f"DRY {side} ${notional:.0f} {symbol} id={cid}")
        return True
    try:
        r = curl_json(f"{API}/v1/orders", payload=body, auth=True)
    except Exception as exc:
        log(f"order error {symbol}: {exc}")
        return False
    order = r.get("order") if isinstance(r.get("order"), dict) else {}
    if order:
        log(f"{side} ${notional:.0f} {symbol} id={cid} status={order.get('status')}")
        return True
    log(f"order refused {symbol}: {json.dumps(r)[:300]}")
    return False


def move_toward(st: dict, equity: float, positions: dict[str, float],
                mids: dict[str, float], targets: dict[str, float]) -> None:
    """One clip per pair per cycle toward target notional (signed USD)."""
    for sym in PAIRS:
        if sym not in mids:
            continue
        current = positions.get(sym, 0.0) * unit_value(sym, mids[sym])
        delta = targets.get(sym, 0.0) - current
        if abs(delta) < equity * 0.02:
            continue
        clip = min(abs(delta), equity * CLIP)
        place_order(st, sym, "buy" if delta > 0 else "sell", clip)


def cycle(st: dict) -> None:
    now_ny = datetime.now(NY)
    mstate = market_state(now_ny)
    equity, positions = get_account()
    if equity <= 0:
        log("equity unavailable")
        return
    key = split_key(now_ny)
    if st.get("split_key") != key:
        st.update(split_key=key, split_start_equity=equity, halted=False,
                  locked=False, peak=0.0)
        log(f"new split {key} start equity {equity:.2f}")
    start = st.get("split_start_equity") or equity
    split_ret = equity / start - 1.0
    st["peak"] = max(st.get("peak", 0.0), split_ret)
    if split_ret <= STOP and not st["halted"]:
        st["halted"] = True
        log(f"STOP split {split_ret:.4f} flatten+halt")
    if split_ret >= LOCK and not st["locked"]:
        st["locked"] = True
        log(f"LOCK split {split_ret:.4f} bank+flatten")
    if st["peak"] >= TRAIL_PEAK and split_ret <= TRAIL_FLOOR and not st["locked"]:
        st["locked"] = True
        log(f"TRAIL peak {st['peak']:.4f} now {split_ret:.4f} flatten")

    if mstate in ("closed", "pause"):
        log(f"market {mstate} equity {equity:.2f} split {split_ret:.4f} pos {positions}")
        save_state(st)
        return

    mids, spreads, scores, weights = fetch_prices()
    flat = st["halted"] or st["locked"] or mstate == "flatten"
    if flat:
        move_toward(st, equity, positions, mids, {})
        save_state(st)
        return
    if mstate == "norisk":
        log(f"rollover no-risk equity {equity:.2f} split {split_ret:.4f}")
        save_state(st)
        return
    if time.time() - st.get("last_rebal", 0) < REBAL and not DRY:
        # still top up toward existing targets between rebalances
        targets = st.get("targets", {})
        if targets:
            move_toward(st, equity, positions, mids,
                        {k: float(v) for k, v in targets.items()})
        save_state(st)
        return

    active = {s: sc for s, sc in scores.items()
              if abs(sc) > THRESH and spreads.get(s, 1.0) <= MAX_SPREAD}
    gross = GROSS
    utc_hour = datetime.now(ZoneInfo("UTC")).hour
    if utc_hour >= 21 or utc_hour < 6:
        gross *= THIN_MULT
    targets: dict[str, float] = {}
    if active:
        wsum = sum(weights.get(s, 1.0) for s in active) or 1.0
        for sym, sc in active.items():
            frac = gross * weights.get(sym, 1.0) / wsum
            frac = min(frac, PER_PAIR_CAP)
            targets[sym] = (1 if sc > 0 else -1) * frac * equity
    log(f"equity {equity:.2f} split {split_ret:.4f} gross {gross:.2f} "
        f"scores { {s: round(v, 2) for s, v in scores.items()} } "
        f"targets { {s: round(v) for s, v in targets.items()} }")
    st["targets"] = targets
    st["last_rebal"] = time.time()
    move_toward(st, equity, positions, mids, targets)
    save_state(st)


def main() -> int:
    if not KEY or len(COMMIT8) != 8:
        print("CT_API_KEY and RACE_COMMIT8 (8 hex) required", file=sys.stderr)
        return 1
    st = load_state()
    log(f"PIP TIDE start gross={GROSS} look={LOOK_H}h thresh={THRESH} "
        f"lock={LOCK} stop={STOP} dry={DRY}")
    while True:
        try:
            cycle(st)
        except Exception as exc:
            log(f"cycle error: {exc}")
        if DRY or os.environ.get("PT_ONCE") == "1":
            break
        time.sleep(POLL)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
