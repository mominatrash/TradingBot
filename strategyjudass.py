# ============================================================
# strategy_judas.py — ICT Judas Swing (v8 — Dashboard Stages)
# ============================================================

from datetime import datetime, timezone, timedelta

PIP_FOREX      = 0.0001
PIP_GOLD       = 0.1     
MIN_SWEEP_PIPS = 8       
MIN_FVG_PIPS   = 1.0     
SL_BUFFER_PIPS = 5      
MAX_SL_PIPS    = 20.0    # أقصى حد لوقف الخسارة 
MIN_SL_PIPS    = 8.0

def get_pip_size(price):
    return PIP_GOLD if price > 1000 else PIP_FOREX

def get_ny_offset(dt_utc):
    return timedelta(hours=-4) if 3 <= dt_utc.month <= 10 else timedelta(hours=-5)

def to_ny(dt_utc):
    return dt_utc + get_ny_offset(dt_utc)

def get_session_id(dt_utc):
    ny = to_ny(dt_utc)
    return ny.strftime('%Y-%m-%d')

ENABLE_LONDON   = True   # اجعلها False لإلغاء جلسة لندن
ENABLE_NEW_YORK = True   # اجعلها False لإلغاء جلسة نيويورك

def is_in_judas_window(dt_utc):
    ny  = to_ny(dt_utc)
    m   = ny.hour * 60 + ny.minute
       # 1. جلسة لندن (كما كانت في كودك القديم من 00:00 إلى 05:00)
    in_london = (0 <= m < 300)
    
    # 2. جلسة نيويورك (من 07:00 إلى 11:00 صباحاً بتوقيت نيويورك)
    in_new_york = (420 <= m < 660)
    
    if ENABLE_LONDON and in_london:
        return True
    if ENABLE_NEW_YORK and in_new_york:
        return True
        
    return False
    #return 0 <= m < 300

def get_swings(candles):
    highs, lows = [],[]
    for i in range(2, len(candles) - 2):
        if candles[i]['high'] > max(candles[i-1]['high'], candles[i-2]['high'], candles[i+1]['high'], candles[i+2]['high']):
            highs.append({'index': i, 'price': candles[i]['high']})
        if candles[i]['low'] < min(candles[i-1]['low'], candles[i-2]['low'], candles[i+1]['low'], candles[i+2]['low']):
            lows.append({'index': i, 'price': candles[i]['low']})
    return highs, lows

def analyze_session(session_candles, pip_size):
    # Stages: 1=Scanning, 2=Sweep, 3=MSS, 4=FVG/Waiting Entry
    if len(session_candles) < 5:
        return {"stage": 1, "status": "Waiting for candles...", "setup": None}

    midnight_open = session_candles[0]['open']
    min_sweep     = MIN_SWEEP_PIPS * pip_size
    min_fvg       = MIN_FVG_PIPS   * pip_size

    highest_c = max(session_candles, key=lambda x: x['high'])
    lowest_c  = min(session_candles, key=lambda x: x['low'])
    
    sweep_info = None
    
    if highest_c['high'] > midnight_open + min_sweep:
        dist = highest_c['high'] - midnight_open
        sweep_info = {"direction": "SHORT", "extreme": highest_c['high'], "extreme_idx": session_candles.index(highest_c), "dist": dist}
        
    if lowest_c['low'] < midnight_open - min_sweep:
        dist = midnight_open - lowest_c['low']
        if sweep_info is None or dist > sweep_info['dist']:
            sweep_info = {"direction": "LONG", "extreme": lowest_c['low'], "extreme_idx": session_candles.index(lowest_c), "dist": dist}
            
    if sweep_info is None:
        return {"stage": 1, "status": f"Scanning for {MIN_SWEEP_PIPS}p Sweep", "setup": None}
        
    ext_idx = sweep_info["extreme_idx"]
    direction = sweep_info["direction"]
    sweep_pips = round(sweep_info["dist"] / pip_size, 1)
    
    if ext_idx >= len(session_candles) - 3:
        return {"stage": 2, "status": f"Sweep {sweep_pips}p. Waiting MSS.", "setup": None}
        
    highs, lows = get_swings(session_candles)
    mss_level, mss_idx = None, None
    
    if direction == "SHORT":
        valid_lows =[l for l in lows if l['index'] < ext_idx]
        if valid_lows:
            mss_level = valid_lows[-1]['price']
            for i in range(ext_idx + 1, len(session_candles)):
                if session_candles[i]['close'] < mss_level: mss_idx = i; break
    else: 
        valid_highs =[h for h in highs if h['index'] < ext_idx]
        if valid_highs:
            mss_level = valid_highs[-1]['price']
            for i in range(ext_idx + 1, len(session_candles)):
                if session_candles[i]['close'] > mss_level: mss_idx = i; break

    if mss_idx is None:
        return {"stage": 2, "status": f"Sweep {sweep_pips}p. Waiting MSS.", "setup": None}
    
    search_end = min(mss_idx + 5, len(session_candles))
    fvg = None
    
    for i in range(ext_idx + 1, search_end - 1):
        c1, c3 = session_candles[i - 1], session_candles[i + 1]
        if direction == "SHORT":
            gap = c1['low'] - c3['high']
            if gap >= min_fvg:
                mid_fvg = (c1['low'] + c3['high']) / 2
                fvg = {"type": "Bearish FVG", "top": c1['low'], "bottom": c3['high'], "entry_price": mid_fvg, "gap_pips": round(gap/pip_size, 1)}
                break 
        else:
            gap = c3['low'] - c1['high']
            if gap >= min_fvg:
                mid_fvg = (c3['low'] + c1['high']) / 2
                fvg = {"type": "Bullish FVG", "top": c3['low'], "bottom": c1['high'], "entry_price": mid_fvg, "gap_pips": round(gap/pip_size, 1)}
                break

    if fvg is None:
        return {"stage": 3, "status": "MSS confirmed. No FVG yet.", "setup": None}
    
    sl_buf = SL_BUFFER_PIPS * pip_size
    entry = fvg['entry_price']
    
    if direction == "LONG":
        sl = sweep_info['extreme'] - sl_buf
        risk = entry - sl
        tp = entry + (risk * 2) 
    else:
        sl = sweep_info['extreme'] + sl_buf
        risk = sl - entry
        tp = entry - (risk * 2)
        
    if risk <= 0: return {"stage": 3, "status": "Invalid Risk", "setup": None}
    
    setup_dict = {
        "direction": direction, "midnight_open": midnight_open,
        "sweep_extreme": sweep_info["extreme"], "sweep_pips": sweep_pips,
        "mss_level": mss_level, "fvg": fvg, "entry": round(entry, 5),
        "stop_loss": round(sl, 5), "take_profit": round(tp, 5)
    }
    
    return {"stage": 4, "status": f"Waiting Entry at {entry:.5f}", "setup": setup_dict}

_session_signals = {}

def clean_old_memory(current_session_id):
    """
    دالة تقوم بمسح الصفقات والأيام القديمة من الذاكرة 
    لمنع زيادة حجم القاموس والتسبب ببطء السيرفر بمرور الزمن.
    """
    global _session_signals
    # جلب جميع المفاتيح التي لا تنتهي بتاريخ الجلسة الحالية
    keys_to_delete = [k for k in _session_signals.keys() if not k.endswith(current_session_id)]
    
    # حذفها من الذاكرة
    for k in keys_to_delete:
        del _session_signals[k]

def generate_signal(candles, current_price, current_time_utc, symbol=""):
    result = {"signal": None, "stage": 0, "status": "", "entry": None, "stop_loss": None, "take_profit": None}
    
    pip_size = get_pip_size(current_price)
    session_id = get_session_id(current_time_utc)

    clean_old_memory(session_id)

    # 💡 المفتاح السري الذي يفصل ذاكرة كل عملة عن الأخرى
    memory_key = f"{symbol}_{session_id}"

    if not is_in_judas_window(current_time_utc):
        result["stage"] = 0
        result["status"] = "Market Closed"
        return result

    # البوت الآن يفحص ذاكرة العملة المحددة فقط
    if memory_key in _session_signals:
        result["stage"] = 5
        result["status"] = "Trade Executed Today"
        return result

    session_candles =[]
    for c in candles:
        dt  = datetime.fromtimestamp(c['time'], tz=timezone.utc)
        ny  = to_ny(dt)
        
        # التعديل هنا: البوت الآن يجمع الشموع بناءً على الجلسات التي فعلتها أنت!
        if ny.strftime('%Y-%m-%d') == session_id and is_in_judas_window(dt):
            session_candles.append(c)

    analysis = analyze_session(session_candles, pip_size)
    result["stage"] = analysis["stage"]
    result["status"] = analysis["status"]
    setup = analysis["setup"]

    if setup is None:
        return result

    fvg    = setup["fvg"]
    tol    = 2 * pip_size
    in_fvg = (fvg["bottom"] <= current_price <= fvg["top"])

    if not in_fvg:
        return result

    # 💡 تسجيل الصفقة في ذاكرة العملة المحددة
    _session_signals[memory_key] = True

    sig = "LONG" if setup["direction"] == "LONG" else "SHORT"
    result.update({
        "signal": sig, "stage": 5, "status": f"{sig} EXECUTED",
        "entry": setup["entry"], "stop_loss": setup["stop_loss"], "take_profit": setup["take_profit"]
    })
    
    return result

def reset_session_memory():
    global _session_signals
    _session_signals = {}