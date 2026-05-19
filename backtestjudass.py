# ============================================================
# backtest_judas.py — ICT Judas Swing Backtester + Live Trading
# ============================================================

import os
import time
import threading
from datetime import datetime, timezone, timedelta
import MetaTrader5 as mt5
from dotenv import load_dotenv
from strategyjudass import generate_signal, reset_session_memory, analyze_session, get_pip_size, to_ny, is_in_judas_window
from rich.console import Console
from rich.table import Table
from rich.panel import Panel
from rich import box
from rich.prompt import Prompt
from rich.rule import Rule
from TrailingStop import TrailingStopManager
import requests


load_dotenv()

LOGIN    = int(os.getenv("MT5_LOGIN"))
PASSWORD = os.getenv("MT5_PASSWORD")
SERVER   = os.getenv("MT5_SERVER")

#SYMBOLS        = ["XAUUSD"]
#SYMBOLS        = ["BTCUSD" , "ETHUSD"]
#SYMBOLS        = ["USDJPY" , "EURJPY" , "CHFJPY"]
#SYMBOLS        = ["EURUSD", "GBPUSD", "AUDUSD", "NZDUSD", "USDCAD", "XAUUSD" , "USDJPY" , "GBPJPY" , "EURJPY" , "AUDJPY" , "CHFJPY" , "US30" , "US500" , "USTEC"]

#مصفوفة الأزواج الذهبية (نسبة نجاح 50% فما فوق بناءً على الباك تست السنوي)
SYMBOLS = [
    "EURUSD", "AUDUSD", "NZDUSD", "USDCAD", "XAUUSD", 
    "USDJPY", "GBPJPY", "EURJPY", "AUDJPY", "US30", 
    "US500", "USTEC", "EURGBP", "EURAUD", "EURNZD", 
    "GBPNZD", "AUDNZD", "AUDCHF", "NZDCAD", "NZDCHF", 
    "NZDJPY"
]

# SYMBOLS = [
#     "EURUSD", "GBPUSD", "AUDUSD", "NZDUSD", "USDCAD", "XAUUSD", "USDJPY", 
#     "GBPJPY", "EURJPY", "AUDJPY", "CHFJPY", "US30", "US500", "USTEC",
#     "USDCHF", "EURGBP", "EURAUD", "EURNZD", "EURCAD", "EURCHF", "GBPAUD", 
#     "GBPNZD", "GBPCAD", "GBPCHF", "AUDCAD", "AUDNZD", "AUDCHF", "NZDCAD", 
#     "NZDCHF", "CADCHF", "NZDJPY", "CADJPY",
#     "USDSGD", "USDHKD", "USDCNH", "USDMXN", "USDTRY", "USDZAR", "USDSEK", 
#     "USDNOK", "USDDKK", "EURSEK", "EURNOK", "EURTRY", "EURZAR", "GBPSEK", 
#     "GBPNOK", "AUDSGD", "NZDSGD", "SGDJPY",
#     "BTCUSD", "ETHUSD", "SOLUSD", "XRPUSD", "ADAUSD", "DOTUSD", "LTCUSD", 
#     "LINKUSD", "AVAXUSD", "DOGEUSD", "BNBUSD", "TRXUSD",
#     "XAGUSD", "UKOIL", "USOIL", "NGAS", "XPTUSD", "XPDUSD",
#     "DE40", "UK100", "FR40", "EU50", "JP225", "HK50", "AUS200"
# ]

# SYMBOLS = [
#     "EURUSD", "GBPUSD", "AUDUSD", "NZDUSD", "USDCAD", "XAUUSD", "USDJPY", 
#     "GBPJPY", "EURJPY", "AUDJPY", "CHFJPY", "US30", "US500", "USTEC",
#     "USDCHF", "EURGBP", "EURAUD", "EURNZD", "EURCAD", "EURCHF", "GBPAUD", 
#     "GBPNZD", "GBPCAD", "GBPCHF", "AUDCAD", "AUDNZD", "AUDCHF", "NZDCAD", 
#     "NZDCHF", "CADCHF", "NZDJPY", "CADJPY" 
# ]

#SYMBOLS        = ["EURUSD", "GBPUSD", "AUDUSD", "NZDUSD", "USDCAD", "USDJPY" , "GBPJPY" , "EURJPY" , "CHFJPY" , "USTEC" , "US30" , "US500"]
#SYMBOLS        = ["AUDUSD", "NZDUSD", "USDCAD", "XAUUSD" , "USDJPY" , "GBPJPY" , "EURJPY" , "AUDJPY"]
#SYMBOLS        = ["XAUUSD" , "USDJPY" , "GBPJPY" , "EURJPY" , "AUDJPY" , "CHFJPY"]
TIMEFRAME      = mt5.TIMEFRAME_M5
CANDLES_NEEDED = 300
INITIAL_BALANCE = 500
RISK_PER_TRADE  = 0.03

SYMBOL_COLORS = {
    "EURUSD": "cyan",
    "GBPUSD": "bright_blue",
    "AUDUSD": "green",
    "NZDUSD": "bright_green",
    "USDCAD": "magenta",
    "XAUUSD": "yellow",
}

console = Console()


# ============================================================
# CONNECTION
# ============================================================

def connect():
    with console.status("[bold cyan]Connecting to MetaTrader 5...[/]", spinner="dots"):
        time.sleep(1)
        if not mt5.initialize(login=LOGIN, password=PASSWORD, server=SERVER):
            console.print(Panel(f"[bold red]Connection Failed[/]\nError: {mt5.last_error()}", border_style="red"))
            return False
    info = mt5.account_info()
    console.print(Panel(
        f"[bold green]Connected Successfully[/]\n"
        f"[dim]Account:[/] [cyan]{info.login}[/]   "
        f"[dim]Server:[/]  [cyan]{info.server}[/]   "
        f"[dim]Balance:[/] [green]${info.balance:,.2f}[/]",
        title="[bold]MetaTrader 5[/]", border_style="green"
    ))
    return True


# ============================================================
# DATA FETCH
# ============================================================

def fetch_candles(symbol, days):
    mt5.symbol_select(symbol, True)
    count = min(days * 24 * 60, 99999)
    rates = mt5.copy_rates_from_pos(symbol, TIMEFRAME, 0, count)
    if rates is None or len(rates) == 0:
        return symbol, []
    return symbol, [
        {"time": r['time'], "open": r['open'],
         "high": r['high'], "low": r['low'], "close": r['close']}
        for r in rates
    ]


# ============================================================
# TRADE SIMULATION
# ============================================================

def simulate_trade(signal, future_candles, balance):
    entry     = signal["entry"]
    sl        = signal["stop_loss"]
    tp        = signal["take_profit"]
    direction = signal["signal"]
    risk_amt  = balance * RISK_PER_TRADE
    risk_px   = abs(entry - sl)
    if risk_px == 0:
        return "OPEN", 0, balance
    for c in future_candles:
        if direction == "LONG":
            if c['low']  <= sl: return "LOSS", -risk_amt,   balance - risk_amt
            if c['high'] >= tp: return "WIN",  risk_amt * 2, balance + risk_amt * 2
        else:
            if c['high'] >= sl: return "LOSS", -risk_amt,   balance - risk_amt
            if c['low']  <= tp: return "WIN",  risk_amt * 2, balance + risk_amt * 2
    return "OPEN", 0, balance


# ============================================================
# BACKTEST — SESSION-BASED (one signal per session)
# ============================================================

def backtest_symbol_sessions(symbol, candles, days):
    """
    Session-based backtest:
    - Groups candles into daily sessions (00:00–05:00 NY)
    - Analyzes each session exactly ONCE
    - Max 1 signal per session
    - Checks if price reached the FVG entry in future candles
    """
    if not candles:
        return []

    pip_size = get_pip_size(candles[0]['close'])
    trades   = []
    balance  = INITIAL_BALANCE

    # Group candles by NY session date
    sessions = {}
    for c in candles:
        dt  = datetime.fromtimestamp(c['time'], tz=timezone.utc)
        ny  = to_ny(dt)
        m   = ny.hour * 60 + ny.minute
        day = ny.strftime('%Y-%m-%d')

        # # Only keep Judas window candles (00:00–05:00 NY)
        # if 0 <= m < 300:
        #     if day not in sessions:
        #         sessions[day] = []
        #     sessions[day].append(c)

        # التعديل هنا: نربط الباك تست بالأزرار الموجودة في ملف الاستراتيجية
        if is_in_judas_window(dt):
            if day not in sessions:
                sessions[day] = []
            sessions[day].append(c)

    # Filter to requested date range
    cutoff_date = (datetime.now(timezone.utc) - timedelta(days=days)).strftime('%Y-%m-%d')
    session_days = sorted([d for d in sessions.keys() if d >= cutoff_date])

    for day in session_days:
        session_candles = sessions[day]
        if len(session_candles) < 5:
            continue

        # Analyze this session for a Judas setup
        analysis = analyze_session(session_candles, pip_size)
        
        # التأكد من النظام الجديد واستخراج بيانات الصفقة
        if analysis is None or analysis.get("setup") is None:
            continue
            
        setup = analysis["setup"]

        fvg   = setup["fvg"]
        entry = setup["entry"]
        tol   = 2 * pip_size

        # Find the timestamp of the last session candle
        session_end_time = session_candles[-1]['time']

        # Get future candles (after the session) to simulate the trade
        future = [c for c in candles if c['time'] > session_end_time]

        if not future:
            continue

        # Check if price retraced to FVG entry in future candles
        triggered    = False
        trigger_time = None

        for fc in future[:120]:  # Check next 2 hours max for FVG retrace
            price = (fc['high'] + fc['low']) / 2
            if (fvg["bottom"] - tol) <= fc['low'] <= (fvg["top"] + tol) or \
               (fvg["bottom"] - tol) <= fc['high'] <= (fvg["top"] + tol):
                triggered    = True
                trigger_time = fc['time']
                break

        if not triggered:
            continue

        # Simulate the trade from trigger point
        signal_dict = {
            "signal":      "LONG" if setup["direction"] == "LONG" else "SHORT",
            "entry":       entry,
            "stop_loss":   setup["stop_loss"],
            "take_profit": setup["take_profit"],
        }

        trigger_idx  = next(i for i, c in enumerate(future) if c['time'] >= trigger_time)
        trade_future = future[trigger_idx:]
        outcome, pnl, balance = simulate_trade(signal_dict, trade_future, balance)

        dt_trigger = datetime.fromtimestamp(trigger_time, tz=timezone.utc)
        trades.append({
            "symbol":      symbol,
            "time":        dt_trigger.strftime('%Y-%m-%d %H:%M'),
            "signal":      signal_dict["signal"],
            "entry":       entry,
            "sl":          setup["stop_loss"],
            "tp":          setup["take_profit"],
            "sweep_pips":  setup["sweep_pips"],
            "fvg_pips":    fvg["gap_pips"],
            "outcome":     outcome,
            "pnl":         round(pnl, 2),
            "balance":     round(balance, 2),
        })

    return trades


# ============================================================
# PERIOD SELECTOR
# ============================================================

def ask_period():
    console.print("\n[bold]Select Backtest Period:[/]")
    console.print("  [cyan]1[/cyan] → 7 days")
    console.print("  [cyan]2[/cyan] → 1 month  (30 days)")
    console.print("  [cyan]3[/cyan] → 3 months (90 days)")
    console.print("  [cyan]4[/cyan] → 6 months (180 days)")
    console.print("  [cyan]5[/cyan] → 1 year   (365 days)")
    console.print("  [cyan]6[/cyan] → Custom (enter days)")
    choice = Prompt.ask("\n[bold cyan]Enter choice[/]", choices=["1","2","3","4","5","6"])
    days_map = {"1": 7, "2": 30, "3": 90, "4": 180, "5": 365}
    if choice in days_map:
        return days_map[choice]
    custom = Prompt.ask("[bold cyan]Enter number of days[/]")
    try:
        return max(1, int(custom))
    except:
        return 30


# ============================================================
# DISPLAY
# ============================================================

def print_trades_table(all_trades):
    merged = sorted(
        [t for trades in all_trades.values() for t in trades],
        key=lambda t: t["time"]
    )
    if not merged:
        console.print(Panel("[yellow]No trades triggered in this period.[/]", border_style="yellow"))
        return

    console.print(Rule(f"[bold white]Judas Swing — All Trades ({len(merged)} total)[/]"))
    table = Table(box=box.SIMPLE_HEAVY, header_style="bold cyan", border_style="dim", expand=True)
    table.add_column("Time",       style="dim",      width=18)
    table.add_column("Pair",     justify="center", width=8)
    table.add_column("Type",     justify="center", width=7)
    table.add_column("Entry",      justify="right",  width=10)
    table.add_column("SL",         justify="right",  width=10)
    table.add_column("TP",         justify="right",  width=10)
    table.add_column("Sweep",      justify="center", width=8)
    table.add_column("FVG",        justify="center", width=7)
    table.add_column("Outcome",    justify="center", width=7)
    table.add_column("PnL",        justify="right",  width=10)
    table.add_column("Balance",    justify="right",  width=12)

    for t in merged:
        sc  = SYMBOL_COLORS.get(t["symbol"], "white")
        sgc = "green" if t["signal"]  == "LONG" else "red"
        oc  = "green" if t["outcome"] == "WIN"  else ("red" if t["outcome"] == "LOSS" else "yellow")
        pc  = "green" if t["pnl"] >= 0 else "red"
        ps  = "+" if t["pnl"] >= 0 else ""
        table.add_row(
            t["time"],
            f"[{sc}]{t['symbol']}[/]",
            f"[{sgc}]{t['signal']}[/]",
            f"{t['entry']:.5f}",
            f"{t['sl']:.5f}",
            f"{t['tp']:.5f}",
            f"{t['sweep_pips']}p",
            f"{t['fvg_pips']}p",
            f"[{oc}]{t['outcome']}[/]",
            f"[{pc}]{ps}${t['pnl']:.2f}[/]",
            f"[bold]${t['balance']:,.2f}[/]"
        )
    console.print(table)


def print_report(all_trades, days):
    console.print(Rule("[bold]Judas Swing — Performance Report[/]"))
    table = Table(box=box.SIMPLE_HEAVY, header_style="bold cyan", border_style="cyan", expand=True)
    table.add_column("Pair",        style="bold",     width=10)
    table.add_column("Sessions",      justify="center", width=10)
    table.add_column("Wins",          justify="center", width=7)
    table.add_column("Losses",        justify="center", width=8)
    table.add_column("Win Rate",      justify="center", width=10)
    table.add_column("Total P&L",     justify="right",  width=13)
    table.add_column("Final Balance", justify="right",  width=14)
    table.add_column("Profit Factor", justify="center", width=14)

    total_pnl_all = 0
    for sym in SYMBOLS:
        trades = all_trades.get(sym, [])
        color  = SYMBOL_COLORS.get(sym, "white")
        if not trades:
            table.add_row(f"[{color}]{sym}[/]", "0", "—", "—", "—", "—", "—", "—")
            continue
        wins   = [t for t in trades if t["outcome"] == "WIN"]
        losses = [t for t in trades if t["outcome"] == "LOSS"]
        total  = len(trades)
        wr     = len(wins) / total * 100
        pnl    = sum(t["pnl"] for t in trades)
        bal    = trades[-1]["balance"]
        gw     = sum(t["pnl"] for t in wins)
        gl     = abs(sum(t["pnl"] for t in losses))
        pf     = (gw / gl) if gl > 0 else float('inf')
        total_pnl_all += pnl
        pc = "green" if pnl >= 0 else "red"
        ps = "+" if pnl >= 0 else ""
        wc = "green" if wr >= 50 else "red"
        table.add_row(
            f"[{color}]{sym}[/]", str(total),
            f"[green]{len(wins)}[/]", f"[red]{len(losses)}[/]",
            f"[{wc}]{wr:.1f}%[/]",
            f"[{pc}]{ps}${pnl:,.2f}[/]",
            f"[bold]${bal:,.2f}[/]",
            f"[yellow]{pf:.2f}[/]"
        )
    console.print(table)
    sign  = "+" if total_pnl_all >= 0 else ""
    color = "green" if total_pnl_all >= 0 else "red"
    console.print(Panel(
        f"[dim]Period: {days} days | Combined P&L:[/]  "
        f"[bold {color}]{sign}${total_pnl_all:,.2f}[/]",
        border_style=color, padding=(0, 4)
    ))


# ============================================================
# RUN BACKTEST
# ============================================================

def run_backtest():
    days = ask_period()
    console.print(f"\n[bold cyan]Running Judas Swing backtest — last {days} days[/]\n")

    all_trades = {}
    for sym in SYMBOLS:
        color = SYMBOL_COLORS.get(sym, "white")
        with console.status(f"[{color}]{sym}[/] — fetching & scanning...", spinner="dots"):
            _, candles = fetch_candles(sym, days)
            if not candles:
                console.print(f"  [{color}]{sym:8s}[/] [red]No data[/]")
                all_trades[sym] = []
                continue
            trades = backtest_symbol_sessions(sym, candles, days)
        all_trades[sym] = trades
        console.print(
            f"  [{color}]{sym:8s}[/] "
            f"[dim]{len(candles):,} candles[/] → "
            f"[yellow]{len(trades)} signals[/]"
        )

    print_trades_table(all_trades)
    print_report(all_trades, days)


# ============================================================
# LIVE TRADING — Places real orders on MT5
# ============================================================

def calculate_lot_size(symbol, sl_pips, balance, risk_pct=0.01):
    """
    Calculates lot size based on risk percentage.
    risk_pct = 0.01 means risk 1% of balance per trade.
    """
    risk_amount = balance * risk_pct
    symbol_info = mt5.symbol_info(symbol)
    if symbol_info is None:
        return 0.01

    # Get pip value in account currency
    pip_size    = 0.01 if symbol in ["XAUUSD"] else 0.0001
    pip_value   = symbol_info.trade_tick_value * (pip_size / symbol_info.trade_tick_size)

    if pip_value <= 0 or sl_pips <= 0:
        return 0.01

    lot = risk_amount / (sl_pips * pip_value)
    lot = round(max(symbol_info.volume_min, min(lot, symbol_info.volume_max)), 2)
    return lot


def place_order(symbol, signal):
    """
    Places a real market order on MT5.
    signal dict must have: signal, entry, stop_loss, take_profit
    """
    info = mt5.symbol_info(symbol)
    if info is None:
        console.print(f"[red]Symbol {symbol} not found[/]")
        return None

    if not info.visible:
        mt5.symbol_select(symbol, True)

    tick     = mt5.symbol_info_tick(symbol)
    pip_size = 0.01 if symbol == "XAUUSD" else 0.0001
    balance  = mt5.account_info().balance
    sl_pips  = abs(signal["entry"] - signal["stop_loss"]) / pip_size
    lot      = calculate_lot_size(symbol, sl_pips, balance, RISK_PER_TRADE)

    if signal["signal"] == "LONG":
        order_type = mt5.ORDER_TYPE_BUY
        price      = tick.ask
    else:
        order_type = mt5.ORDER_TYPE_SELL
        price      = tick.bid

    request = {
        "action":        mt5.TRADE_ACTION_DEAL,
        "symbol":        symbol,
        "volume":        lot,
        "type":          order_type,
        "price":         price,
        "sl":            signal["stop_loss"],
        "tp":            signal["take_profit"],
        "deviation":     20,
        "magic":         20240101,
        "comment":       "Judas Swing ICT",
        "type_time":     mt5.ORDER_TIME_GTC,
        "type_filling":  mt5.ORDER_FILLING_IOC,
    }

    result = mt5.order_send(request)

    if result.retcode == mt5.TRADE_RETCODE_DONE:
        return result
    else:
        console.print(f"[red]Order failed: {result.retcode} — {result.comment}[/]")
        return None


# ============================================================
# FORWARD TEST (Live — Real Orders)
# ============================================================

# ============================================================
# قم بلصق هذا الجزء مكان دالة run_forward_test في ملفك
# ============================================================
# ============================================================
# LIVE TRADING DASHBOARD (GRID + CHECKLIST + TIMER)
# ============================================================
from rich.live import Live
from rich.layout import Layout
from rich.text import Text
from rich.console import Group
from Strategyjudas import get_ny_offset, to_ny

def get_countdown_timer(now_utc):
    ny_time = to_ny(now_utc)
    if 0 <= ny_time.hour < 5:
        return "[bold green]SESSION ACTIVE[/]"
    
    # Calculate next 00:00 NY time
    tomorrow = ny_time + timedelta(days=1 if ny_time.hour >= 5 else 0)
    next_session = tomorrow.replace(hour=0, minute=0, second=0, microsecond=0)
    diff = next_session - ny_time
    
    hours, remainder = divmod(diff.seconds, 3600)
    minutes, seconds = divmod(remainder, 60)
    return f"Next Judas's Session in: [bold yellow]{hours:02d}h {minutes:02d}m {seconds:02d}s[/]"

def generate_checklist(stage, current_price, status_msg):
    steps =[
        (1, "SCANNING FOR SWEEP"),
        (2, "SWEEP DETECTED"),
        (3, "CHOCH / MSS CONFIRMED"),
        (4, "FVG IDENTIFIED (WAITING RETURN)"),
    ]
    
    lines =[]
    if stage == 0:
        lines.append(Text("💤 Market currently closed.", style="dim"))
    elif stage == 5:
        lines.append(Text("✅ TRADE EXECUTED FOR TODAY!", style="bold green"))
    else:
        for s_num, s_text in steps:
            if stage > s_num:
                lines.append(Text(f"[x] {s_text}", style="green"))
            elif stage == s_num:
                lines.append(Text(f"▶  {s_text} (Active)", style="bold yellow"))
            else:
                lines.append(Text(f"[ ] {s_text}", style="dim"))
                
    lines.append(Text(f"\nInfo: {status_msg}", style="cyan"))
    lines.append(Text(f"Price: {current_price:.5f}", style="bold white"))
    return Group(*lines)

# def run_forward_test(live=False):
#     mode_label = "[bold red]LIVE TRADING (REAL ORDERS)[/]" if live else "[bold yellow]PAPER TRADING (SIMULATION)[/]"
    
#     if live:
#         console.print(Panel("[bold red]WARNING: Live trading is enabled.[/]", border_style="red"))
#         confirm = Prompt.ask("Type [bold]YES[/] to confirm", default="NO")
#         if confirm.upper() != "YES": return

#     GLOBAL_CANDLES_NEEDED = 100 
#     symbol_states = {sym: {"price": 0.0, "stage": 0, "status": "Loading..."} for sym in SYMBOLS}

#     def generate_dashboard():
#         now_utc = datetime.now(timezone.utc)
#         ny = to_ny(now_utc)
#         timer_str = get_countdown_timer(now_utc)
        
#         grid = Table.grid(expand=True, padding=(1, 2))
#         grid.add_column()
#         grid.add_column()

#         panels =[]
#         for sym in SYMBOLS:
#             data = symbol_states[sym]
#             color = SYMBOL_COLORS.get(sym, "white")
#             content = generate_checklist(data["stage"], data["price"], data["status"])
#             panels.append(Panel(content, title=f"[bold {color}]{sym}[/]", border_style=color, width=45))

#         for i in range(0, len(panels), 2):
#             if i + 1 < len(panels):
#                 grid.add_row(panels[i], panels[i+1])
#             else:
#                 grid.add_row(panels[i])

#         main_panel = Panel(
#             grid,
#             title=f"{mode_label} | NY Time: {ny.strftime('%H:%M:%S')} | {timer_str}",
#             border_style="yellow",
#             width=96 
#         )
#         return main_panel

#     # ========================================================
#     # 💡 الإضافة الجديدة: مسار منفصل (Thread) لمهام MT5 الثقيلة
#     # ========================================================
#     stop_event = threading.Event()

#     def fetch_data_loop():
#         while not stop_event.is_set():
#             try:
#                 now_utc = datetime.now(timezone.utc)
#                 for sym in SYMBOLS:
#                     rates = mt5.copy_rates_from_pos(sym, mt5.TIMEFRAME_M5, 0, GLOBAL_CANDLES_NEEDED)
#                     if rates is None or len(rates) < 10:
#                         continue

#                     candles = [
#                         {"time": r['time'], "open": r['open'], "high": r['high'], "low": r['low'], "close": r['close']}
#                         for r in rates
#                     ]
                    
#                     tick = mt5.symbol_info_tick(sym)
#                     # معالجة الخطأ الحرج في حال انقطاع اتصال MT5 فجأة
#                     if tick is None:
#                         continue
                        
#                     current_price = tick.bid
#                     symbol_states[sym]["price"] = current_price
                    
#                     signal = generate_signal(candles[:-1], current_price, now_utc, sym)
                    
#                     symbol_states[sym]["stage"] = signal["stage"]
#                     symbol_states[sym]["status"] = signal["status"]

#                     if signal["signal"]:
#                         if live: place_order(sym, signal)
                        
#             except Exception as e:
#                 # تجاوز الأخطاء العابرة كي لا تتوقف الحلقة
#                 pass 
            
#             # استراحة لمدة ثانية للـ MT5 كي لا نحظر أنفسنا
#             time.sleep(1)

#     # بدء تشغيل المسار الخلفي
#     worker_thread = threading.Thread(target=fetch_data_loop, daemon=True)
#     worker_thread.start()
#     # ========================================================

#     # تحديث الشاشة فقط أصبح أسرع وسلساً (بدون انتظار أوامر MT5)
#     with Live(generate_dashboard(), refresh_per_second=4) as live_display:
#         try:
#             while True:
#                 live_display.update(generate_dashboard())
#                 time.sleep(0.25) # تحديث الشاشة بسرعة وسلاسة تامة
#         except KeyboardInterrupt:
#             stop_event.set() # إيقاف المسار الخلفي بأمان
#             worker_thread.join(timeout=1)
                
#     console.print(Rule("[bold red]Live Session Stopped[/]"))

def run_forward_test(live=False):
    import requests # أضفناها هنا لضمان عملها
    mode_label = "[bold red]LIVE TRADING (REAL ORDERS)[/]" if live else "[bold yellow]PAPER TRADING (SIMULATION)[/]"
    
    if live:
        console.print(Panel("[bold red]WARNING: Live trading is enabled.[/]", border_style="red"))
        confirm = Prompt.ask("Type [bold]YES[/] to confirm", default="NO")
        if confirm.upper() != "YES": return

    GLOBAL_CANDLES_NEEDED = 300 
    symbol_states = {sym: {"price": 0.0, "stage": 0, "status": "Loading..."} for sym in SYMBOLS}

    stop_event = threading.Event()

    def fetch_data_loop():
        trail_manager = TrailingStopManager()
        while not stop_event.is_set():
            try:
                now_utc = datetime.now(timezone.utc)
                ny_time = to_ny(now_utc)
                timer_str = get_countdown_timer(now_utc)

                for sym in SYMBOLS:
                    rates = mt5.copy_rates_from_pos(sym, mt5.TIMEFRAME_M5, 0, GLOBAL_CANDLES_NEEDED)
                    if rates is None or len(rates) < 10:
                        continue

                    candles = [
                        {"time": r['time'], "open": r['open'], "high": r['high'], "low": r['low'], "close": r['close']}
                        for r in rates
                    ]
                    
                    tick = mt5.symbol_info_tick(sym)
                    if tick is None:
                        continue
                        
                    current_price = tick.bid
                    
                    signal = generate_signal(candles[:-1], current_price, now_utc, sym)
                    
                    # === الإضافة الجديدة: حساب المسافة لنقطة الدخول (بدون عجقة) ===
                    dist_pips = None
                    if signal["stage"] == 4 and "Waiting Entry at" in signal["status"]:
                        try:
                            # نستخرج السعر المستهدف من رسالة البوت تلقائياً
                            entry_price = float(signal["status"].split("at")[-1].strip())
                            pip_size = 0.1 if current_price > 1000 else 0.0001
                            dist_pips = round(abs(current_price - entry_price) / pip_size, 1)
                        except:
                            pass
                    # ==============================================================
                            
                    symbol_states[sym]["price"] = current_price
                    symbol_states[sym]["stage"] = signal["stage"]
                    symbol_states[sym]["status"] = signal["status"]
                    symbol_states[sym]["dist_pips"] = dist_pips # حفظنا المسافة لنرسلها للويب

                    if signal["signal"]:
                        if live: place_order(sym, signal)
                
                payload = {
                    "ny_time": ny_time.strftime('%H:%M:%S'),
                    "timer_str": timer_str,
                    "mode_label": mode_label,
                    "symbols": symbol_states
                }
                
                try:
                    requests.post('http://127.0.0.1:5000/api/update', json=payload, timeout=0.5)
                except requests.exceptions.RequestException:
                    pass

            except Exception as e:
                pass 
            
            trail_manager.update_all()
 
            time.sleep(1)

    # بدء تشغيل المسار الخلفي
    worker_thread = threading.Thread(target=fetch_data_loop, daemon=True)
    worker_thread.start()

    # واجهة التيرمينال أصبحت هادئة جداً وتخبرك بالتوجه للمتصفح
    console.print("\n[bold green]✅ Bot is running in the background![/]")
    console.print("[bold cyan]👉 Open http://127.0.0.1:5000 in your web browser to see the live dashboard.[/]")
    console.print("[dim]Press Ctrl+C to stop the bot.[/dim]\n")

    try:
        while True:
            time.sleep(1) # البوت يعمل بصمت في التيرمينال
    except KeyboardInterrupt:
        stop_event.set() 
        worker_thread.join(timeout=1)
                
    console.print(Rule("[bold red]Live Session Stopped[/]"))

# def run_forward_test(live=False):
#     mode_label = "[bold red]LIVE TRADING (REAL ORDERS)[/]" if live else "[bold yellow]PAPER TRADING (SIMULATION)[/]"
    
#     if live:
#         console.print(Panel("[bold red]WARNING: Live trading is enabled.[/]", border_style="red"))
#         confirm = Prompt.ask("Type [bold]YES[/] to confirm", default="NO")
#         if confirm.upper() != "YES": return

#     GLOBAL_CANDLES_NEEDED = 100 
#     symbol_states = {sym: {"price": 0.0, "stage": 0, "status": "Loading..."} for sym in SYMBOLS}

#     def generate_dashboard():
#         now_utc = datetime.now(timezone.utc)
#         ny = to_ny(now_utc)
#         timer_str = get_countdown_timer(now_utc)
        
#         # إنشاء جدول الشبكة (محدود العرض ومنسق)
#         grid = Table.grid(expand=True, padding=(1, 2))
        
#         # وضع عمودين في الشبكة (ليظهر كل زوجين بجانب بعض)
#         grid.add_column()
#         grid.add_column()

#         panels =[]
#         for sym in SYMBOLS:
#             data = symbol_states[sym]
#             color = SYMBOL_COLORS.get(sym, "white")
#             content = generate_checklist(data["stage"], data["price"], data["status"])
#             panels.append(Panel(content, title=f"[bold {color}]{sym}[/]", border_style=color, width=45))

#         # توزيع الأزواج على صفوف (كل صف فيه زوجين)
#         for i in range(0, len(panels), 2):
#             if i + 1 < len(panels):
#                 grid.add_row(panels[i], panels[i+1])
#             else:
#                 grid.add_row(panels[i])

#         main_panel = Panel(
#             grid,
#             title=f"{mode_label} | NY Time: {ny.strftime('%H:%M:%S')} | {timer_str}",
#             border_style="yellow",
#             width=96 # عرض ثابت لكي لا يمتد لآخر الشاشة
#         )
#         return main_panel

#     with Live(generate_dashboard(), refresh_per_second=2) as live_display:
#         while True:
#             try:
#                 now_utc = datetime.now(timezone.utc)
#                 for sym in SYMBOLS:
#                     rates = mt5.copy_rates_from_pos(sym, mt5.TIMEFRAME_M5, 0, GLOBAL_CANDLES_NEEDED)
#                     if rates is None or len(rates) < 10:
#                         continue

#                     candles =[
#                         {"time": r['time'], "open": r['open'], "high": r['high'], "low": r['low'], "close": r['close']}
#                         for r in rates
#                     ]
                    
#                     tick = mt5.symbol_info_tick(sym)
#                     current_price = tick.bid if tick else candles[-1]['close']
#                     symbol_states[sym]["price"] = current_price
                    
#                     # إرسال اسم العملة (sym) للدالة لكي تحفظها بذاكرتها الخاصة
#                     signal = generate_signal(candles[:-1], current_price, now_utc, sym)
                    
#                     symbol_states[sym]["stage"] = signal["stage"]
#                     symbol_states[sym]["status"] = signal["status"]

#                     # تنفيذ الصفقة فوراً لأن الذاكرة تمنع التكرار تلقائياً
#                     if signal["signal"]:
#                         if live: place_order(sym, signal)

#                 live_display.update(generate_dashboard())
#                 time.sleep(1)

#             except KeyboardInterrupt:
#                 break
                
#     console.print(Rule("[bold red]Live Session Stopped[/]"))

if __name__ == "__main__":
    console.clear()
    console.print(Panel("[bold cyan]ICT Judas Swing Bot[/bold cyan]\n[dim]Timeframe: M5 | Session: 00:00 – 05:00 NY\n\nMomin Alatrash[/dim]", border_style="cyan", padding=(1, 4)))
    if not connect(): exit()

    console.print("\n[bold]Select Mode:[/]")
    console.print("  [cyan]1[/cyan] → Backtest")
    console.print("  [cyan]2[/cyan] → Paper Trading (Live Dashboard)")
    console.print("  [cyan]3[/cyan] → Live Trading (Real Orders)")
    choice = Prompt.ask("\n[bold cyan]Enter choice[/]", choices=["1", "2", "3"])

    reset_session_memory()
    if choice == "1": run_backtest()
    elif choice == "2": run_forward_test(live=False)
    elif choice == "3": run_forward_test(live=True)

    mt5.shutdown()

# ============================================================
# ENTRY POINT
# ============================================================
if __name__ == "__main__":
    console.print(Panel(
        "[bold cyan]ICT Judas Swing Bot[/bold cyan]\n"
        f"[dim]Symbols: {', '.join(SYMBOLS)} | Timeframe: M5[/dim]\n"
        "[dim]Session Window: 00:00 – 05:00 NY time[/dim]",
        border_style="cyan", padding=(1, 4)
    ))

    if not connect():
        exit()

    console.print("\n[bold]Select Mode:[/]")
    console.print("  [cyan]1[/cyan] → Backtest       [dim](choose period)[/dim]")
    console.print("  [cyan]2[/cyan] → Paper Trading   [dim](live dashboard, NO real orders)[/dim]")
    console.print("  [cyan]3[/cyan] → Live Trading    [dim](live dashboard, REAL orders on MT5)[/dim]")
    choice = Prompt.ask("\n[bold cyan]Enter choice[/]", choices=["1", "2", "3"])

    reset_session_memory()

    if choice == "1":
        run_backtest()
    elif choice == "2":
        run_forward_test(live=False)
    elif choice == "3":
        run_forward_test(live=True)

    mt5.shutdown()
    console.print(Rule("[dim]Session Ended[/dim]"))


# ============================================================
# ENTRY POINT
# ============================================================

if __name__ == "__main__":
    console.print(Panel(
        "[bold cyan]ICT Judas Swing Bot[/bold cyan]\n"
        f"[dim]Symbols: {', '.join(SYMBOLS)} | Timeframe: M1[/dim]\n"
        "[dim]Session Window: 00:00 – 05:00 NY time[/dim]",
        border_style="cyan", padding=(1, 4)
    ))

    if not connect():
        exit()

    console.print("\n[bold]Select Mode:[/]")
    console.print("  [cyan]1[/cyan] → Backtest       [dim](choose period)[/dim]")
    console.print("  [cyan]2[/cyan] → Paper Trading   [dim](live signals, no real orders)[/dim]")
    console.print("  [cyan]3[/cyan] → Live Trading    [dim](real orders on MT5)[/dim]")
    choice = Prompt.ask("\n[bold cyan]Enter choice[/]", choices=["1", "2", "3"])

    reset_session_memory()

    if choice == "1":
        run_backtest()
    elif choice == "2":
        run_forward_test(live=False)
    elif choice == "3":
        run_forward_test(live=True)

    mt5.shutdown()
    console.print(Rule("[dim]Session Ended[/dim]"))