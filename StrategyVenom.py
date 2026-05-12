# ============================================================
# StrategyVenom.py — ICT Venom Model Engine v1
# ============================================================
#
# Rules from the ICT Venom guide:
#   1. Three 90-min windows (NY local): 01:30-03:00, 08:00-09:30, 12:00-13:30
#   2. Mark range high/low during the window — NO trades inside window
#   3. After window ends, wait for sweep of range high/low within 30 min
#   4. Sweep must leave an FVG behind
#   5. Reversal creates opposing FVG → BPR (Balanced Price Range)
#   6. Wait for MSS / CISD confirmation — do NOT trade BPR alone
#   7. Enter on retrace to PD array (BPR mid or reversal FVG)
#   8. SL: 10-20 ticks beyond swept extreme (15-tick default)
#   9. TP: opposite extreme of the 90-min range
#  10. If no sweep in 30 min after window → skip (rangy day)
#  11. Only 1 trade per window per day per symbol
# ============================================================

from datetime import datetime, timezone
import pytz

# ── 90-Minute Venom Windows (New York local time) ───────────
VENOM_WINDOWS = [
    ("Pre-London", 1 * 60 + 30, 3 * 60),       # 01:30 – 03:00
    ("Pre-NY",     8 * 60,      9 * 60 + 30),  # 08:00 – 09:30
    ("NY PM",      12 * 60,     13 * 60 + 30), # 12:00 – 13:30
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


def get_stop_buffer(symbol: str) -> float:
    """
    Stop-loss buffer beyond the swept extreme.
    Text says 10-20 ticks; we use 15-tick equivalent per asset class.
    """
    sym = symbol.upper()
    if "XAU" in sym or "GOLD" in sym:
        return 0.50          # ~50 pips gold
    if "JPY" in sym:
        return 0.15          # ~15 pips JPY
    if any(x in sym for x in ["NAS", "US30", "SPX", "US500", "USTEC", "S&P"]):
        return 15.0          # 15 points indices
    return 0.00015           # 1.5 pips forex majors


def in_venom_window(dt_utc: datetime):
    ny = to_ny(dt_utc)
    m = ny.hour * 60 + ny.minute
    for name, start, end in VENOM_WINDOWS:
        if start <= m < end:
            return True, name, start, end
    return False, "", 0, 0


def window_has_ended(dt_utc: datetime, win_end: int) -> bool:
    ny = to_ny(dt_utc)
    m = ny.hour * 60 + ny.minute
    return m >= win_end


# ── FVG Detection ───────────────────────────────────────────

def find_fvg(candles: list, around_idx: int, direction: str):
    """Find FVG around a specific index (±2 candles)."""
    start = max(1, around_idx - 2)
    end = min(len(candles) - 1, around_idx + 3)
    for i in range(start, end):
        if i < 1 or i + 1 >= len(candles):
            continue
        c_prev = candles[i - 1]
        c_curr = candles[i]
        c_next = candles[i + 1]
        pip_size = get_pip_size(c_curr['close'])
        min_gap = 1 * pip_size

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


def find_fvg_in_slice(candles: list, start_idx: int, end_idx: int, direction: str):
    """Search for any FVG within a slice of candles."""
    s = max(1, start_idx)
    e = min(len(candles) - 1, end_idx)
    for i in range(s, e):
        fvg = find_fvg(candles, i, direction)
        if fvg:
            return fvg
    return None


# ── Sweep Detection ─────────────────────────────────────────

def detect_sweep(candles: list, range_high: float, range_low: float,
                 pip_size: float, min_sweep_pips: float = 3.0):
    """
    Look for a sweep beyond the 90-min range within the post-window candles.
    Returns: dict with direction, sweep_idx, sweep_price, fvg, etc.
    """
    min_pierce = min_sweep_pips * pip_size
    max_look = min(6, len(candles))  # 30 minutes max (6 M5 candles)

    for i in range(max_look):
        c = candles[i]

        # Bullish sweep: price breaks below range low
        if range_low - c['low'] >= min_pierce:
            # Sweep move should create a bearish FVG
            fvg = find_fvg_in_slice(candles, max(0, i - 2), min(len(candles), i + 3), "BEARISH")
            if fvg:
                return {
                    "direction": "LONG",
                    "sweep_idx": i,
                    "sweep_price": c['low'],
                    "range_level": range_low,
                    "fvg": fvg,
                    "sweep_pips": round((range_low - c['low']) / pip_size, 1),
                }

        # Bearish sweep: price breaks above range high
        if c['high'] - range_high >= min_pierce:
            fvg = find_fvg_in_slice(candles, max(0, i - 2), min(len(candles), i + 3), "BULLISH")
            if fvg:
                return {
                    "direction": "SHORT",
                    "sweep_idx": i,
                    "sweep_price": c['high'],
                    "range_level": range_high,
                    "fvg": fvg,
                    "sweep_pips": round((c['high'] - range_high) / pip_size, 1),
                }

    return None


# ── MSS / CISD Detection ────────────────────────────────────

def detect_mss(candles: list, sweep_idx: int, direction: str):
    """
    After sweep, look for Market Structure Shift / CISD.
    Bullish MSS: close above the high of the 3 candles before sweep
    Bearish MSS: close below the low of the 3 candles before sweep
    Also requires an opposing FVG (reversal FVG) around the MSS candle.
    """
    if sweep_idx >= len(candles) - 1:
        return None

    post = candles[sweep_idx + 1:]
    if len(post) < 3:
        return None

    # Reference level for structure break
    pre_window = candles[max(0, sweep_idx - 3): sweep_idx]
    if direction == "LONG":
        ref_high = max(c['high'] for c in pre_window) if pre_window else candles[sweep_idx]['high']
    else:
        ref_low = min(c['low'] for c in pre_window) if pre_window else candles[sweep_idx]['low']

    max_search = min(12, len(post))  # 1 hour max for MSS to form

    for i in range(max_search):
        c = post[i]
        rev_dir = "BULLISH" if direction == "LONG" else "BEARISH"

        if direction == "LONG":
            # Close above reference high = bullish MSS
            if c['close'] > ref_high:
                rev_fvg = find_fvg_in_slice(post, max(0, i - 2), min(len(post), i + 3), rev_dir)
                if rev_fvg:
                    return {
                        "mss_idx": sweep_idx + 1 + i,
                        "mss_candle": c,
                        "fvg": rev_fvg,
                    }
        else:
            # Close below reference low = bearish MSS
            if c['close'] < ref_low:
                rev_fvg = find_fvg_in_slice(post, max(0, i - 2), min(len(post), i + 3), rev_dir)
                if rev_fvg:
                    return {
                        "mss_idx": sweep_idx + 1 + i,
                        "mss_candle": c,
                        "fvg": rev_fvg,
                    }

    return None


# ── BPR (Balanced Price Range) ──────────────────────────────

def calculate_bpr(sweep_fvg: dict, rev_fvg: dict, direction: str) -> dict | None:
    """
    BPR = overlap of sweep FVG and reversal FVG.
    """
    if not sweep_fvg or not rev_fvg:
        return None

    # Overlap interval
    bottom = max(sweep_fvg["bottom"], rev_fvg["bottom"])
    top = min(sweep_fvg["top"], rev_fvg["top"])

    if top > bottom:
        return {"top": top, "bottom": bottom, "mid": (top + bottom) / 2}
    return None


# ── Main Signal Generator (Live / Forward Test) ─────────────

def generate_signal(candles: list, current_price: float,
                    current_time_utc: datetime, symbol: str = "") -> dict:
    no_signal = {
        "signal": None, "entry": None, "stop_loss": None,
        "take_profit": None, "direction": None, "swept_level": None,
        "sweep_pips": None, "fvg": None, "kill_zone": None,
        "reason": [],
    }

    if len(candles) < 30:
        no_signal["reason"] = ["Need 30+ candles"]
        return no_signal

    ny_now = to_ny(current_time_utc)
    m_now = ny_now.hour * 60 + ny_now.minute
    today_str = ny_now.strftime('%Y-%m-%d')

    # ── Do NOT trade inside a window (mistake #1: pre-positioning) ──
    in_win, win_name, win_start, win_end = in_venom_window(current_time_utc)
    if in_win:
        no_signal["reason"] = [f"Inside {win_name} window — building range only"]
        return no_signal

    # Filter today's candles
    today_candles = []
    for c in candles:
        dt = datetime.fromtimestamp(c['time'], tz=timezone.utc)
        if to_ny(dt).strftime('%Y-%m-%d') == today_str:
            today_candles.append(c)

    if len(today_candles) < 10:
        no_signal["reason"] = ["Not enough candles today"]
        return no_signal

    pip_size = get_pip_size(today_candles[-1]['close'])
    min_sweep = get_min_sweep_pips(symbol)
    buffer = get_stop_buffer(symbol)

    # Check each window that has already ended today
    for wname, wstart, wend in VENOM_WINDOWS:
        if m_now < wend:
            continue  # window hasn't finished yet

        # ── Build 90-min range ──
        window_candles = []
        for c in today_candles:
            dt = datetime.fromtimestamp(c['time'], tz=timezone.utc)
            m = dt.astimezone(NY_TZ).hour * 60 + dt.astimezone(NY_TZ).minute
            if wstart <= m < wend:
                window_candles.append(c)

        if len(window_candles) < 3:
            continue

        range_high = max(c['high'] for c in window_candles)
        range_low = min(c['low'] for c in window_candles)

        # ── Post-window candles up to now ──
        post_window = []
        for c in today_candles:
            dt = datetime.fromtimestamp(c['time'], tz=timezone.utc)
            m = dt.astimezone(NY_TZ).hour * 60 + dt.astimezone(NY_TZ).minute
            if wend <= m <= m_now:
                post_window.append(c)

        if len(post_window) < 3:
            continue

        # ── 1. Sweep detection (max 30 min after window) ──
        sweep = detect_sweep(post_window, range_high, range_low, pip_size, min_sweep)
        if not sweep:
            continue

        direction = sweep["direction"]
        sweep_idx = sweep["sweep_idx"]
        sweep_candle = post_window[sweep_idx]
        sweep_fvg = sweep["fvg"]

        # ── 2. Reversal + MSS/CISD (mistake #2: don't trade BPR alone) ──
        mss = detect_mss(post_window, sweep_idx, direction)
        if not mss:
            continue

        rev_fvg = mss["fvg"]

        # ── 3. BPR calculation ──
        bpr = calculate_bpr(sweep_fvg, rev_fvg, direction)

        # ── 4. Entry level = BPR mid or reversal FVG edge ──
        if bpr:
            entry = bpr["mid"]
        else:
            entry = rev_fvg["bottom"] if direction == "LONG" else rev_fvg["top"]

        # ── 5. Check if current price is at entry (retrace) ──
        tol = 2 * pip_size
        if direction == "LONG":
            if current_price > entry + tol:
                continue  # already above entry, missed retrace
            if current_price < entry - 10 * pip_size:
                continue  # too far down, structure likely broken
        else:
            if current_price < entry - tol:
                continue
            if current_price > entry + 10 * pip_size:
                continue

        # ── 6. SL / TP ──
        if direction == "LONG":
            sl = sweep_candle['low'] - buffer
            tp = range_high  # opposite extreme (mistake #5: don't close at BPR)
        else:
            sl = sweep_candle['high'] + buffer
            tp = range_low

        risk = abs(entry - sl)
        rew = abs(tp - entry)
        if risk == 0 or rew / risk < 1.5:
            continue

        return {
            "signal": direction,
            "entry": round(entry, 5),
            "stop_loss": round(sl, 5),
            "take_profit": round(tp, 5),
            "direction": direction,
            "swept_level": round(sweep_candle['low'] if direction == "LONG" else sweep_candle['high'], 5),
            "sweep_pips": sweep["sweep_pips"],
            "fvg": rev_fvg,
            "bpr": bpr,
            "kill_zone": wname,
            "reason": [f"Venom {direction} | {wname} | Sweep {sweep['sweep_pips']}p | R:R {rew/risk:.2f}"],
        }

    no_signal["reason"] = ["No valid Venom setup"]
    return no_signal


# ── Session-Level Analysis (Backtest) ───────────────────────

def analyze_venom_window(candles: list, range_high: float, range_low: float,
                         pip_size: float, symbol: str = "") -> dict | None:
    """
    Backtest helper: given post-window candles, detect full Venom sequence.
    Returns signal dict if valid, else None.
    """
    if len(candles) < 3:
        return None

    min_sweep = get_min_sweep_pips(symbol)
    buffer = get_stop_buffer(symbol)

    # 1. Sweep
    sweep = detect_sweep(candles, range_high, range_low, pip_size, min_sweep)
    if not sweep:
        return None

    direction = sweep["direction"]
    sweep_idx = sweep["sweep_idx"]
    sweep_candle = candles[sweep_idx]
    sweep_fvg = sweep["fvg"]

    # 2. MSS + Reversal FVG
    mss = detect_mss(candles, sweep_idx, direction)
    if not mss:
        return None

    rev_fvg = mss["fvg"]

    # 3. BPR
    bpr = calculate_bpr(sweep_fvg, rev_fvg, direction)

    # 4. Entry level
    if bpr:
        entry = bpr["mid"]
    else:
        entry = rev_fvg["bottom"] if direction == "LONG" else rev_fvg["top"]

    # 5. SL / TP
    if direction == "LONG":
        sl = sweep_candle['low'] - buffer
        tp = range_high
    else:
        sl = sweep_candle['high'] + buffer
        tp = range_low

    risk = abs(entry - sl)
    rew = abs(tp - entry)
    if risk == 0 or rew / risk < 1.5:
        return None

    return {
        "signal": direction,
        "entry": round(entry, 5),
        "stop_loss": round(sl, 5),
        "take_profit": round(tp, 5),
        "direction": direction,
        "swept_level": round(sweep_candle['low'] if direction == "LONG" else sweep_candle['high'], 5),
        "sweep_pips": sweep["sweep_pips"],
        "fvg": rev_fvg,
        "bpr": bpr,
        "sweep_candle_time": sweep_candle['time'],
        "mss_candle_time": mss["mss_candle"]['time'],
        "reason": [f"Venom {direction} | Sweep {sweep['sweep_pips']}p | R:R {rew/risk:.2f}"],
    }


# ── Session Memory ──────────────────────────────────────────

_session_memory = {}

def reset_session_memory():
    global _session_memory
    _session_memory = {}