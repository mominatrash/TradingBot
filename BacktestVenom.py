# ============================================================
# BacktestVenom.py — ICT Venom Backtester + Live Trading
# ============================================================

import os
import time
from datetime import datetime, timezone, timedelta
import MetaTrader5 as mt5
from dotenv import load_dotenv

from StrategyVenom import (
    generate_signal,
    reset_session_memory,
    analyze_venom_window,
    get_pip_size,
    to_ny,
    in_venom_window,
    VENOM_WINDOWS,
    get_stop_buffer,
    get_min_sweep_pips,
)

from rich.console import Console
from rich.table   import Table
from rich.panel   import Panel
from rich         import box
from rich.prompt  import Prompt
from rich.rule    import Rule

load_dotenv()

LOGIN    = int(os.getenv("MT5_LOGIN"))
PASSWORD = os.getenv("MT5_PASSWORD")
SERVER   = os.getenv("MT5_SERVER")

SYMBOLS        = ["EURUSD", "GBPUSD", "AUDUSD", "NZDUSD", "USDCAD", "XAUUSD",
                  "USDJPY", "GBPJPY", "EURJPY", "AUDJPY", "CHFJPY"]
TIMEFRAME       = mt5.TIMEFRAME_M5
CANDLES_NEEDED  = 120
INITIAL_BALANCE = 500
RISK_PER_TRADE  = 0.05

SYMBOL_COLORS = {
    "EURUSD": "cyan",       "GBPUSD": "bright_blue",
    "AUDUSD": "green",      "NZDUSD": "bright_green",
    "USDCAD": "magenta",    "XAUUSD": "yellow",
    "USDJPY": "bright_magenta",
}

console = Console()


# ============================================================
# CONNECTION
# ============================================================

def connect():
    with console.status("[bold cyan]Connecting to MetaTrader 5...[/]", spinner="dots"):
        time.sleep(1)
        if not mt5.initialize(login=LOGIN, password=PASSWORD, server=SERVER):
            console.print(Panel(f"[bold red]Connection Failed[/]\nError: {mt5.last_error()}",
                                border_style="red"))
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

def fetch_candles(symbol: str, days: int):
    mt5.symbol_select(symbol, True)
    count = min(days * 24 * 60, 99_999)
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

def simulate_trade(signal: dict, future_candles: list, balance: float):
    entry     = signal["entry"]
    sl        = signal["stop_loss"]
    tp        = signal["take_profit"]
    direction = signal["signal"]
    risk_amt  = balance * RISK_PER_TRADE

    for c in future_candles:
        if direction == "LONG":
            if c['low']  <= sl: return "LOSS", -risk_amt,     balance - risk_amt
            if c['high'] >= tp: return "WIN",   risk_amt * 2, balance + risk_amt * 2
        else:
            if c['high'] >= sl: return "LOSS", -risk_amt,     balance - risk_amt
            if c['low']  <= tp: return "WIN",   risk_amt * 2, balance + risk_amt * 2
    return "OPEN", 0, balance


# ============================================================
# BACKTEST — Day-by-Day Window Scan
# ============================================================

def backtest_symbol_venom(symbol: str, candles: list, days: int) -> list:
    if not candles or len(candles) < 50:
        return []

    pip_size = get_pip_size(candles[0]['close'])
    trades   = []
    balance  = INITIAL_BALANCE
    fired_windows = set()

    # Group candles by NY day
    days_candles = {}
    for c in candles:
        dt = datetime.fromtimestamp(c['time'], tz=timezone.utc)
        day_key = to_ny(dt).strftime('%Y-%m-%d')
        if day_key not in days_candles:
            days_candles[day_key] = []
        days_candles[day_key].append(c)

    cutoff = (datetime.now(timezone.utc) - timedelta(days=days)).strftime('%Y-%m-%d')

    for day_key in sorted(days_candles.keys()):
        if day_key < cutoff:
            continue

        day_candles = days_candles[day_key]

        for win_name, win_start, win_end in VENOM_WINDOWS:
            window_id = f"{symbol}_{day_key}_{win_name}"
            if window_id in fired_windows:
                continue

            # ── Build 90-min range ──
            window_candles = []
            for c in day_candles:
                dt = datetime.fromtimestamp(c['time'], tz=timezone.utc)
                m = to_ny(dt).hour * 60 + to_ny(dt).minute
                if win_start <= m < win_end:
                    window_candles.append(c)

            if len(window_candles) < 3:
                continue

            range_high = max(c['high'] for c in window_candles)
            range_low  = min(c['low']  for c in window_candles)

            # ── Post-window candles ──
            post_window = []
            for c in day_candles:
                dt = datetime.fromtimestamp(c['time'], tz=timezone.utc)
                m = to_ny(dt).hour * 60 + to_ny(dt).minute
                if m >= win_end:
                    post_window.append(c)

            if len(post_window) < 3:
                continue

            # ── Detect full Venom sequence ──
            setup = analyze_venom_window(post_window, range_high, range_low, pip_size, symbol)
            if not setup:
                continue

            direction = setup["signal"]
            entry_level = setup["entry"]
            sl = setup["stop_loss"]
            tp = setup["take_profit"]

            # ── Find entry on retrace after MSS ──
            mss_time = setup["mss_candle_time"]
            after_mss = [c for c in post_window if c['time'] > mss_time]
            if not after_mss:
                continue

            entry_found = False
            entry_price = None
            entry_time  = None
            tol = 2 * pip_size

            for c in after_mss[:24]:  # max 2 hours for retrace
                if direction == "LONG":
                    if c['low'] <= entry_level + tol:
                        entry_price = min(c['close'], entry_level)
                        entry_time = c['time']
                        entry_found = True
                        break
                else:
                    if c['high'] >= entry_level - tol:
                        entry_price = max(c['close'], entry_level)
                        entry_time = c['time']
                        entry_found = True
                        break

            if not entry_found:
                continue

            fired_windows.add(window_id)

            # ── Simulate trade from entry onwards ──
            entry_idx = None
            for i, c in enumerate(candles):
                if c['time'] == entry_time:
                    entry_idx = i
                    break

            if entry_idx is None or entry_idx >= len(candles) - 1:
                continue

            future = candles[entry_idx + 1:]
            outcome, pnl, balance = simulate_trade({
                "signal": direction, "entry": entry_price,
                "stop_loss": sl, "take_profit": tp
            }, future, balance)

            trades.append({
                "symbol":      symbol,
                "time":        datetime.fromtimestamp(entry_time, tz=timezone.utc).strftime('%Y-%m-%d %H:%M'),
                "kill_zone":   win_name,
                "signal":      direction,
                "entry":       entry_price,
                "sl":          sl,
                "tp":          tp,
                "swept_level": setup["swept_level"],
                "sweep_pips":  setup["sweep_pips"],
                "fvg_pips":    setup["fvg"]["gap_pips"] if setup["fvg"] else 0.0,
                "outcome":     outcome,
                "pnl":         round(pnl, 2),
                "balance":     round(balance, 2),
            })

    return trades


# ============================================================
# PERIOD SELECTOR
# ============================================================

def ask_period() -> int:
    console.print("\n[bold]Select Backtest Period:[/]")
    console.print("  [cyan]1[/cyan] → 7 days")
    console.print("  [cyan]2[/cyan] → 1 month  (30 days)")
    console.print("  [cyan]3[/cyan] → 3 months (90 days)")
    console.print("  [cyan]4[/cyan] → 6 months (180 days)")
    console.print("  [cyan]5[/cyan] → 1 year   (365 days)")
    console.print("  [cyan]6[/cyan] → Custom")
    choice = Prompt.ask("\n[bold cyan]Enter choice[/]", choices=["1","2","3","4","5","6"])
    days_map = {"1": 7, "2": 30, "3": 90, "4": 180, "5": 365}
    if choice in days_map:
        return days_map[choice]
    custom = Prompt.ask("[bold cyan]Enter number of days[/]")
    try:
        return max(1, int(custom))
    except Exception:
        return 30


# ============================================================
# DISPLAY
# ============================================================

def print_trades_table(all_trades: dict):
    merged = sorted(
        [t for trades in all_trades.values() for t in trades],
        key=lambda t: t["time"]
    )
    if not merged:
        console.print(Panel("[yellow]No trades triggered in this period.[/]", border_style="yellow"))
        return

    console.print(Rule(f"[bold white]ICT Venom — All Trades ({len(merged)} total)[/]"))
    table = Table(box=box.SIMPLE_HEAVY, header_style="bold cyan", border_style="dim", expand=True)
    table.add_column("Time",       style="dim",      width=18)
    table.add_column("Symbol",     justify="center", width=8)
    table.add_column("Window",     justify="center", width=12)
    table.add_column("Signal",     justify="center", width=7)
    table.add_column("Entry",      justify="right",  width=10)
    table.add_column("SL",         justify="right",  width=10)
    table.add_column("TP",         justify="right",  width=10)
    table.add_column("Swept",      justify="right",  width=10)
    table.add_column("Sweep p",    justify="center", width=8)
    table.add_column("FVG p",      justify="center", width=7)
    table.add_column("Outcome",    justify="center", width=8)
    table.add_column("PnL",        justify="right",  width=10)
    table.add_column("Balance",    justify="right",  width=12)

    for t in merged:
        sc  = SYMBOL_COLORS.get(t["symbol"], "white")
        sgc = "green" if t["signal"] == "LONG" else "red"
        oc  = "green" if t["outcome"] == "WIN"  else ("red" if t["outcome"] == "LOSS" else "yellow")
        pc  = "green" if t["pnl"] >= 0 else "red"
        ps  = "+" if t["pnl"] >= 0 else ""
        table.add_row(
            t["time"], f"[{sc}]{t['symbol']}[/]", f"[dim]{t['kill_zone']}[/]",
            f"[{sgc}]{t['signal']}[/]",
            f"{t['entry']:.5f}", f"{t['sl']:.5f}", f"{t['tp']:.5f}",
            f"{t['swept_level']:.5f}", f"{t['sweep_pips']}p", f"{t['fvg_pips']}p",
            f"[{oc}]{t['outcome']}[/]",
            f"[{pc}]{ps}${t['pnl']:.2f}[/]", f"[bold]${t['balance']:,.2f}[/]",
        )
    console.print(table)


def print_report(all_trades: dict, days: int):
    console.print(Rule("[bold]ICT Venom — Performance Report[/]"))
    table = Table(box=box.SIMPLE_HEAVY, header_style="bold cyan", border_style="cyan", expand=True)
    table.add_column("Symbol",        style="bold",     width=10)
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
        f"[dim]Period: {days} days | Combined P&L:[/]  [bold {color}]{sign}${total_pnl_all:,.2f}[/]",
        border_style=color, padding=(0, 4)
    ))


# ============================================================
# RUN BACKTEST
# ============================================================

def run_backtest():
    days = ask_period()
    console.print(f"\n[bold cyan]Running ICT Venom backtest — last {days} days[/]\n")
    all_trades = {}
    for sym in SYMBOLS:
        color = SYMBOL_COLORS.get(sym, "white")
        with console.status(f"[{color}]{sym}[/] — fetching & scanning...", spinner="dots"):
            _, candles = fetch_candles(sym, days)
            if not candles:
                console.print(f"  [{color}]{sym:8s}[/] [red]No data[/]")
                all_trades[sym] = []
                continue
            trades = backtest_symbol_venom(sym, candles, days)
        all_trades[sym] = trades
        console.print(
            f"  [{color}]{sym:8s}[/] "
            f"[dim]{len(candles):,} candles[/] → "
            f"[yellow]{len(trades)} signals[/]"
        )
    print_trades_table(all_trades)
    print_report(all_trades, days)


# ============================================================
# LIVE ORDER PLACEMENT
# ============================================================

def calculate_lot_size(symbol: str, sl_pips: float, balance: float,
                        risk_pct: float = 0.01) -> float:
    risk_amount = balance * risk_pct
    symbol_info = mt5.symbol_info(symbol)
    if symbol_info is None:
        return 0.01
    pip_size  = 0.10 if "XAU" in symbol else (0.01 if "JPY" in symbol else 0.0001)
    pip_value = symbol_info.trade_tick_value * (pip_size / symbol_info.trade_tick_size)
    if pip_value <= 0 or sl_pips <= 0:
        return 0.01
    lot = risk_amount / (sl_pips * pip_value)
    return round(max(symbol_info.volume_min, min(lot, symbol_info.volume_max)), 2)


def place_order(symbol: str, signal: dict):
    info = mt5.symbol_info(symbol)
    if info is None:
        console.print(f"[red]Symbol {symbol} not found[/]")
        return None
    if not info.visible:
        mt5.symbol_select(symbol, True)
    tick     = mt5.symbol_info_tick(symbol)
    pip_size = 0.10 if "XAU" in symbol else (0.01 if "JPY" in symbol else 0.0001)
    balance  = mt5.account_info().balance
    sl_pips  = abs(signal["entry"] - signal["stop_loss"]) / pip_size
    lot      = calculate_lot_size(symbol, sl_pips, balance)
    if signal["signal"] == "LONG":
        order_type = mt5.ORDER_TYPE_BUY;  price = tick.ask
    else:
        order_type = mt5.ORDER_TYPE_SELL; price = tick.bid
    request = {
        "action": mt5.TRADE_ACTION_DEAL, "symbol": symbol, "volume": lot,
        "type": order_type, "price": price,
        "sl": signal["stop_loss"], "tp": signal["take_profit"],
        "deviation": 20, "magic": 20250202, "comment": "ICT Venom v1",
        "type_time": mt5.ORDER_TIME_GTC, "type_filling": mt5.ORDER_FILLING_IOC,
    }
    result = mt5.order_send(request)
    if result.retcode == mt5.TRADE_RETCODE_DONE:
        return result
    console.print(f"[red]Order failed: {result.retcode} — {result.comment}[/]")
    return None


# ============================================================
# FORWARD TEST
# ============================================================

def run_forward_test(live: bool = False):
    mode_label = "[bold red]LIVE TRADING[/]" if live else "[bold yellow]Paper Trading[/]"
    win_display = " | ".join(f"{n} {s//60:02d}:{s%60:02d}–{e//60:02d}:{e%60:02d} NY"
                              for n, s, e in VENOM_WINDOWS)
    console.print(Panel(
        f"{mode_label}\n[bold]ICT Venom — Forward Test[/]\n"
        f"[dim]Symbols : {', '.join(SYMBOLS)}[/]\n"
        f"[dim]Windows : {win_display}[/]\n[dim]Press Ctrl+C to stop.[/]",
        border_style="red" if live else "yellow", title="Forward Test"
    ))
    if live:
        console.print(Panel(
            "[bold red]WARNING: Live trading enabled.[/]\nReal orders will be placed.",
            border_style="red"
        ))
        if Prompt.ask("Type YES to confirm", default="NO").upper() != "YES":
            console.print("[yellow]Cancelled.[/]"); return

    fired_windows = {}
    last_candle   = {sym: None for sym in SYMBOLS}

    while True:
        try:
            now_utc = datetime.now(timezone.utc)
            in_win, win_name, _, _ = in_venom_window(now_utc)

            if in_win:
                ny = to_ny(now_utc)
                console.print(f"[dim]{now_utc.strftime('%H:%M:%S')} UTC — "
                               f"Inside {win_name} window (NY: {ny.strftime('%H:%M')}) — marking range...[/]")
                time.sleep(60)
                continue

            console.print(Rule(f"[dim]{now_utc.strftime('%Y-%m-%d %H:%M:%S')} UTC[/]"))
            for sym in SYMBOLS:
                color = SYMBOL_COLORS.get(sym, "white")
                rates = mt5.copy_rates_from_pos(sym, TIMEFRAME, 0, CANDLES_NEEDED + 2)
                if rates is None or len(rates) < CANDLES_NEEDED:
                    continue
                candles = [{"time": r['time'], "open": r['open'], "high": r['high'],
                            "low": r['low'],  "close": r['close']} for r in rates]
                last_closed = candles[-2]
                if last_closed['time'] == last_candle[sym]:
                    continue
                last_candle[sym] = last_closed['time']
                candle_dt  = datetime.fromtimestamp(last_closed['time'], tz=timezone.utc)
                tick       = mt5.symbol_info_tick(sym)
                price      = tick.bid if tick else last_closed['close']
                ny         = to_ny(candle_dt)
                m          = ny.hour * 60 + ny.minute

                # Find which window just ended (if any)
                active_window = None
                for wn, ws, we in VENOM_WINDOWS:
                    if we <= m < we + 30:  # within 30 min after window
                        active_window = (wn, ws, we)
                        break

                if not active_window:
                    console.print(f"  [{color}]{sym:8s}[/]  [dim]Outside post-window phase[/]")
                    continue

                wn, ws, we = active_window
                window_id = f"{sym}_{ny.strftime('%Y-%m-%d')}_{wn}"
                if window_id in fired_windows:
                    console.print(f"  [{color}]{sym:8s}[/]  [dim]Already fired {wn}[/]")
                    continue

                signal = generate_signal(candles[:-1], price, candle_dt, symbol=sym)
                if signal["signal"]:
                    sig_color = "green" if signal["signal"] == "LONG" else "red"
                    console.print(Panel(
                        f"[bold {sig_color}]{signal['signal']} — {sym}[/]\n\n"
                        f"[dim]Entry       :[/]  [white]{signal['entry']:.5f}[/]\n"
                        f"[dim]Stop Loss   :[/]  [red]{signal['stop_loss']:.5f}[/]\n"
                        f"[dim]Take Profit :[/]  [green]{signal['take_profit']:.5f}[/]\n"
                        f"[dim]Swept Level :[/]  [yellow]{signal['swept_level']:.5f}[/]\n"
                        f"[dim]Sweep Pips  :[/]  {signal['sweep_pips']}p\n"
                        f"[dim]Window      :[/]  [cyan]{signal['kill_zone']}[/]",
                        border_style=sig_color,
                        title=f"[{color}]VENOM — {sym}[/]", width=55
                    ))
                    fired_windows[window_id] = True
                    if live:
                        result = place_order(sym, signal)
                        if result:
                            console.print(Panel(
                                f"[bold green]Order Placed![/]\n"
                                f"Ticket: {result.order} | Vol: {result.volume} | Price: {result.price}",
                                border_style="green", title=f"MT5 — {sym}"
                            ))
                    else:
                        console.print(f"  [dim](Paper mode)[/]")
                else:
                    reason = signal["reason"][-1] if signal["reason"] else "—"
                    console.print(f"  [{color}]{sym:8s}[/]  [white]{price:.5f}[/]  [dim]{reason[:60]}[/]")

            time.sleep(60)
        except KeyboardInterrupt:
            console.print(Rule("[bold red]Forward Test Stopped[/]"))
            break


# ============================================================
# ENTRY POINT
# ============================================================

if __name__ == "__main__":
    console.print(Panel(
        "[bold cyan]ICT Venom Bot v1[/bold cyan]\n"
        f"[dim]Symbols: {', '.join(SYMBOLS)} | Timeframe: M5[/dim]\n"
        "[dim]Windows: Pre-London 01:30-03:00 | Pre-NY 08:00-09:30 | NY PM 12:00-13:30[/dim]",
        border_style="cyan", padding=(1, 4)
    ))
    if not connect():
        exit()
    console.print("\n[bold]Select Mode:[/]")
    console.print("  [cyan]1[/cyan] → Backtest")
    console.print("  [cyan]2[/cyan] → Paper Trading")
    console.print("  [cyan]3[/cyan] → Live Trading")
    choice = Prompt.ask("\n[bold cyan]Enter choice[/]", choices=["1", "2", "3"])
    reset_session_memory()
    if choice == "1":   run_backtest()
    elif choice == "2": run_forward_test(live=False)
    elif choice == "3": run_forward_test(live=True)
    mt5.shutdown()
    console.print(Rule("[dim]Session Ended[/dim]"))