# ============================================================
# strategy.py — Full ICT Strategy Logic
# ============================================================

import MetaTrader5 as mt5
from datetime import datetime, timezone

# ============================================================
# SECTION 1 — KILL ZONES
# ============================================================

KILL_ZONES = {
    "London Open":    (7,  0,  9,  0),
    "New York Open":  (12, 0, 14,  0),
    "New York Close": (19, 0, 20,  0),
}

def get_active_kill_zone(dt: datetime):
    hour   = dt.hour
    minute = dt.minute
    for name, (sh, sm, eh, em) in KILL_ZONES.items():
        current = hour * 60 + minute
        start   = sh   * 60 + sm
        end     = eh   * 60 + em
        if start <= current < end:
            return name
    return None


# ============================================================
# SECTION 2 — BREAK OF STRUCTURE (BOS / CHoCH)
# ============================================================

def detect_bos_choch(candles):
    if len(candles) < 5:
        return {"type": None, "direction": None, "level": None}

    lookback   = candles[-6:-1]
    last       = candles[-1]
    swing_high = max(c['high'] for c in lookback)
    swing_low  = min(c['low']  for c in lookback)
    trend_up   = lookback[-1]['close'] > lookback[0]['close']

    if last['close'] > swing_high:
        return {"type": "BOS" if trend_up else "CHoCH", "direction": "Bullish", "level": swing_high}

    if last['close'] < swing_low:
        return {"type": "BOS" if not trend_up else "CHoCH", "direction": "Bearish", "level": swing_low}

    return {"type": None, "direction": None, "level": None}


# ============================================================
# SECTION 3 — ORDER BLOCKS
# ============================================================

def detect_order_block(candles, min_move_pips=3, pip_size=0.0001):
    if len(candles) < 6:
        return None

    min_move = min_move_pips * pip_size

    for i in range(len(candles) - 4, len(candles) - 1):
        current = candles[i]
        next_c  = candles[i + 1]

        # Bullish OB: bearish candle followed by strong up move
        if current['close'] < current['open']:
            move_up = next_c['close'] - current['high']
            if move_up >= min_move:
                return {"type": "Bullish OB", "high": current['high'], "low": current['low'], "index": i}

        # Bearish OB: bullish candle followed by strong down move
        if current['close'] > current['open']:
            move_down = current['low'] - next_c['close']
            if move_down >= min_move:
                return {"type": "Bearish OB", "high": current['high'], "low": current['low'], "index": i}

    return None


def price_in_order_block(price, ob):
    if ob is None:
        return False
    # Allow a small buffer (5 pips) around the OB zone
    buffer = 0.0005
    return (ob['low'] - buffer) <= price <= (ob['high'] + buffer)


# ============================================================
# SECTION 4 — FAIR VALUE GAPS (FVG)
# ============================================================

def detect_fvg(candles):
    fvgs = []
    for i in range(len(candles) - 3, max(len(candles) - 15, 0), -1):
        c1 = candles[i]
        c3 = candles[i + 2]

        # Bullish FVG: gap between c1 high and c3 low
        if c3['low'] > c1['high']:
            fvgs.append({"type": "Bullish FVG", "top": c3['low'], "bottom": c1['high'], "index": i})

        # Bearish FVG: gap between c3 high and c1 low
        elif c3['high'] < c1['low']:
            fvgs.append({"type": "Bearish FVG", "top": c1['low'], "bottom": c3['high'], "index": i})

    return fvgs


def price_in_fvg(price, fvg):
    if fvg is None:
        return False
    # Allow a small buffer (3 pips) around the FVG zone
    buffer = 0.0003
    return (fvg['bottom'] - buffer) <= price <= (fvg['top'] + buffer)


# ============================================================
# SECTION 5 — LIQUIDITY SWEEPS
# ============================================================

def detect_liquidity_sweep(candles):
    if len(candles) < 6:
        return None

    lookback   = candles[-6:-1]
    last       = candles[-1]
    swing_high = max(c['high'] for c in lookback)
    swing_low  = min(c['low']  for c in lookback)

    # Swept highs → expect drop
    if last['high'] > swing_high and last['close'] < swing_high:
        return {"type": "Bearish Sweep", "level": swing_high}

    # Swept lows → expect rise
    if last['low'] < swing_low and last['close'] > swing_low:
        return {"type": "Bullish Sweep", "level": swing_low}

    return None


# ============================================================
# SECTION 6 — SIGNAL GENERATOR
# Requires BOS/CHoCH + at least 2 out of 3 remaining conditions
# ============================================================

def generate_signal(candles, current_price, current_time_utc, atr_value=None):
    result = {
        "signal":      None,
        "reason":      [],
        "entry":       None,
        "stop_loss":   None,
        "take_profit": None,
        "kill_zone":   None
    }

    # ── Check 1: Kill Zone ─────────────────────────────────
    kz = get_active_kill_zone(current_time_utc)
    if kz is None:
        result["reason"].append("Outside Kill Zone — skip")
        return result
    result["kill_zone"] = kz
    result["reason"].append(f"[OK] Kill Zone: {kz}")

    # ── Check 2: BOS / CHoCH (required) ───────────────────
    bos = detect_bos_choch(candles)
    if bos["type"] is None:
        result["reason"].append("No BOS/CHoCH — skip")
        return result
    result["reason"].append(f"[OK] {bos['type']} ({bos['direction']}) at {bos['level']:.5f}")

    # ── Check 3: Order Block ───────────────────────────────
    ob      = detect_order_block(candles)
    near_ob = price_in_order_block(current_price, ob)
    result["reason"].append(
        f"[OK] {ob['type']} {ob['low']:.5f}-{ob['high']:.5f} | Price {'IN' if near_ob else 'NOT in'} OB"
        if ob else "No Order Block found"
    )

    # ── Check 4: Fair Value Gap ────────────────────────────
    fvgs       = detect_fvg(candles)
    active_fvg = next((f for f in fvgs if price_in_fvg(current_price, f)), None)
    result["reason"].append(
        f"[OK] Price inside {active_fvg['type']}" if active_fvg else "No active FVG at price"
    )

    # ── Check 5: Liquidity Sweep ───────────────────────────
    sweep = detect_liquidity_sweep(candles)
    result["reason"].append(
        f"[OK] {sweep['type']} at {sweep['level']:.5f}" if sweep else "No Liquidity Sweep"
    )

    # ══════════════════════════════════════════════════════
    # LONG: BOS bullish + at least 2 of the 3 other checks
    # ══════════════════════════════════════════════════════
    long_score = sum([
        ob is not None and ob["type"] == "Bullish OB" and near_ob,
        active_fvg is not None and active_fvg["type"] == "Bullish FVG",
        sweep is not None and sweep["type"] == "Bullish Sweep"
    ])

    if bos["direction"] == "Bullish" and long_score >= 2:
        entry = current_price
        sl    = (ob["low"] - 0.0002) if ob else (entry - 0.0015)
        risk  = entry - sl
        tp    = entry + (risk * 2)
        result.update({"signal": "LONG", "entry": entry, "stop_loss": sl, "take_profit": tp})
        result["reason"].append(f"LONG signal — score {long_score}/3")
        return result

    # ══════════════════════════════════════════════════════
    # SHORT: BOS bearish + at least 2 of the 3 other checks
    # ══════════════════════════════════════════════════════
    short_score = sum([
        ob is not None and ob["type"] == "Bearish OB" and near_ob,
        active_fvg is not None and active_fvg["type"] == "Bearish FVG",
        sweep is not None and sweep["type"] == "Bearish Sweep"
    ])

    if bos["direction"] == "Bearish" and short_score >= 2:
        entry = current_price
        sl    = (ob["high"] + 0.0002) if ob else (entry + 0.0015)
        risk  = sl - entry
        tp    = entry - (risk * 2)
        result.update({"signal": "SHORT", "entry": entry, "stop_loss": sl, "take_profit": tp})
        result["reason"].append(f"SHORT signal — score {short_score}/3")
        return result

    result["reason"].append(f"Conditions not aligned (L:{long_score}/3 S:{short_score}/3) — no trade")
    return result