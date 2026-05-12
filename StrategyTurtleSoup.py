# ============================================================
# StrategyTurtleSoup.py — ICT Turtle Soup Strategy Engine v3
# ============================================================
#
# v3 Fixes:
#   1. Added NY PM kill zone (13:00-14:30 NY)
#   2. Backtest context fixed — full history used for ADR/swings
#   3. generate_signal scans recent candles for sweep+MSS
#   4. Swing detection finds MOST RECENT valid high/low
#   5. Relaxed ranging filter (0.60 ADR), range limit (0.90 ADR)
#   6. MSS threshold 1.2x avg body (was 1.5x) + 2-pip floor
#   7. Sweep wick requirement 0.3x body (was 0.5x)
#   8. FVG min gap 1 pip (was 2), search window ±5 (was ±2)
#   9. Swing min age 5 candles (was 10), lookback 50 (was 30)
# ============================================================

from datetime import datetime, timezone
import pytz

# ── Kill-Zone Windows (New York local time) ─────────────────
KILL_ZONES = [
    ("London Open", 2 * 60,       3 * 60 + 30),
    ("NY AM Open",  7 * 60,       8 * 60 + 30),
    ("NY PM Open",  13 * 60,      14 * 60 + 30),
]

NY_TZ = pytz.timezone("America/New_York")

MIN_SWEEP_PIPS = {
    "default": 3.0,
    "jpy":     5.0,
    "xau":    20.0,
    "index":  10.0,
}


# ── Helpers ─────────────────────────────────────────────────

def to_ny(dt_utc: datetime) -> datetime:
    return dt_utc.astimezone(NY_TZ)


def get_pip_size(price: float) -> float:
    if price > 500:
        return 0.10
    elif price > 50:
        return 0.01
    else:
        return 0.0001


def get_min_sweep_pips(symbol: str) -> float:
    sym = symbol.upper()
    if "XAU" in sym or "GOLD" in sym:
        return MIN_SWEEP_PIPS["xau"]
    if "JPY" in sym:
        return MIN_SWEEP_PIPS["jpy"]
    if any(x in sym for x in ["NAS", "US30", "SPX", "US500", "USTEC", "S&P"]):
        return MIN_SWEEP_PIPS["index"]
    return MIN_SWEEP_PIPS["default"]


def in_kill_zone(dt_utc: datetime):
    ny = to_ny(dt_utc)
    m  = ny.hour * 60 + ny.minute
    for name, start, end in KILL_ZONES:
        if start <= m < end:
            return True, name
    return False, ""


def is_in_kill_zone(dt_utc: datetime) -> bool:
    valid, _ = in_kill_zone(dt_utc)
    return valid


# ── Average Daily Range ──────────────────────────────────────

def calc_adr(candles: list, days: int = 14) -> float:
    daily = {}
    for c in candles:
        day = datetime.fromtimestamp(c['time'], tz=timezone.utc).strftime('%Y-%m-%d')
        if day not in daily:
            daily[day] = {"high": c['high'], "low": c['low']}
        else:
            daily[day]["high"] = max(daily[day]["high"], c['high'])
            daily[day]["low"]  = min(daily[day]["low"],  c['low'])
    sorted_days = sorted(daily.keys())[-days:]
    if not sorted_days:
        return 0
    ranges = [daily[d]["high"] - daily[d]["low"] for d in sorted_days]
    return sum(ranges) / len(ranges)


# ── Range Detection (ADR-aware) ──────────────────────────────

def find_range(candles: list, lookback: int = 50):
    if len(candles) < lookback:
        return None
    recent      = candles[-lookback:]
    pip_size    = get_pip_size(recent[-1]['close'])
    range_high  = max(c['high'] for c in recent)
    range_low   = min(c['low']  for c in recent)
    height      = range_high - range_low
    height_pips = height / pip_size
    if height_pips < 10:
        return None
    adr = calc_adr(candles, days=14)
    if adr > 0 and height > adr * 0.90:
        return None
    return {
        "high": range_high, "low": range_low,
        "height_pips": round(height_pips, 1), "pip_size": pip_size,
    }


# ── Swing Detection (MOST RECENT aged swing) ─────────────────

def find_swing_high(candles: list, lookback: int = 50, min_age: int = 5):
    window = candles[-(lookback + min_age):] if len(candles) >= lookback + min_age else candles
    n = len(window)
    for i in range(n - min_age - 1, 1, -1):
        if (window[i]['high'] > window[i-1]['high'] and
            window[i]['high'] > window[i-2]['high'] and
            window[i]['high'] > window[i+1]['high'] and
            window[i]['high'] > window[i+2]['high']):
            return window[i]['high']
    return None


def find_swing_low(candles: list, lookback: int = 50, min_age: int = 5):
    window = candles[-(lookback + min_age):] if len(candles) >= lookback + min_age else candles
    n = len(window)
    for i in range(n - min_age - 1, 1, -1):
        if (window[i]['low'] < window[i-1]['low'] and
            window[i]['low'] < window[i-2]['low'] and
            window[i]['low'] < window[i+1]['low'] and
            window[i]['low'] < window[i+2]['low']):
            return window[i]['low']
    return None


# ── Average Body Size ────────────────────────────────────────

def avg_body(candles: list, n: int = 20) -> float:
    recent = candles[-n:] if len(candles) >= n else candles
    bodies = [abs(c['close'] - c['open']) for c in recent]
    return sum(bodies) / len(bodies) if bodies else 0


# ── Sweep Detection ──────────────────────────────────────────

def detect_sweep(candle: dict, level: float, direction: str,
                 pip_size: float, min_sweep_pips: float = 3.0) -> bool:
    body_top    = max(candle['open'], candle['close'])
    body_bottom = min(candle['open'], candle['close'])
    min_pierce  = min_sweep_pips * pip_size
    body_size   = abs(candle['close'] - candle['open'])
    buffer      = pip_size  # allow 1-pip close beyond

    if direction == "HIGH":
        if candle['high'] - level < min_pierce:
            return False
        if body_top > level + buffer:
            return False
        upper_wick = candle['high'] - body_top
        if body_size > 0 and upper_wick < body_size * 0.3:
            return False
        return True

    elif direction == "LOW":
        if level - candle['low'] < min_pierce:
            return False
        if body_bottom < level - buffer:
            return False
        lower_wick = body_bottom - candle['low']
        if body_size > 0 and lower_wick < body_size * 0.3:
            return False
        return True

    return False


# ── FVG Detection ────────────────────────────────────────────

def find_fvg(candles: list, around_idx: int, direction: str):
    start = max(1, around_idx - 5)
    end   = min(len(candles) - 1, around_idx + 6)
    for i in range(start, end):
        if i < 1 or i + 1 >= len(candles):
            continue
        c_prev   = candles[i - 1]
        c_curr   = candles[i]
        c_next   = candles[i + 1]
        pip_size = get_pip_size(c_curr['close'])
        min_gap  = 1 * pip_size

        if direction == "BULLISH":
            gap = c_next['low'] - c_prev['high']
            if gap >= min_gap:
                return {
                    "top": c_next['low'], "bottom": c_prev['high'],
                    "mid": (c_next['low'] + c_prev['high']) / 2,
                    "gap_pips": round(gap / pip_size, 1), "anchor_idx": i,
                }
        elif direction == "BEARISH":
            gap = c_prev['low'] - c_next['high']
            if gap >= min_gap:
                return {
                    "top": c_prev['low'], "bottom": c_next['high'],
                    "mid": (c_prev['low'] + c_next['high']) / 2,
                    "gap_pips": round(gap / pip_size, 1), "anchor_idx": i,
                }
    return None


# ── MSS Detection (displacement required) ───────────────────

def detect_mss(candles: list, direction: str, from_idx: int):
    search    = candles[from_idx: from_idx + 20]
    threshold = max(avg_body(candles, n=20) * 1.2, 2 * get_pip_size(candles[-1]['close']))
    if len(search) < 1:
        return None

    if direction == "BEARISH_MSS":
        pre = candles[max(0, from_idx - 20): from_idx]
        if not pre:
            return None
        swing_low_to_break = min(c['low'] for c in pre)
        for i, c in enumerate(search):
            body = abs(c['close'] - c['open'])
            if c['close'] < swing_low_to_break and body >= threshold:
                abs_idx = from_idx + i
                fvg = find_fvg(candles, abs_idx, "BEARISH")
                if fvg is None:
                    continue
                return {"mss_index": abs_idx, "mss_candle": c,
                        "broken_level": swing_low_to_break, "fvg": fvg}

    elif direction == "BULLISH_MSS":
        pre = candles[max(0, from_idx - 20): from_idx]
        if not pre:
            return None
        swing_high_to_break = max(c['high'] for c in pre)
        for i, c in enumerate(search):
            body = abs(c['close'] - c['open'])
            if c['close'] > swing_high_to_break and body >= threshold:
                abs_idx = from_idx + i
                fvg = find_fvg(candles, abs_idx, "BULLISH")
                if fvg is None:
                    continue
                return {"mss_index": abs_idx, "mss_candle": c,
                        "broken_level": swing_high_to_break, "fvg": fvg}

    return None


# ── Ranging Filter ────────────────────────────────────────────

def is_ranging(candles: list, lookback: int = 50) -> bool:
    if len(candles) < lookback:
        return True
    adr = calc_adr(candles, days=14)
    if adr == 0:
        return True
    net_move = abs(candles[-1]['close'] - candles[-lookback]['close'])
    return net_move <= adr * 0.60


# ── M15 Bias (built from M1/M5) ─────────────────────────────

def get_m15_bias(candles_m1: list):
    if len(candles_m1) < 30:
        return None
    m15 = {}
    for c in candles_m1:
        bucket = (c['time'] // 900) * 900
        if bucket not in m15:
            m15[bucket] = {"open": c['open'], "high": c['high'],
                           "low": c['low'],   "close": c['close']}
        else:
            m15[bucket]['high']  = max(m15[bucket]['high'],  c['high'])
            m15[bucket]['low']   = min(m15[bucket]['low'],   c['low'])
            m15[bucket]['close'] = c['close']
    keys = sorted(m15.keys())
    if len(keys) < 3:
        return None
    last = m15[keys[-2]]
    if last['close'] > last['open']:   return "BULLISH"
    if last['close'] < last['open']:   return "BEARISH"
    return None


# ── Main Signal Generator ─────────────────────────────────────

def generate_signal(candles: list, current_price: float,
                    current_time_utc: datetime, symbol: str = "") -> dict:
    no_signal = {
        "signal": None, "entry": None, "stop_loss": None,
        "take_profit": None, "direction": None, "swept_level": None,
        "sweep_pips": None, "fvg": None, "mss_index": None,
        "kill_zone": None, "reason": [],
    }

    if len(candles) < 50:
        no_signal["reason"] = ["Need 50+ candles"]
        return no_signal

    pip_size       = get_pip_size(candles[-1]['close'])
    min_sweep_pips = get_min_sweep_pips(symbol)

    in_kz, kz_name = in_kill_zone(current_time_utc)
    if not in_kz:
        ny = to_ny(current_time_utc)
        no_signal["reason"] = [f"Outside kill zone (NY: {ny.strftime('%H:%M')})"]
        return no_signal

    if not is_ranging(candles):
        no_signal["reason"] = ["Trending market"]
        return no_signal

    range_data = find_range(candles)
    if range_data is None:
        no_signal["reason"] = ["No valid range"]
        return no_signal

    swing_high = find_swing_high(candles, lookback=50, min_age=5)
    swing_low  = find_swing_low(candles,  lookback=50, min_age=5)
    if swing_high is None or swing_low is None:
        no_signal["reason"] = ["No aged swing levels"]
        return no_signal

    m15_bias  = get_m15_bias(candles)
    max_sweep_age = 5

    for sweep_offset in range(1, max_sweep_age + 1):
        sweep_idx = len(candles) - sweep_offset
        if sweep_idx < 5:
            break
        sweep_candle = candles[sweep_idx]

        # ── Bearish Setup ────────────────────────────────────
        if detect_sweep(sweep_candle, swing_high, "HIGH", pip_size, min_sweep_pips):
            if m15_bias == "BULLISH":
                continue

            pre = candles[max(0, sweep_idx - 20):sweep_idx]
            if not pre:
                continue
            swing_low_to_break = min(c['low'] for c in pre)
            threshold = max(avg_body(candles, n=20) * 1.2, 2 * pip_size)

            for mss_offset in range(sweep_idx + 1, len(candles)):
                mss_candle = candles[mss_offset]
                body = abs(mss_candle['close'] - mss_candle['open'])
                if mss_candle['close'] < swing_low_to_break and body >= threshold:
                    fvg = find_fvg(candles, mss_offset, "BEARISH")
                    if fvg is None:
                        continue

                    entry       = fvg["top"]
                    stop_loss   = sweep_candle['high'] + 3 * pip_size
                    take_profit = range_data["low"]
                    risk  = abs(entry - stop_loss)
                    rew   = abs(entry - take_profit)
                    if risk == 0 or rew / risk < 2.0:
                        continue

                    sweep_pips = round((sweep_candle['high'] - swing_high) / pip_size, 1)
                    return {
                        "signal": "SHORT", "entry": round(entry, 5),
                        "stop_loss": round(stop_loss, 5), "take_profit": round(take_profit, 5),
                        "direction": "BEARISH", "swept_level": round(swing_high, 5),
                        "sweep_pips": sweep_pips, "fvg": fvg,
                        "mss_index": mss_offset, "kill_zone": kz_name,
                        "reason": [f"Bearish TS | sweep {sweep_pips}p | MSS+FVG | {kz_name} | R:R {rew/risk:.2f}"],
                    }

        # ── Bullish Setup ────────────────────────────────────
        if detect_sweep(sweep_candle, swing_low, "LOW", pip_size, min_sweep_pips):
            if m15_bias == "BEARISH":
                continue

            pre = candles[max(0, sweep_idx - 20):sweep_idx]
            if not pre:
                continue
            swing_high_to_break = max(c['high'] for c in pre)
            threshold = max(avg_body(candles, n=20) * 1.2, 2 * pip_size)

            for mss_offset in range(sweep_idx + 1, len(candles)):
                mss_candle = candles[mss_offset]
                body = abs(mss_candle['close'] - mss_candle['open'])
                if mss_candle['close'] > swing_high_to_break and body >= threshold:
                    fvg = find_fvg(candles, mss_offset, "BULLISH")
                    if fvg is None:
                        continue

                    entry       = fvg["bottom"]
                    stop_loss   = sweep_candle['low'] - 3 * pip_size
                    take_profit = range_data["high"]
                    risk  = abs(entry - stop_loss)
                    rew   = abs(take_profit - entry)
                    if risk == 0 or rew / risk < 2.0:
                        continue

                    sweep_pips = round((swing_low - sweep_candle['low']) / pip_size, 1)
                    return {
                        "signal": "LONG", "entry": round(entry, 5),
                        "stop_loss": round(stop_loss, 5), "take_profit": round(take_profit, 5),
                        "direction": "BULLISH", "swept_level": round(swing_low, 5),
                        "sweep_pips": sweep_pips, "fvg": fvg,
                        "mss_index": mss_offset, "kill_zone": kz_name,
                        "reason": [f"Bullish TS | sweep {sweep_pips}p | MSS+FVG | {kz_name} | R:R {rew/risk:.2f}"],
                    }

    no_signal["reason"] = ["No valid setup"]
    return no_signal


# ── Session-Level Analysis (backtest compatibility) ─────────

def analyze_kill_zone_window(candles: list, pip_size: float,
                              symbol: str = "") -> dict | None:
    if len(candles) < 15:
        return None
    min_sweep_pips = get_min_sweep_pips(symbol)
    if not is_ranging(candles, lookback=min(50, len(candles))):
        return None
    range_data = find_range(candles, lookback=min(50, len(candles)))
    if range_data is None:
        return None
    swing_high = find_swing_high(candles, lookback=min(50, len(candles)), min_age=5)
    swing_low  = find_swing_low(candles,  lookback=min(50, len(candles)), min_age=5)
    if swing_high is None or swing_low is None:
        return None

    for i, candle in enumerate(candles):
        bs = detect_sweep(candle, swing_high, "HIGH", pip_size, min_sweep_pips)
        us = detect_sweep(candle, swing_low,  "LOW",  pip_size, min_sweep_pips)

        if bs:
            mss = detect_mss(candles, "BEARISH_MSS", from_idx=i)
            if mss is None: continue
            fvg = mss["fvg"]
            entry = fvg["top"]
            sl = candle['high'] + 3 * pip_size
            tp = range_data["low"]
            risk = abs(entry - sl); rew = abs(entry - tp)
            if risk == 0 or rew / risk < 2.0: continue
            return {
                "direction": "SHORT", "entry": round(entry, 5),
                "stop_loss": round(sl, 5), "take_profit": round(tp, 5),
                "swept_level": round(swing_high, 5),
                "sweep_pips": round((candle['high'] - swing_high) / pip_size, 1),
                "fvg": fvg, "range_data": range_data,
                "sweep_candle_time": candle['time'], "mss_index": mss["mss_index"],
            }

        if us:
            mss = detect_mss(candles, "BULLISH_MSS", from_idx=i)
            if mss is None: continue
            fvg = mss["fvg"]
            entry = fvg["bottom"]
            sl = candle['low'] - 3 * pip_size
            tp = range_data["high"]
            risk = abs(entry - sl); rew = abs(tp - entry)
            if risk == 0 or rew / risk < 2.0: continue
            return {
                "direction": "LONG", "entry": round(entry, 5),
                "stop_loss": round(sl, 5), "take_profit": round(tp, 5),
                "swept_level": round(swing_low, 5),
                "sweep_pips": round((swing_low - candle['low']) / pip_size, 1),
                "fvg": fvg, "range_data": range_data,
                "sweep_candle_time": candle['time'], "mss_index": mss["mss_index"],
            }
    return None


# ── Session Memory ────────────────────────────────────────────

_session_memory = {}

def reset_session_memory():
    global _session_memory
    _session_memory = {}