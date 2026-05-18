# ============================================================
# backtest_judas.py — ICT Judas Swing Backtester + Live Trading
# ============================================================

import os
import time
import threading
from datetime import datetime, timezone, timedelta
import MetaTrader5 as mt5
from dotenv import load_dotenv

# التعديل الوحيد تم هنا: تم ربط الملف بـ StrategyOTEv2.py
from StrategyOTEv2 import generate_signal, reset_session_memory, analyze_session, get_pip_size, to_ny, is_in_judas_window

from rich.console import Console
from rich.table import Table
from rich.panel import Panel
from rich import box
from rich.prompt import Prompt
from rich.rule import Rule
import msvcrt
import math


load_dotenv()

LOGIN    = int(os.getenv("MT5_LOGIN"))
PASSWORD = os.getenv("MT5_PASSWORD")
SERVER   = os.getenv("MT5_SERVER")

#SYMBOLS        = ["XAUUSD"]
#SYMBOLS        = ["BTCUSD" , "ETHUSD"]
#SYMBOLS        = ["USDJPY" , "EURJPY" , "CHFJPY"]
SYMBOLS        = ["EURUSD", "GBPUSD", "AUDUSD", "NZDUSD", "USDCAD", "XAUUSD" , "USDJPY" , "GBPJPY" , "EURJPY" , "AUDJPY" , "CHFJPY"]
#SYMBOLS        = ["EURUSD", "GBPUSD", "AUDUSD", "NZDUSD", "USDCAD", "USDJPY" , "GBPJPY" , "EURJPY" , "CHFJPY"]
#SYMBOLS        = ["AUDUSD", "NZDUSD", "USDCAD", "XAUUSD" , "USDJPY" , "GBPJPY" , "EURJPY" , "AUDJPY"]
#SYMBOLS        = ["XAUUSD" , "USDJPY" , "GBPJPY" , "EURJPY" , "AUDJPY" , "CHFJPY"]
TIMEFRAME      = mt5.TIMEFRAME_M5
CANDLES_NEEDED = 300
INITIAL_BALANCE = 500
RISK_PER_TRADE  = 0.02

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
        return "OPEN", 0, balance, 1
        
    for i, c in enumerate(future_candles):
        if direction == "LONG":
            if c['low']  <= sl: return "LOSS", -risk_amt,   balance - risk_amt, i
            if c['high'] >= tp: return "WIN",  risk_amt * 2, balance + risk_amt * 2, i
        else:
            if c['high'] >= sl: return "LOSS", -risk_amt,   balance - risk_amt, i
            if c['low']  <= tp: return "WIN",  risk_amt * 2, balance + risk_amt * 2, i
            
    return "OPEN", 0, balance, len(future_candles)


# ============================================================
# BACKTEST — SESSION-BASED (one signal per session)
# ============================================================

def backtest_symbol_sessions(symbol, candles, days):
    """
    Sliding Window Backtest:
    - يحلل الشموع خطوة بخطوة كما يحدث في السوق الحي (Live)
    - يمنع البوت من رؤية المستقبل
    - يدخل الصفقة في نفس توقيت اللايف فوراً
    """
    if len(candles) < 150:
        return []

    # تنظيف ذاكرة الجلسة لكل عملة
    reset_session_memory()

    trades   = []
    balance  = INITIAL_BALANCE
    window_size = 150 # نافذة الماضي التي ينظر إليها البوت
    in_trade_until_idx = 0

    cutoff_date = (datetime.now(timezone.utc) - timedelta(days=days)).timestamp()

    for i in range(window_size, len(candles) - 1):
        current_candle = candles[i]
        
        # تخطي الشموع القديمة أو الشموع إذا كنا داخل صفقة مفتوحة
        if current_candle['time'] < cutoff_date or i < in_trade_until_idx:
            continue

        current_dt = datetime.fromtimestamp(current_candle['time'], tz=timezone.utc)
        
        # أخذ نافذة الشموع السابقة فقط (الماضي) لكي لا يرى البوت المستقبل
        window = candles[i - window_size : i]

        # تمرير البيانات للاستراتيجية تماماً كما يحدث في التداول المباشر
        signal = generate_signal(window, current_candle['close'], current_dt, symbol)
        
        # إذا تم تفعيل دخول فعلي
        if signal is not None and signal.get("signal"):
            trade_future = candles[i:]
            outcome, pnl, new_balance, passed_candles = simulate_trade(signal, trade_future, balance)
            
            trades.append({
                "symbol":      symbol,
                "time":        current_dt.strftime('%Y-%m-%d %H:%M'),
                "signal":      signal["signal"],
                "entry":       signal["entry"],
                "sl":          signal["stop_loss"],
                "tp":          signal["take_profit"],
                "sweep_pips":  signal.get("sweep_pips", 0),
                "fvg_pips":    signal.get("fvg_pips", 0),
                "outcome":     outcome,
                "pnl":         round(pnl, 2),
                "balance":     round(new_balance, 2),
            })
            
            balance = new_balance
            # منع البوت من التداول مرة أخرى حتى تنتهي الصفقة الحالية
            in_trade_until_idx = i + passed_candles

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

    console.print(Rule(f"[bold white]ICT OTE Sniper — All Trades ({len(merged)} total)[/]"))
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
    console.print(Rule("[bold]ICT OTE Sniper — Performance Report[/]"))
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
    console.print(f"\n[bold cyan]Running ICT OTE Sniper backtest — last {days} days[/]\n")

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
# ============================================================
# LIVE TRADING DASHBOARD (PRO VERSION - ANTI FLICKER)
# ============================================================
# ============================================================
# LIVE TRADING DASHBOARD (PRO VERSION - PAGINATION & ALERTS)
# ============================================================
from rich.live import Live
from rich.layout import Layout
from rich.text import Text
from rich.console import Group
from rich.align import Align

def get_countdown_timer(now_utc):
    ny_time = to_ny(now_utc)
    h = ny_time.hour
    if (2 <= h < 5) or (7 <= h < 10): return "[bold white on dark_green] KILLZONE ACTIVE [/]"
    tomorrow = ny_time + timedelta(days=1 if h >= 10 else 0)
    if h < 2: next_session = ny_time.replace(hour=2, minute=0, second=0, microsecond=0)
    elif 5 <= h < 7: next_session = ny_time.replace(hour=7, minute=0, second=0, microsecond=0)
    else: next_session = tomorrow.replace(hour=2, minute=0, second=0, microsecond=0)
    diff = next_session - ny_time
    hours, remainder = divmod(diff.seconds, 3600)
    minutes, seconds = divmod(remainder, 60)
    return f"Next KZ: [bold yellow]{hours:02d}h {minutes:02d}m {seconds:02d}s[/]"

def generate_checklist(sym_data):
    stage = sym_data["stage"]
    current_price = sym_data["price"]
    
    # حساب النسبة المئوية ورسم شريط التقدم
    stage_pct = {0: 0, 1: 25, 2: 50, 3: 75, 4: 90, 5: 100}
    pct = stage_pct.get(stage, 0)
    filled = int(pct / 10)
    empty = 10 - filled
    bar_color = "green" if pct == 100 else ("yellow" if pct >= 75 else "cyan")
    progress_bar = Text.from_markup(f"[{bar_color}]{'■'*filled}[/][dim]{'■'*empty}[/] {pct}%\n")

    steps = [(1, "Impulse Leg"), (2, "MSS & Disp."), (3, "FVG Overlap"), (4, "Wait 0.62 Retrace")]
    lines = [progress_bar]
    
    if stage == 0:
        lines.append(Text("💤 Out of Killzone", style="dim"))
        lines.extend([Text("")] * 3) 
    elif stage == 5:
        lines.append(Text(" ACTIVE TRADE ", style="bold white on dark_green"))
        c = "bright_green" if sym_data.get('dir') == "LONG" else "bright_red"
        lines.append(Text(f"Type : {sym_data.get('dir')}", style=f"bold {c}"))
        lines.append(Text(f"Entry: {sym_data.get('entry', 0):.5f}", style="bold yellow"))
        lines.append(Text(f"SL   : {sym_data.get('sl', 0):.5f}", style="bold red"))
        lines.append(Text(f"TP   : {sym_data.get('tp', 0):.5f}", style="bold cyan"))
    else:
        for s_num, s_text in steps:
            if stage > s_num: lines.append(Text(f"✓ {s_text}", style="green"))
            elif stage == s_num: lines.append(Text(f"▶ {s_text}", style="bold yellow"))
            else: lines.append(Text(f"○ {s_text}", style="dim"))
            
    while len(lines) < 6: lines.append(Text(""))
    lines.append(Text(f"Price: {current_price:.5f}", style="bold white"))
    return Group(*lines)

def run_forward_test(live=False):
    mode_label = "[bold white on red] LIVE (REAL) [/]" if live else "[bold black on yellow] PAPER TRADING [/]"
    if live:
        console.print(Panel("[bold red]WARNING: Live trading is enabled.[/]", border_style="red"))
        if Prompt.ask("Type [bold]YES[/] to confirm", default="NO").upper() != "YES": return

    symbol_states = {sym: {"price": 0.0, "stage": 0, "status": "Loading...", "dir": "", "entry": 0, "sl": 0, "tp": 0} for sym in SYMBOLS}
    stop_event = threading.Event()
    
    # إعدادات الصفحات
    ITEMS_PER_PAGE = 6
    TOTAL_PAGES = math.ceil(len(SYMBOLS) / ITEMS_PER_PAGE)
    state = {"current_page": 0}

    # مسار (Thread) لقراءة أسهم الكيبورد والتنقل بين الصفحات
    def key_listener():
        while not stop_event.is_set():
            if msvcrt.kbhit():
                key = msvcrt.getch()
                if key in (b'\xe0', b'\x00'): # الأسهم
                    key = msvcrt.getch()
                    if key == b'K': # سهم يسار
                        state["current_page"] = max(0, state["current_page"] - 1)
                    elif key == b'M': # سهم يمين
                        state["current_page"] = min(TOTAL_PAGES - 1, state["current_page"] + 1)
            time.sleep(0.05)

    threading.Thread(target=key_listener, daemon=True).start()

    def generate_dashboard():
        now_utc = datetime.now(timezone.utc)
        ny = to_ny(now_utc)
        timer_str = get_countdown_timer(now_utc)
        
        # رادار التنبيهات الشامل (يبحث عن الصفقات في كل العملات)
        active_trades = [sym for sym, d in symbol_states.items() if d["stage"] == 5]
        if active_trades:
            alert_bar = f"[blink bold white on red] 🔔 ACTIVE TRADES: {', '.join(active_trades)} [/blink]"
        else:
            alert_bar = "[dim]No active trades right now.[/dim]"

        # شريط الهيدر (الصفحة الحالية، الوقت، والتنبيهات)
        header = Table.grid(expand=True)
        header.add_column(justify="left")
        header.add_column(justify="center")
        header.add_column(justify="right")
        header.add_row(
            f"{mode_label} | {timer_str}",
            alert_bar,
            f"[bold cyan]Page {state['current_page'] + 1} of {TOTAL_PAGES} (Use ⬅ ➡)[/]"
        )

        grid = Table.grid(expand=True, padding=(1, 2))
        grid.add_column(); grid.add_column(); grid.add_column()

        # استخراج عملات الصفحة الحالية فقط
        start_idx = state["current_page"] * ITEMS_PER_PAGE
        end_idx = start_idx + ITEMS_PER_PAGE
        page_symbols = SYMBOLS[start_idx:end_idx]

        panels = []
        for sym in page_symbols:
            data = symbol_states[sym]
            color = SYMBOL_COLORS.get(sym, "white")
            if data["stage"] == 5: color = "green" # تلوين المربع كله بالأخضر إذا دخل صفقة
            content = generate_checklist(data)
            panels.append(Panel(content, title=f"[bold {color}]{sym}[/]", border_style=color, width=38, height=11))

        for i in range(0, len(panels), 3):
            grid.add_row(*panels[i:i+3])

        return Panel(
            Group(header, Rule(style="dim"), grid), 
            title=f"ICT OTE Sniper Dashboard | NY: {ny.strftime('%H:%M:%S')}", 
            border_style="cyan"
        )

    def fetch_data_loop():
        while not stop_event.is_set():
            try:
                now_utc = datetime.now(timezone.utc)
                for sym in SYMBOLS:
                    rates = mt5.copy_rates_from_pos(sym, mt5.TIMEFRAME_M5, 0, 100)
                    if rates is None or len(rates) < 10: continue
                    candles = [{"time": r['time'], "open": r['open'], "high": r['high'], "low": r['low'], "close": r['close']} for r in rates]
                    
                    tick = mt5.symbol_info_tick(sym)
                    if tick is None: continue
                        
                    current_price = tick.bid
                    symbol_states[sym]["price"] = current_price
                    
                    signal = generate_signal(candles[:-1], current_price, now_utc, sym)
                    symbol_states[sym]["stage"] = signal["stage"]
                    symbol_states[sym]["status"] = signal["status"]

                    if signal.get("signal"):
                        symbol_states[sym]["dir"]   = signal["signal"]
                        symbol_states[sym]["entry"] = signal["entry"]
                        symbol_states[sym]["sl"]    = signal["stop_loss"]
                        symbol_states[sym]["tp"]    = signal["take_profit"]
                        if live: place_order(sym, signal)
            except Exception: pass 
            time.sleep(1)

    worker_thread = threading.Thread(target=fetch_data_loop, daemon=True)
    worker_thread.start()

    # استخدام screen=True يمنع الفليكرينج نهائياً ويحول الكونسول لتطبيق شاشة كاملة
    with Live(generate_dashboard(), refresh_per_second=4, screen=True) as live_display:
        try:
            while True:
                live_display.update(generate_dashboard())
                time.sleep(0.25)
        except KeyboardInterrupt:
            stop_event.set()
            worker_thread.join(timeout=1)
                
    console.print(Rule("[bold red]Live Session Stopped[/]"))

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
        "[bold cyan]ICT OTE Sniper Bot[/bold cyan]\n"
        f"[dim]Symbols: {', '.join(SYMBOLS)} | Timeframe: M5[/dim]\n"
        "[dim]Killzones: London (02-05) & New York (07-10) NY Time[/dim]",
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