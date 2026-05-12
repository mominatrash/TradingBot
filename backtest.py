# ============================================================
# backtest.py — ICT Strategy Backtester + Forward Tester
# EURUSD + XAUUSD in one table
# Powered by Rich
# ============================================================

import os
import time
from datetime import datetime, timezone
from concurrent.futures import ThreadPoolExecutor, as_completed
import MetaTrader5 as mt5
from dotenv import load_dotenv
from strategyOTE import generate_signal
from rich.console import Console
from rich.table import Table
from rich.panel import Panel
from rich import box
from rich.prompt import Prompt
from rich.rule import Rule

load_dotenv()

LOGIN    = int(os.getenv("MT5_LOGIN"))
PASSWORD = os.getenv("MT5_PASSWORD")
SERVER   = os.getenv("MT5_SERVER")

SYMBOLS         = ["EURUSD", "GBPUSD", "AUDUSD", "NZDUSD", "USDCAD", "XAUUSD"]
TIMEFRAME       = mt5.TIMEFRAME_M1
BACKTEST_DAYS   = 30 
CANDLES_NEEDED  = 30
INITIAL_BALANCE = 500

# Risk per trade per symbol (as % of balance)
RISK_PER_TRADE = {
    "EURUSD": 0.2,
    "GBPUSD": 0.2,
    "AUDUSD": 0.2,
    "NZDUSD": 0.2,
    "USDCAD": 0.2,
    "XAUUSD": 0.5,
}

SYMBOL_COLORS = {
    "EURUSD": "cyan",
    "GBPUSD": "bright_blue",
    "AUDUSD": "green",
    "NZDUSD": "bright_green",
    "USDCAD": "magenta",
    "XAUUSD": "yellow",
}

console = Console()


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


def fetch_candles(symbol):
    mt5.symbol_select(symbol, True)
    rates = mt5.copy_rates_from_pos(symbol, TIMEFRAME, 0, 99999)
    if rates is None or len(rates) == 0:
        return symbol, []
    candles = [
        {"time": r['time'], "open": r['open'],
         "high": r['high'], "low":  r['low'], "close": r['close']}
        for r in rates
    ]
    return symbol, candles


def simulate_trade(signal, future_candles, balance, symbol="EURUSD"):
    entry         = signal["entry"]
    sl            = signal["stop_loss"]
    tp            = signal["take_profit"]
    direction     = signal["signal"]
    risk_rate     = RISK_PER_TRADE.get(symbol, 0.01)
    risk_amount   = balance * risk_rate
    risk_in_price = abs(entry - sl)
    if risk_in_price == 0:
        return "OPEN", 0, balance
    for candle in future_candles:
        if direction == "LONG":
            if candle['low'] <= sl:
                return "LOSS", -risk_amount, balance - risk_amount
            if candle['high'] >= tp:
                return "WIN", risk_amount * 2, balance + risk_amount * 2
        elif direction == "SHORT":
            if candle['high'] >= sl:
                return "LOSS", -risk_amount, balance - risk_amount
            if candle['low'] <= tp:
                return "WIN", risk_amount * 2, balance + risk_amount * 2
    return "OPEN", 0, balance


def backtest_symbol(symbol, candles):
    trades  = []
    balance = INITIAL_BALANCE
    total   = len(candles)
    for i in range(CANDLES_NEEDED, total - 20):
        window         = candles[i - CANDLES_NEEDED : i]
        current_candle = candles[i]
        candle_dt      = datetime.fromtimestamp(current_candle['time'], tz=timezone.utc)
        signal = generate_signal(
            candles=window,
            current_price=current_candle['close'],
            current_time_utc=candle_dt,
        )
        if signal["signal"] in ("LONG", "SHORT"):
            future                = candles[i : i + 40]
            outcome, pnl, balance = simulate_trade(signal, future, balance, symbol)
            trades.append({
                "symbol":    symbol,
                "time":      candle_dt.strftime('%Y-%m-%d %H:%M'),
                "signal":    signal["signal"],
                "entry":     signal["entry"],
                "sl":        signal["stop_loss"],
                "tp":        signal["take_profit"],
                "kill_zone": signal["kill_zone"] or "—",
                "outcome":   outcome,
                "pnl":       round(pnl, 2),
                "balance":   round(balance, 2)
            })
    return symbol, trades


def run_backtest():
    # Download all symbols in parallel
    console.print(Rule(f"[bold cyan]Downloading Data — {', '.join(SYMBOLS)}[/]"))
    all_candles = {}

    with ThreadPoolExecutor(max_workers=len(SYMBOLS)) as executor:
        futures = {executor.submit(fetch_candles, sym): sym for sym in SYMBOLS}
        with console.status("[cyan]Downloading candles...[/]", spinner="dots"):
            for future in as_completed(futures):
                symbol, candles = future.result()
                all_candles[symbol] = candles
                status = f"[green]{len(candles):,} candles[/]" if candles else "[red]No data[/]"
                console.print(f"  [cyan]{symbol:8s}[/] {status}")

    # Backtest all symbols in parallel
    console.print(Rule("[bold cyan]Running ICT Backtest[/]"))
    all_trades = {}

    with ThreadPoolExecutor(max_workers=len(SYMBOLS)) as executor:
        futures = {
            executor.submit(backtest_symbol, sym, all_candles[sym]): sym
            for sym in SYMBOLS if all_candles.get(sym)
        }
        with console.status("[cyan]Scanning for ICT signals...[/]", spinner="dots"):
            for future in as_completed(futures):
                symbol, trades = future.result()
                all_trades[symbol] = trades
                console.print(f"  [cyan]{symbol:8s}[/] [yellow]{len(trades)} signals found[/]")

    # Merge and sort all trades by time
    merged = []
    for symbol, trades in all_trades.items():
        merged.extend(trades)
    merged.sort(key=lambda t: t["time"])

    # Print one combined table
    print_combined_table(merged)
    print_report(all_trades)


def print_combined_table(trades):
    if not trades:
        console.print(Panel("[yellow]No trades found.[/]", border_style="yellow"))
        return

    console.print(Rule(f"[bold white]All Trades — {len(trades)} total[/]"))

    table = Table(box=box.SIMPLE_HEAVY, header_style="bold cyan", border_style="dim", expand=True)
    table.add_column("Time",      style="dim",      width=18)
    table.add_column("Symbol",    justify="center", width=8)
    table.add_column("Signal",    justify="center", width=7)
    table.add_column("Kill Zone", style="yellow",   width=20)
    table.add_column("Entry",     justify="right",  width=10)
    table.add_column("SL",        justify="right",  width=10)
    table.add_column("TP",        justify="right",  width=10)
    table.add_column("Outcome",   justify="center", width=7)
    table.add_column("PnL",       justify="right",  width=10)
    table.add_column("Balance",   justify="right",  width=12)

    for t in trades:
        sym_color = SYMBOL_COLORS.get(t["symbol"], "white")
        sig_color = "green" if t["signal"]  == "LONG" else "red"
        out_color = "green" if t["outcome"] == "WIN"  else ("red" if t["outcome"] == "LOSS" else "yellow")
        pnl_color = "green" if t["pnl"] >= 0 else "red"
        pnl_sign  = "+" if t["pnl"] >= 0 else ""

        table.add_row(
            t["time"],
            f"[{sym_color}]{t['symbol']}[/]",
            f"[{sig_color}]{t['signal']}[/]",
            t["kill_zone"],
            f"{t['entry']:.5f}",
            f"{t['sl']:.5f}",
            f"{t['tp']:.5f}",
            f"[{out_color}]{t['outcome']}[/]",
            f"[{pnl_color}]{pnl_sign}${t['pnl']:.2f}[/]",
            f"[bold]${t['balance']:,.2f}[/]"
        )

    console.print(table)


def print_report(all_trades):
    console.print(Rule("[bold]Performance Report — Per Symbol[/]"))

    summary = Table(box=box.SIMPLE_HEAVY, header_style="bold cyan", border_style="cyan", expand=True)
    summary.add_column("Symbol",        style="bold",     width=10)
    summary.add_column("Trades",        justify="center", width=8)
    summary.add_column("Wins",          justify="center", width=7)
    summary.add_column("Losses",        justify="center", width=8)
    summary.add_column("Win Rate",      justify="center", width=10)
    summary.add_column("Total P&L",     justify="right",  width=13)
    summary.add_column("Final Balance", justify="right",  width=14)
    summary.add_column("Max DD",        justify="center", width=9)
    summary.add_column("Profit Factor", justify="center", width=14)

    for symbol in SYMBOLS:
        trades = all_trades.get(symbol, [])
        color  = SYMBOL_COLORS.get(symbol, "white")

        if not trades:
            summary.add_row(f"[{color}]{symbol}[/]", "0", "—", "—", "—", "—", "—", "—", "—")
            continue

        wins         = [t for t in trades if t["outcome"] == "WIN"]
        losses       = [t for t in trades if t["outcome"] == "LOSS"]
        total        = len(trades)
        win_rate     = (len(wins) / total * 100) if total > 0 else 0
        total_pnl    = sum(t["pnl"] for t in trades)
        final_bal    = trades[-1]["balance"]
        gross_wins   = sum(t["pnl"] for t in wins)
        gross_losses = abs(sum(t["pnl"] for t in losses))
        pf           = (gross_wins / gross_losses) if gross_losses > 0 else float('inf')

        # Max drawdown
        peak = INITIAL_BALANCE
        max_dd = 0
        running = INITIAL_BALANCE
        for t in trades:
            running += t["pnl"]
            if running > peak:
                peak = running
            dd = (peak - running) / peak * 100
            if dd > max_dd:
                max_dd = dd

        pnl_color = "green" if total_pnl >= 0 else "red"
        pnl_sign  = "+" if total_pnl >= 0 else ""
        wr_color  = "green" if win_rate >= 50 else "red"

        summary.add_row(
            f"[{color}]{symbol}[/]",
            str(total),
            f"[green]{len(wins)}[/]",
            f"[red]{len(losses)}[/]",
            f"[{wr_color}]{win_rate:.1f}%[/]",
            f"[{pnl_color}]{pnl_sign}${total_pnl:,.2f}[/]",
            f"[bold]${final_bal:,.2f}[/]",
            f"[red]{max_dd:.1f}%[/]",
            f"[yellow]{pf:.2f}[/]"
        )

    console.print(summary)

    # Combined total P&L
    total_all = sum(sum(t["pnl"] for t in trades) for trades in all_trades.values())
    sign  = "+" if total_all >= 0 else ""
    color = "green" if total_all >= 0 else "red"
    console.print(Panel(
        f"[dim]Combined P&L — All Symbols:[/]  [bold {color}]{sign}${total_all:,.2f}[/]",
        border_style=color, padding=(0, 4)
    ))


def run_forward_test():
    console.print(Panel(
        f"[bold]LIVE Forward Test[/]\n"
        f"[dim]Symbols  :[/] [cyan]{', '.join(SYMBOLS)}[/]\n"
        f"[dim]Timeframe:[/] [cyan]M1[/]   [dim]Press Ctrl+C to stop.[/]",
        border_style="red", title="Forward Test"
    ))

    last_times = {sym: None for sym in SYMBOLS}

    while True:
        try:
            now = datetime.now(timezone.utc).strftime('%Y-%m-%d %H:%M:%S')
            console.print(Rule(f"[dim]{now} UTC[/]"))

            for symbol in SYMBOLS:
                color = SYMBOL_COLORS.get(symbol, "white")
                rates = mt5.copy_rates_from_pos(symbol, TIMEFRAME, 0, CANDLES_NEEDED + 2)
                if rates is None or len(rates) < CANDLES_NEEDED:
                    console.print(f"  [{color}]{symbol}[/]  [red]No data[/]")
                    continue

                candles = [
                    {"time": r['time'], "open": r['open'],
                     "high": r['high'], "low":  r['low'], "close": r['close']}
                    for r in rates
                ]

                last_closed = candles[-2]
                if last_closed['time'] == last_times[symbol]:
                    tick  = mt5.symbol_info_tick(symbol)
                    price = tick.bid if tick else last_closed['close']
                    console.print(f"  [{color}]{symbol:8s}[/]  [white]{price:.5f}[/]  [dim]Waiting for next candle[/]")
                    continue

                last_times[symbol] = last_closed['time']
                candle_dt     = datetime.fromtimestamp(last_closed['time'], tz=timezone.utc)
                tick          = mt5.symbol_info_tick(symbol)
                current_price = tick.bid if tick else last_closed['close']

                signal = generate_signal(
                    candles=candles[:-1],
                    current_price=current_price,
                    current_time_utc=candle_dt
                )

                if signal["signal"]:
                    sig_color = "green" if signal["signal"] == "LONG" else "red"
                    console.print(Panel(
                        f"[bold {sig_color}]{signal['signal']} — {symbol}[/]\n\n"
                        f"[dim]Time       :[/]  {candle_dt.strftime('%H:%M')} UTC\n"
                        f"[dim]Price      :[/]  [white]{current_price:.5f}[/]\n"
                        f"[dim]Entry      :[/]  [white]{signal['entry']:.5f}[/]\n"
                        f"[dim]Stop Loss  :[/]  [red]{signal['stop_loss']:.5f}[/]\n"
                        f"[dim]Take Profit:[/]  [green]{signal['take_profit']:.5f}[/]\n"
                        f"[dim]Kill Zone  :[/]  [yellow]{signal.get('kill_zone', '—')}[/]",
                        border_style=sig_color,
                        title=f"[{color}]SIGNAL — {symbol}[/]",
                        width=48
                    ))
                else:
                    console.print(
                        f"  [{color}]{symbol:8s}[/]  "
                        f"[dim]{candle_dt.strftime('%H:%M')}[/]  "
                        f"[white]{current_price:.5f}[/]  [dim]No signal[/]"
                    )

            time.sleep(10)

        except KeyboardInterrupt:
            console.print(Rule("[bold red]Forward Test Stopped[/]"))
            break


if __name__ == "__main__":
    console.print(Panel(
        "[bold cyan]ICT Trading Bot[/bold cyan]\n"
        f"[dim]Symbols: {', '.join(SYMBOLS)} | Timeframe: M1 | Powered by Rich[/dim]",
        border_style="cyan", padding=(1, 4)
    ))
    if not connect():
        exit()
    console.print("\n[bold]Select Mode:[/]")
    console.print("  [cyan]1[/cyan] → Backtest [dim](historical — all symbols)[/dim]")
    console.print("  [cyan]2[/cyan] → Forward Test [dim](live signals — all symbols)[/dim]")
    choice = Prompt.ask("\n[bold cyan]Enter choice[/]", choices=["1", "2"])
    if choice == "1":
        run_backtest()
    elif choice == "2":
        run_forward_test()
    mt5.shutdown()
    console.print(Rule("[dim]Session Ended[/dim]"))