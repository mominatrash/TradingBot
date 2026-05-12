# ============================================================
# strategy_ote.py — ICT Optimal Trade Entry (OTE) Strategy
# ============================================================
# Logic:
#   1. Kill Zone filter (London Open OR New York Open)
#   2. Identify the Dealing Range (last significant swing high & low)
#   3. Detect an impulse move (strong trending candle)
#   4. Calculate Fibonacci retracement of the impulse
#   5. OTE Zone = 0.62 to 0.79 retracement (precise: 0.705)
#   6. Entry when price retraces INTO the OTE zone
#   7. Confirm with a rejection candle OR MSS on the retracement
#   8. SL = beyond the dealing range extreme + 2 pip buffer
#   9. TP = opposing extreme of the dealing range (1:2 RR minimum)
# ============================================================

from datetime import datetime, timezone, timedelta


# ============================================================
# SECTION 1 — KILL ZONES
# OTE works best during high-liquidity sessions
# ============================================================

KILL_ZONES = {
    "London Open":   (7,  0,  9, 30),   # 07:00 – 09:30 UTC
    "New York Open": (12, 0, 14,  0),   # 12:00 – 14:00 UTC
}

def get_kill_zone(dt_utc: datetime):
    """
    Returns the name of the active Kill Zone or None.
    OTE setups during Kill Zones have much higher probability.
    """
    h = dt_utc.hour
    m = dt_utc.minute
    current = h * 60 + m

    for name, (sh, sm, eh, em) in KILL_ZONES.items():
        if (sh * 60 + sm) <= current < (eh * 60 + em):
            return name
    return None


# ============================================================
# SECTION 2 — DEALING RANGE (Swing High & Low)
# ============================================================

def find_dealing_range(candles, lookback=50):
    """
    Finds the most recent significant Swing High and Swing Low
    to define the ICT Dealing Range.

    The dealing range is the most recent established high and low
    — NOT arbitrary points. We use a fractal approach:
    A Swing High = candle whose high is higher than 3 candles on each side.
    A Swing Low  = candle whose low  is lower  than 3 candles on each side.

    Returns:
      range_high: price of the swing high
      range_low:  price of the swing low
      high_index: candle index of the swing high
      low_index:  candle index of the swing low
    """
    window = candles[-lookback:] if len(candles) >= lookback else candles
    offset = len(candles) - len(window)  # adjust index back to full array

    swing_highs = []
    swing_lows  = []

    # Need at least 7 candles for 3-candle fractal on each side
    for i in range(3, len(window) - 3):
        pivot = window[i]

        # Swing High: highest of 7-candle window
        if all(pivot['high'] > window[i + d]['high'] for d in [-3, -2, -1, 1, 2, 3]):
            swing_highs.append((offset + i, pivot['high']))

        # Swing Low: lowest of 7-candle window
        if all(pivot['low'] < window[i + d]['low'] for d in [-3, -2, -1, 1, 2, 3]):
            swing_lows.append((offset + i, pivot['low']))

    if not swing_highs or not swing_lows:
        return None

    # Use the most recent swing high and low
    high_idx, range_high = swing_highs[-1]
    low_idx,  range_low  = swing_lows[-1]

    return {
        "range_high": range_high,
        "range_low":  range_low,
        "high_index": high_idx,
        "low_index":  low_idx,
    }


# ============================================================
# SECTION 3 — DETECT IMPULSE MOVE & TREND DIRECTION
# ============================================================

def detect_impulse_and_trend(candles, dealing_range):
    """
    Determines the trend direction from the dealing range structure.

    Bullish Trend:
      - The most recent swing LOW is higher than the previous one
      - OR price is currently above the midpoint of the dealing range
      - Impulse = the up-move from range_low to range_high

    Bearish Trend:
      - The most recent swing HIGH is lower than the previous one
      - OR price is currently below the midpoint of the dealing range
      - Impulse = the down-move from range_high to range_low

    Returns: 'Bullish' | 'Bearish' | None
    """
    if dealing_range is None:
        return None

    rh  = dealing_range["range_high"]
    rl  = dealing_range["range_low"]
    mid = (rh + rl) / 2

    # Use the last few candles to determine current price position
    last_close = candles[-1]['close']

    # Simple bias: if last close is above midpoint → bullish bias
    if last_close > mid:
        return "Bullish"
    elif last_close < mid:
        return "Bearish"

    return None


# ============================================================
# SECTION 4 — FIBONACCI OTE ZONE CALCULATOR
# ============================================================

# ICT OTE Fibonacci levels
FIB_OTE_LOW  = 0.62    # Start of OTE zone
FIB_OTE_MID  = 0.705   # Precise OTE level (highest probability)
FIB_OTE_HIGH = 0.79    # End of OTE zone

def calculate_ote_zone(dealing_range, trend):
    """
    Calculates the OTE price zone using Fibonacci retracement.

    For a BULLISH trend (retracement DOWN into OTE for a BUY):
      Fibonacci is drawn from LOW to HIGH of dealing range.
      OTE zone = price levels at 0.62 to 0.79 retracement
      Formula: OTE_price = HIGH - (fib_level × (HIGH - LOW))
      The zone is BELOW the midpoint — we BUY the dip here.

    For a BEARISH trend (retracement UP into OTE for a SELL):
      Fibonacci is drawn from HIGH to LOW of dealing range.
      OTE zone = price levels at 0.62 to 0.79 retracement
      Formula: OTE_price = LOW + (fib_level × (HIGH - LOW))
      The zone is ABOVE the midpoint — we SELL the rally here.

    Returns a dict with ote_top, ote_bottom, ote_705, trend.
    """
    if dealing_range is None or trend is None:
        return None

    rh   = dealing_range["range_high"]
    rl   = dealing_range["range_low"]
    rng  = rh - rl  # total range size

    if rng <= 0:
        return None

    if trend == "Bullish":
        # Price retraces DOWN — OTE zone is below the high
        # 0.62 retracement = high - (0.62 × range) → higher price in zone
        # 0.79 retracement = high - (0.79 × range) → lower price in zone
        ote_top    = rh - (FIB_OTE_LOW  * rng)   # 0.62 level (higher)
        ote_705    = rh - (FIB_OTE_MID  * rng)   # 0.705 precise level
        ote_bottom = rh - (FIB_OTE_HIGH * rng)   # 0.79 level (lower)

    else:  # Bearish
        # Price retraces UP — OTE zone is above the low
        # 0.62 retracement = low + (0.62 × range) → lower price in zone
        # 0.79 retracement = low + (0.79 × range) → higher price in zone
        ote_bottom = rl + (FIB_OTE_LOW  * rng)   # 0.62 level (lower)
        ote_705    = rl + (FIB_OTE_MID  * rng)   # 0.705 precise level
        ote_top    = rl + (FIB_OTE_HIGH * rng)   # 0.79 level (higher)

    return {
        "trend":      trend,
        "ote_top":    round(ote_top,    5),
        "ote_705":    round(ote_705,    5),
        "ote_bottom": round(ote_bottom, 5),
        "range_high": rh,
        "range_low":  rl,
    }


# ============================================================
# SECTION 5 — OTE ENTRY TRIGGER
# ============================================================

def check_ote_entry(current_price, ote_zone):
    """
    Checks if current price has entered the OTE zone.

    Bullish: price has retraced DOWN into the 0.62–0.79 zone → BUY
    Bearish: price has retraced UP   into the 0.62–0.79 zone → SELL

    We add a small 1-pip tolerance to catch near-misses.

    Returns True if price is inside the OTE zone.
    """
    if ote_zone is None:
        return False

    tolerance = 0.0001  # 1 pip tolerance

    return (ote_zone["ote_bottom"] - tolerance) <= current_price <= (ote_zone["ote_top"] + tolerance)


# ============================================================
# SECTION 6 — REJECTION CONFIRMATION
# ============================================================

def check_rejection(candles, trend):
    """
    Looks for a rejection candle at the OTE zone.
    This is the confirmation ICT recommends before entering.

    Bullish rejection (at OTE in uptrend):
      - Last candle has a lower wick (Low far below Open/Close)
      - Candle closes in upper half of its range → buyers rejecting lower prices

    Bearish rejection (at OTE in downtrend):
      - Last candle has an upper wick (High far above Open/Close)
      - Candle closes in lower half of its range → sellers rejecting higher prices

    Returns True if a rejection candle is present.
    """
    if len(candles) < 2:
        return False

    c = candles[-1]
    candle_range = c['high'] - c['low']

    if candle_range == 0:
        return False

    body_top    = max(c['open'], c['close'])
    body_bottom = min(c['open'], c['close'])
    body_size   = body_top - body_bottom

    upper_wick = c['high'] - body_top
    lower_wick = body_bottom - c['low']

    if trend == "Bullish":
        # Lower wick should be significant (> 40% of candle range)
        # Body should close in the upper half
        wick_significant = lower_wick > (candle_range * 0.4)
        close_upper_half = c['close'] > (c['low'] + candle_range * 0.5)
        return wick_significant and close_upper_half

    elif trend == "Bearish":
        # Upper wick should be significant (> 40% of candle range)
        # Body should close in the lower half
        wick_significant = upper_wick > (candle_range * 0.4)
        close_lower_half = c['close'] < (c['high'] - candle_range * 0.5)
        return wick_significant and close_lower_half

    return False


# ============================================================
# SECTION 7 — MASTER SIGNAL GENERATOR
# ============================================================

def generate_signal(candles, current_price, current_time_utc, atr_value=None):
    """
    ICT OTE Master Signal Generator.

    Sequential checks:
      1. Kill Zone active?
      2. Dealing Range identified?
      3. Trend direction clear?
      4. OTE zone calculated?
      5. Price inside OTE zone?
      6. Rejection candle confirmation?
      7. Calculate SL (beyond dealing range extreme) and TP (1:2 RR)

    SL for LONG:  range_low  - 2 pip buffer
    SL for SHORT: range_high + 2 pip buffer
    TP: entry ± (risk × 2) for minimum 1:2 RR
    """
    PIP_BUFFER = 0.0002  # 2 pip SL buffer beyond the range extreme

    result = {
        "signal":      None,
        "reason":      [],
        "entry":       None,
        "stop_loss":   None,
        "take_profit": None,
        "kill_zone":   None,
        "ote_zone":    None,
    }

    # ── Step 1: Kill Zone ──────────────────────────────────
    kz = get_kill_zone(current_time_utc)
    if kz is None:
        result["reason"].append("Outside Kill Zone")
        return result

    result["kill_zone"] = kz
    result["reason"].append(f"[OK] Kill Zone: {kz}")

    # Need enough candles for dealing range detection
    if len(candles) < 20:
        result["reason"].append("Not enough candles (need 20+)")
        return result

    # ── Step 2: Dealing Range ──────────────────────────────
    dealing_range = find_dealing_range(candles, lookback=60)
    if dealing_range is None:
        result["reason"].append("No dealing range found")
        return result

    result["reason"].append(
        f"[OK] Dealing Range: {dealing_range['range_low']:.5f} — {dealing_range['range_high']:.5f}"
    )

    # ── Step 3: Trend Direction ────────────────────────────
    trend = detect_impulse_and_trend(candles, dealing_range)
    if trend is None:
        result["reason"].append("Trend direction unclear")
        return result

    result["reason"].append(f"[OK] Trend: {trend}")

    # ── Step 4: OTE Zone ───────────────────────────────────
    ote_zone = calculate_ote_zone(dealing_range, trend)
    if ote_zone is None:
        result["reason"].append("OTE zone calculation failed")
        return result

    result["ote_zone"] = ote_zone
    result["reason"].append(
        f"[OK] OTE Zone: {ote_zone['ote_bottom']:.5f} — {ote_zone['ote_top']:.5f} "
        f"(0.705 = {ote_zone['ote_705']:.5f})"
    )

    # ── Step 5: Price in OTE Zone ──────────────────────────
    in_ote = check_ote_entry(current_price, ote_zone)
    if not in_ote:
        result["reason"].append(
            f"Price {current_price:.5f} not in OTE zone yet "
            f"({ote_zone['ote_bottom']:.5f}–{ote_zone['ote_top']:.5f})"
        )
        return result

    result["reason"].append(f"[OK] Price {current_price:.5f} is inside OTE zone")

    # ── Step 6: Rejection Confirmation ────────────────────
    rejection = check_rejection(candles, trend)
    if not rejection:
        result["reason"].append("No rejection candle yet — waiting for confirmation")
        return result

    result["reason"].append("[OK] Rejection candle confirmed at OTE")

    # ── Step 7: Calculate SL & TP ─────────────────────────
    rh = dealing_range["range_high"]
    rl = dealing_range["range_low"]

    if trend == "Bullish":
        entry = current_price
        sl    = rl - PIP_BUFFER          # SL below the dealing range low
        risk  = entry - sl
        tp    = entry + (risk * 2)       # 1:2 RR — targeting the range high

        result.update({
            "signal":      "LONG",
            "entry":       round(entry, 5),
            "stop_loss":   round(sl,    5),
            "take_profit": round(tp,    5),
        })
        result["reason"].append(
            f"LONG | Entry: {entry:.5f} | SL: {sl:.5f} | TP: {tp:.5f} | RR: 1:2"
        )

    elif trend == "Bearish":
        entry = current_price
        sl    = rh + PIP_BUFFER          # SL above the dealing range high
        risk  = sl - entry
        tp    = entry - (risk * 2)       # 1:2 RR — targeting the range low

        result.update({
            "signal":      "SHORT",
            "entry":       round(entry, 5),
            "stop_loss":   round(sl,    5),
            "take_profit": round(tp,    5),
        })
        result["reason"].append(
            f"SHORT | Entry: {entry:.5f} | SL: {sl:.5f} | TP: {tp:.5f} | RR: 1:2"
        )

    return result