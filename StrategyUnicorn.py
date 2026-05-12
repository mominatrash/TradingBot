# ============================================================
# StrategyUnicorn.py — ICT Unicorn Model (V3 - Dynamic SL Buffers)
# ============================================================

from datetime import datetime, timezone, timedelta

def get_pip_size(price):
    if price > 20000: return 1.0       # BTC, US30
    elif price > 10000: return 1.0     # USTEC, US500
    elif price > 1500: return 0.1      # ETH, XAU
    elif price > 100: return 0.01      # JPY Pairs
    else: return 0.0001                # Forex

# 🛡️ الدالة السحرية الجديدة: تحديد مسافة الأمان حسب عنف الأصل
def get_dynamic_buffer(price, pip_size):
    if price > 20000: return 25.0 * pip_size   # الداو جونز والبتكوين يحتاجون 25 نقطة مسافة أمان
    elif price > 10000: return 15.0 * pip_size # النازداك يحتاج 15 نقطة
    elif price > 1500: return 2.5              # الذهب يحتاج 2.5 دولار مسافة أمان
    else: return 5.0 * pip_size                # الفوركس يكفيه 5 نقاط

def get_ny_offset(dt_utc):
    return timedelta(hours=-4) if 3 <= dt_utc.month <= 10 else timedelta(hours=-5)

def to_ny(dt_utc):
    return dt_utc + get_ny_offset(dt_utc)

def get_session_id(dt_utc):
    ny = to_ny(dt_utc)
    return ny.strftime('%Y-%m-%d')

def is_in_trading_window(dt_utc):
    ny  = to_ny(dt_utc)
    m   = ny.hour * 60 + ny.minute
    return 120 <= m < 960

def get_swings(candles):
    highs, lows = [],[]
    for i in range(2, len(candles) - 2):
        if candles[i]['high'] > max(candles[i-1]['high'], candles[i-2]['high'], candles[i+1]['high'], candles[i+2]['high']):
            highs.append({'index': i, 'price': candles[i]['high']})
        if candles[i]['low'] < min(candles[i-1]['low'], candles[i-2]['low'], candles[i+1]['low'], candles[i+2]['low']):
            lows.append({'index': i, 'price': candles[i]['low']})
    return highs, lows

def find_fvg(candles, start_idx, end_idx, direction, pip_size):
    min_fvg = 1.0 * pip_size
    for i in range(start_idx + 1, min(end_idx, len(candles) - 1)):
        c1, c3 = candles[i - 1], candles[i + 1]
        if direction == "LONG":
            gap = c3['low'] - c1['high']
            if gap >= min_fvg:
                return {"top": c3['low'], "bottom": c1['high'], "c1_low": c1['low']}
        elif direction == "SHORT":
            gap = c1['low'] - c3['high']
            if gap >= min_fvg:
                return {"top": c1['low'], "bottom": c3['high'], "c1_high": c1['high']}
    return None

def calculate_sma(candles, period):
    if len(candles) < period: return None
    return sum([c['close'] for c in candles[-period:]]) / period

def analyze_unicorn(candles, pip_size):
    if len(candles) < 200:
        return {"stage": 1, "status": "Waiting for 200 candles (SMA)...", "setup": None}

    highs, lows = get_swings(candles)
    if len(highs) < 2 or len(lows) < 2:
        return {"stage": 1, "status": "Scanning Swings...", "setup": None}

    sma_200 = calculate_sma(candles, 200)
    current_close = candles[-1]['close']
    
    # تحديد مسافة الأمان الديناميكية بناءً على السعر
    safe_buffer = get_dynamic_buffer(current_close, pip_size)

    for i in range(len(candles) - 50, len(candles)):
        if i < 10: continue
        c_current = candles[i]

        # ── سيناريو الشراء ──
        valid_sh = [h for h in highs if h['index'] < i and h['price'] < c_current['close']]
        if valid_sh and sma_200 and c_current['close'] > sma_200: 
            sh_1 = valid_sh[-1]
            valid_sl2 = [l for l in lows if sh_1['index'] < l['index'] < i]
            if valid_sl2:
                sl_2 = min(valid_sl2, key=lambda x: x['price'])
                valid_sl1 =[l for l in lows if l['index'] < sh_1['index']]
                if valid_sl1:
                    sl_1 = valid_sl1[-1]
                    if sl_2['price'] < sl_1['price']: 
                        breaker_c = candles[sh_1['index']]
                        breaker_top, breaker_bot = breaker_c['high'], breaker_c['low']
                        
                        fvg = find_fvg(candles, sl_2['index'], i + 3, "LONG", pip_size)
                        if fvg:
                            overlap_top = min(breaker_top, fvg['top'])
                            overlap_bot = max(breaker_bot, fvg['bottom'])
                            if overlap_top > overlap_bot:
                                entry = overlap_top
                                
                                # 🛡️ وضع الستوب بأمان حسب نوع الأصل
                                sl = sl_2['price'] - (1 * pip_size)
                                if entry - sl < safe_buffer: sl = entry - safe_buffer
                                tp = entry + ((entry - sl) * 1.5)  # للشراء
                                
                                setup = {"direction": "LONG", "entry": entry, "stop_loss": sl, "take_profit": tp, 
                                         "fvg_top": fvg['top'], "fvg_bot": fvg['bottom']}
                                return {"stage": 3, "status": f"🦄 Bullish Unicorn! Entry at {entry:.5f}", "setup": setup}

        # ── سيناريو البيع ──
        valid_sl = [l for l in lows if l['index'] < i and l['price'] > c_current['close']]
        if valid_sl and sma_200 and c_current['close'] < sma_200: 
            sl_1 = valid_sl[-1]
            valid_sh2 = [h for h in highs if sl_1['index'] < h['index'] < i]
            if valid_sh2:
                sh_2 = max(valid_sh2, key=lambda x: x['price'])
                valid_sh1 =[h for h in highs if h['index'] < sl_1['index']]
                if valid_sh1:
                    sh_1 = valid_sh1[-1]
                    if sh_2['price'] > sh_1['price']: 
                        breaker_c = candles[sl_1['index']]
                        breaker_top, breaker_bot = breaker_c['high'], breaker_c['low']
                        
                        fvg = find_fvg(candles, sh_2['index'], i + 3, "SHORT", pip_size)
                        if fvg:
                            overlap_top = min(breaker_top, fvg['top'])
                            overlap_bot = max(breaker_bot, fvg['bottom'])
                            if overlap_top > overlap_bot:
                                entry = overlap_bot
                                
                                # 🛡️ وضع الستوب بأمان حسب نوع الأصل
                                sl = sh_2['price'] + (1 * pip_size)
                                if sl - entry < safe_buffer: sl = entry + safe_buffer
                                tp = entry - ((sl - entry) * 1.5)  # للبيع
                                
                                setup = {"direction": "SHORT", "entry": entry, "stop_loss": sl, "take_profit": tp, 
                                         "fvg_top": fvg['top'], "fvg_bot": fvg['bottom']}
                                return {"stage": 3, "status": f"🦄 Bearish Unicorn! Entry at {entry:.5f}", "setup": setup}

    return {"stage": 1, "status": "Scanning for Unicorn Setup...", "setup": None}

_session_signals = {}

def generate_signal(candles, current_price, current_time_utc, atr_value=None):
    result = {"signal": None, "stage": 0, "status": "", "entry": None, "stop_loss": None, "take_profit": None}
    
    pip_size = get_pip_size(current_price)
    session_id = get_session_id(current_time_utc)

    if not is_in_trading_window(current_time_utc):
        result["status"] = "[dim]💤 Market outside active NY/London window[/dim]"
        return result

    if session_id in _session_signals:
        result["stage"] = 5
        result["status"] = "[bold green]✔️ Trade Executed Today.[/]"
        return result

    analysis = analyze_unicorn(candles, pip_size)
    result["stage"]  = analysis["stage"]
    result["status"] = analysis["status"]
    setup = analysis["setup"]

    if setup is None:
        return result

    tol = 2 * pip_size
    in_zone = False
    if setup["direction"] == "LONG" and current_price <= (setup["entry"] + tol):
        in_zone = True
    elif setup["direction"] == "SHORT" and current_price >= (setup["entry"] - tol):
        in_zone = True

    if not in_zone:
        return result

    _session_signals[session_id] = True

    sig = setup["direction"]
    result.update({
        "signal": sig, "stage": 5, "status": f"[bold bright_green]🦄 {sig} UNICORN EXECUTED![/]",
        "entry": setup["entry"], "stop_loss": setup["stop_loss"], "take_profit": setup["take_profit"]
    })
    return result

def reset_session_memory():
    global _session_signals
    _session_signals = {}