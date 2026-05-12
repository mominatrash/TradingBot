# ============================================================
# strategy_judas.py — ICT Judas Swing (V11 - Premium/Discount & 1:2 RR)
# ============================================================

from datetime import datetime, timezone, timedelta

PIP_FOREX      = 0.0001
PIP_GOLD       = 0.1     
MIN_SWEEP_PIPS = 8       
MIN_FVG_PIPS   = 1.0     
SL_BUFFER_PIPS = 5       

def get_pip_size(price):
    if price > 20000: return 1.0       # BTC, US30
    elif price > 10000: return 1.0     # USTEC
    elif price > 1500: return 0.1      # ETH, XAU
    elif price > 100: return 0.01      # JPY Pairs
    else: return 0.0001                # Forex

def get_ny_offset(dt_utc):
    return timedelta(hours=-4) if 3 <= dt_utc.month <= 10 else timedelta(hours=-5)

def to_ny(dt_utc):
    return dt_utc + get_ny_offset(dt_utc)

def get_session_id(dt_utc):
    return to_ny(dt_utc).strftime('%Y-%m-%d')

def is_in_judas_window(dt_utc):
    ny  = to_ny(dt_utc)
    m   = ny.hour * 60 + ny.minute
    return 0 <= m < 300

def get_swings(candles):
    highs, lows = [],[]
    for i in range(2, len(candles) - 2):
        if candles[i]['high'] > max(candles[i-1]['high'], candles[i-2]['high'], candles[i+1]['high'], candles[i+2]['high']):
            highs.append({'index': i, 'price': candles[i]['high']})
        if candles[i]['low'] < min(candles[i-1]['low'], candles[i-2]['low'], candles[i+1]['low'], candles[i+2]['low']):
            lows.append({'index': i, 'price': candles[i]['low']})
    return highs, lows

def analyze_session(session_candles, pip_size):
    if len(session_candles) < 5: return None

    midnight_open = session_candles[0]['open']
    min_sweep     = MIN_SWEEP_PIPS * pip_size
    min_fvg       = MIN_FVG_PIPS   * pip_size

    highest_c = max(session_candles, key=lambda x: x['high'])
    lowest_c  = min(session_candles, key=lambda x: x['low'])
    
    sweep_info = None
    
    # 1. تحديد السحب (Judas Sweep)
    if highest_c['high'] > midnight_open + min_sweep:
        dist = highest_c['high'] - midnight_open
        sweep_info = {"direction": "SHORT", "extreme": highest_c['high'], "extreme_idx": session_candles.index(highest_c), "dist": dist}
        
    if lowest_c['low'] < midnight_open - min_sweep:
        dist = midnight_open - lowest_c['low']
        if sweep_info is None or dist > sweep_info['dist']:
            sweep_info = {"direction": "LONG", "extreme": lowest_c['low'], "extreme_idx": session_candles.index(lowest_c), "dist": dist}
            
    if sweep_info is None: return None
        
    ext_idx = sweep_info["extreme_idx"]
    direction = sweep_info["direction"]
    
    if ext_idx >= len(session_candles) - 3: return None
        
    highs, lows = get_swings(session_candles)
    mss_level, mss_idx = None, None
    
    # 2. كسر الهيكل (MSS) مع فلتر الزخم
    if direction == "SHORT":
        valid_lows =[l for l in lows if l['index'] < ext_idx]
        if valid_lows:
            mss_level = valid_lows[-1]['price']
            for i in range(ext_idx + 1, len(session_candles)):
                c = session_candles[i]
                if c['close'] < mss_level: 
                    c_range = c['high'] - c['low']
                    if c_range > 0 and (c['close'] - c['low']) / c_range < 0.4:
                        mss_idx = i
                        break
    else: 
        valid_highs =[h for h in highs if h['index'] < ext_idx]
        if valid_highs:
            mss_level = valid_highs[-1]['price']
            for i in range(ext_idx + 1, len(session_candles)):
                c = session_candles[i]
                if c['close'] > mss_level: 
                    c_range = c['high'] - c['low']
                    if c_range > 0 and (c['high'] - c['close']) / c_range < 0.4:
                        mss_idx = i
                        break

    if mss_idx is None: return None
    
    # 3. الفجوة السعرية (FVG)
    search_end = min(mss_idx + 5, len(session_candles))
    fvg = None
    
    for i in range(ext_idx + 1, search_end - 1):
        c1, c3 = session_candles[i - 1], session_candles[i + 1]
        if direction == "SHORT":
            gap = c1['low'] - c3['high']
            if gap >= min_fvg:
                fvg = {"type": "Bearish FVG", "top": c1['low'], "bottom": c3['high'], "entry_price": c1['low'], "gap_pips": round(gap / pip_size, 1)}
                break 
        else:
            gap = c3['low'] - c1['high']
            if gap >= min_fvg:
                fvg = {"type": "Bullish FVG", "top": c3['low'], "bottom": c1['high'], "entry_price": c1['high'], "gap_pips": round(gap / pip_size, 1)}
                break

    if fvg is None: return None
    
    entry = fvg['entry_price']

    # 🛡️ فلتر الـ Equilibrium (Premium & Discount) 🛡️
    impulse_high = max(c['high'] for c in session_candles[ext_idx:search_end])
    impulse_low  = min(c['low'] for c in session_candles[ext_idx:search_end])
    equilibrium  = (impulse_high + impulse_low) / 2.0

    if direction == "LONG" and entry > equilibrium:
        return None # الفجوة في منطقة غالية (Premium) -> إلغاء الصفقة
    elif direction == "SHORT" and entry < equilibrium:
        return None # الفجوة في منطقة رخيصة (Discount) -> إلغاء الصفقة

    # 4. إدارة المخاطر (العودة لهدف 1:2 الصارم)
    sl_buf = SL_BUFFER_PIPS * pip_size
    
    if direction == "LONG":
        sl = sweep_info['extreme'] - sl_buf
        risk = entry - sl
        tp = entry + (risk * 2.0)  # 🎯 تم إرجاع الهدف ليصبح 2.0
    else:
        sl = sweep_info['extreme'] + sl_buf
        risk = sl - entry
        tp = entry - (risk * 2.0)  # 🎯 تم إرجاع الهدف ليصبح 2.0
        
    if risk <= 0: return None
    
    return {
        "direction": direction, "midnight_open": midnight_open,
        "sweep_extreme": sweep_info["extreme"], "sweep_pips": round(sweep_info["dist"] / pip_size, 1),
        "mss_level": mss_level, "fvg": fvg, "entry": round(entry, 5),
        "stop_loss": round(sl, 5), "take_profit": round(tp, 5)
    }

_session_signals = {}

def generate_signal(candles, current_price, current_time_utc, atr_value=None):
    result = {"signal": None, "stage": 0, "status": "", "entry": None, "stop_loss": None, "take_profit": None}
    
    pip_size = get_pip_size(current_price)
    session_id = get_session_id(current_time_utc)

    if not is_in_judas_window(current_time_utc):
        return result

    if session_id in _session_signals:
        return result

    session_candles =[]
    for c in candles:
        dt  = datetime.fromtimestamp(c['time'], tz=timezone.utc)
        ny  = to_ny(dt)
        m   = ny.hour * 60 + ny.minute
        day = ny.strftime('%Y-%m-%d')
        if day == session_id and 0 <= m < 300:
            session_candles.append(c)

    setup = analyze_session(session_candles, pip_size)

    if setup is None:
        return result

    fvg    = setup["fvg"]
    tol    = 2 * pip_size
    in_fvg = (fvg["bottom"] - tol) <= current_price <= (fvg["top"] + tol)

    if not in_fvg:
        return result

    _session_signals[session_id] = True

    sig = "LONG" if setup["direction"] == "LONG" else "SHORT"
    result.update({
        "signal": sig,
        "entry": setup["entry"],
        "stop_loss": setup["stop_loss"],
        "take_profit": setup["take_profit"],
    })
    return result

def reset_session_memory():
    global _session_signals
    _session_signals = {}