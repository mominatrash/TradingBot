# ============================================================
# StrategyOTEv2.py — OTE Engine (Strict ICT Rules from Text)
# ============================================================
import pytz
from datetime import datetime, timezone

def get_pip_size(price):
    return 0.01 if price > 100 else 0.0001

def to_ny(dt_utc):
    ny_tz = pytz.timezone('America/New_York')
    return dt_utc.replace(tzinfo=pytz.utc).astimezone(ny_tz)

def is_in_judas_window(dt_utc):
    ny = to_ny(dt_utc)
    m = ny.hour * 60 + ny.minute
    return (120 <= m <= 300) or (420 <= m <= 600)

def get_swings(candles):
    highs, lows = [], []
    for i in range(2, len(candles) - 2):
        if candles[i]['high'] > max(candles[i-1]['high'], candles[i-2]['high'], candles[i+1]['high'], candles[i+2]['high']):
            highs.append({'index': i, 'price': candles[i]['high'], 'time': candles[i]['time']})
        if candles[i]['low'] < min(candles[i-1]['low'], candles[i-2]['low'], candles[i+1]['low'], candles[i+2]['low']):
            lows.append({'index': i, 'price': candles[i]['low'], 'time': candles[i]['time']})
    return highs, lows

def analyze_session(session_candles, pip_size):
    if len(session_candles) < 10:
        return {"stage": 1, "status": "Scanning...", "setup": None}

    is_jpy_or_gold = (pip_size == 0.01)
    is_gold = is_jpy_or_gold and session_candles[0]['close'] > 1000
    min_leg = 30.0 if is_gold else (15.0 if is_jpy_or_gold else 12.0)

    # حسب النص: 10 نقاط مسافة أمان (Buffer) للفوركس
    BUFFER_PIPS = 10.0 

    highs, lows = get_swings(session_candles)
    best_setup = None

    # OTE LONG (Bullish Impulse Move)
    for H in reversed(highs):
        valid_lows = [l for l in lows if l['index'] < H['index']]
        if not valid_lows: continue
        L = valid_lows[-1]

        leg = session_candles[L['index']:H['index']+1]
        if min(c['low'] for c in leg) < L['price'] or max(c['high'] for c in leg) > H['price']: continue
        
        leg_pips = (H['price'] - L['price']) / pip_size
        if leg_pips < min_leg: continue

        prev_highs = [h for h in highs if h['index'] < L['index']]
        if not prev_highs: continue
        if not any(c['close'] > prev_highs[-1]['price'] for c in leg): continue

        dist = H['price'] - L['price']
        fib_062, fib_079 = H['price'] - 0.62 * dist, H['price'] - 0.79 * dist
        
        fvg = None
        for i in range(L['index']+1, H['index']):
            c1, c3 = session_candles[i-1], session_candles[i+1]
            gap = c3['low'] - c1['high']
            if gap >= (1.5 * pip_size):
                if c1['high'] <= fib_062 and c3['low'] >= fib_079:
                    fvg = {"top": c3['low'], "bottom": c1['high'], "gap_pips": round(gap/pip_size, 1)}
                    break
        if not fvg: continue

        # التطبيق الحرفي للنص:
        # Stop Loss: Below the swing low (1.0 level) + 10 pips Buffer
        sl = L['price'] - (BUFFER_PIPS * pip_size)
        
        # Take Profit: At or above the recent high (0% level)
        tp = H['price']

        best_setup = {
            "direction": "LONG",
            "entry": fib_079,
            "stop_loss": sl,
            "take_profit": tp,
            "fvg": fvg, 
            "sweep_pips": round(leg_pips, 1)
        }
        break 

    # OTE SHORT (Bearish Impulse Move)
    if not best_setup:
        for L in reversed(lows):
            valid_highs = [h for h in highs if h['index'] < L['index']]
            if not valid_highs: continue
            H = valid_highs[-1]

            leg = session_candles[H['index']:L['index']+1]
            if max(c['high'] for c in leg) > H['price'] or min(c['low'] for c in leg) < L['price']: continue
            
            leg_pips = (H['price'] - L['price']) / pip_size
            if leg_pips < min_leg: continue

            prev_lows = [l for l in lows if l['index'] < H['index']]
            if not prev_lows: continue
            if not any(c['close'] < prev_lows[-1]['price'] for c in leg): continue

            dist = H['price'] - L['price']
            fib_062, fib_079 = L['price'] + 0.62 * dist, L['price'] + 0.79 * dist
            
            fvg = None
            for i in range(H['index']+1, L['index']):
                c1, c3 = session_candles[i-1], session_candles[i+1]
                gap = c1['low'] - c3['high']
                if gap >= (1.5 * pip_size):
                    if c3['high'] >= fib_062 and c1['low'] <= fib_079:
                        fvg = {"top": c1['low'], "bottom": c3['high'], "gap_pips": round(gap/pip_size, 1)}
                        break
            if not fvg: continue

            # التطبيق الحرفي للنص:
            # Stop Loss: Above the swing high (1.0 level) + 10 pips Buffer
            sl = H['price'] + (BUFFER_PIPS * pip_size)
            
            # Take Profit: At or below the recent low (0% level)
            tp = L['price']

            best_setup = {
                "direction": "SHORT",
                "entry": fib_079,
                "stop_loss": sl,
                "take_profit": tp,
                "fvg": fvg,
                "sweep_pips": round(leg_pips, 1)
            }
            break

    if best_setup:
        return {"stage": 4, "status": "OTE Found, Waiting Entry", "setup": best_setup}
    
    return {"stage": 3, "status": "No valid OTE setup", "setup": None}

_session_signals = {}

def reset_session_memory():
    global _session_signals
    _session_signals.clear()

def generate_signal(candles, current_price, current_time_utc, symbol=""):
    pip_size = get_pip_size(current_price)
    session_id = current_time_utc.strftime('%Y-%m-%d')
    memory_key = f"{symbol}_{session_id}"
    
    if memory_key in _session_signals:
        return {"signal": None, "stage": 5, "status": "Trade Executed Today"}
        
    if not is_in_judas_window(current_time_utc):
        return {"signal": None, "stage": 0, "status": "Market Closed"}

    ny = to_ny(current_time_utc)
    start_ny = ny.replace(hour=0, minute=0, second=0, microsecond=0)
    session_candles = [c for c in candles if to_ny(datetime.fromtimestamp(c['time'], tz=timezone.utc)) >= start_ny]
    
    analysis = analyze_session(session_candles, pip_size)
    setup = analysis["setup"]
    
    if not setup:
        return {"signal": None, "stage": analysis["stage"], "status": analysis["status"]}

    fvg = setup["fvg"]
    tol = 2 * pip_size
    
    if (fvg["bottom"] - tol) <= current_price <= (fvg["top"] + tol):
        _session_signals[memory_key] = True
        
        # التنفيذ الحرفي للنص: الـ TP و الـ SL ثابتان على الهيكل التنظيمي للسوق
        return {
            "signal": setup["direction"],
            "stage": 5,
            "status": "OTE EXECUTED",
            "entry": current_price,
            "stop_loss": setup["stop_loss"],
            "take_profit": setup["take_profit"] # الهدف 0% Level تماماً
        }
        
    return {"signal": None, "stage": 4, "status": f"Waiting Entry at {setup['entry']:.5f}"}