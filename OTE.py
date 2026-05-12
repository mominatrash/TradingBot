# ╔══════════════════════════════════════════════════════════════════╗
# ║         ICT OTE BOT  v3.0  —  ote_backtest.py                  ║
# ║  Multi-Symbol · Auto Bias · Unicorn-Style UI · Live Trading     ║
# ╚══════════════════════════════════════════════════════════════════╝

import os, sys, time
import MetaTrader5 as mt5
import pandas as pd
import numpy as np
from datetime import datetime, timezone, timedelta
import pytz
from dotenv import load_dotenv

from rich.console  import Console
from rich.table    import Table
from rich.panel    import Panel
from rich.prompt   import Prompt, Confirm
from rich.rule     import Rule
from rich          import box
from rich.progress import Progress, SpinnerColumn, TextColumn, BarColumn, TimeElapsedColumn
from rich.columns  import Columns
from rich.text     import Text
from rich.align    import Align

load_dotenv()
console = Console()

# ══════════════════════════════════════════════════════════════════
#   ★  SYMBOLS ARRAY — edit this list to test any instruments ★
# ══════════════════════════════════════════════════════════════════
SYMBOLS = [
    "EURUSD",
    "GBPUSD",
    "USDJPY",
    "XAUUSD",
    "AUDUSD",
    "USDCAD",
    "GBPJPY",
    "EURJPY",
]
# You can add/remove any MT5-available symbol above.
# The backtest will run all of them in sequence and show
# a combined report at the end.

# ══════════════════════════════════════════════════════════════════
#   MT5 CREDENTIALS
# ══════════════════════════════════════════════════════════════════
MT5_LOGIN    = int(os.getenv("MT5_LOGIN",    "0"))
MT5_PASSWORD = os.getenv("MT5_PASSWORD",     "")
MT5_SERVER   = os.getenv("MT5_SERVER",       "")

# ══════════════════════════════════════════════════════════════════
#   STRATEGY CONSTANTS
# ══════════════════════════════════════════════════════════════════
STOP_LOSS_PIPS = 5
SWING_LOOKBACK = 10
FIB_ENTRY      = 0.62
FIB_705        = 0.705
FIB_OTE_HIGH   = 0.79
NY_TZ          = pytz.timezone("America/New_York")

KILL_ZONES = {
    "London":   (2 * 60,       5 * 60),       # 02:00–05:00 NY
    "New York": (8 * 60 + 30, 11 * 60),       # 08:30–11:00 NY
}

# Colour per symbol (cycles if more than defined)
SYM_COLORS = [
    "cyan", "bright_blue", "green", "yellow",
    "magenta", "bright_cyan", "bright_green", "bright_magenta",
]

def sym_color(symbol: str) -> str:
    idx = SYMBOLS.index(symbol) if symbol in SYMBOLS else 0
    return SYM_COLORS[idx % len(SYM_COLORS)]

# ── Pip size map ─────────────────────────────────────────────────
PIP_MAP = {
    "JPY": 0.01, "XAU": 0.10, "XAG": 0.01,
    "NAS": 1.0,  "US30": 1.0, "SPX": 0.1, "US500": 0.1,
}
def get_pip_size(symbol: str) -> float:
    for k, v in PIP_MAP.items():
        if k in symbol.upper():
            return v
    return 0.0001

# ── Initial balance for simulation ──────────────────────────────
INITIAL_BALANCE = 500.0
RISK_PCT        = 0.05      # 5 % risk per trade (for $ PnL simulation)


# ══════════════════════════════════════════════════════════════════
#   MT5 CONNECTION & DATA FETCH
# ══════════════════════════════════════════════════════════════════

def connect_mt5() -> bool:
    with console.status("[bold cyan]Connecting to MetaTrader 5...[/]", spinner="dots"):
        time.sleep(0.6)
        ok = mt5.initialize(login=MT5_LOGIN, password=MT5_PASSWORD, server=MT5_SERVER)
    if not ok:
        console.print(Panel(
            f"[bold red]Connection Failed[/]\n[dim]{mt5.last_error()}[/]",
            border_style="red"
        ))
        return False
    info = mt5.account_info()
    console.print(Panel(
        f"[bold green]✓ Connected[/]   "
        f"[dim]Account[/] [cyan]{info.login}[/]   "
        f"[dim]Server[/] [cyan]{info.server}[/]   "
        f"[dim]Balance[/] [green]${info.balance:,.2f}[/]",
        border_style="green", title="[bold]MetaTrader 5[/]", padding=(0, 2)
    ))
    return True


def fetch_ohlcv(symbol: str, timeframe: int, n_bars: int) -> pd.DataFrame:
    mt5.symbol_select(symbol, True)
    rates = mt5.copy_rates_from_pos(symbol, timeframe, 0, n_bars)
    if rates is None or len(rates) == 0:
        raise RuntimeError(f"No data — {symbol} tf={timeframe}: {mt5.last_error()}")
    df = pd.DataFrame(rates)
    df['time'] = pd.to_datetime(df['time'], unit='s', utc=True)
    df.set_index('time', inplace=True)
    return df[['open', 'high', 'low', 'close', 'tick_volume']].sort_index()


# ══════════════════════════════════════════════════════════════════
#   TIMEZONE HELPERS
# ══════════════════════════════════════════════════════════════════

def utc_to_ny(dt) -> datetime:
    if isinstance(dt, pd.Timestamp):
        dt = dt.to_pydatetime()
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(NY_TZ)

def ny_minutes(dt) -> int:
    ny = utc_to_ny(dt)
    return ny.hour * 60 + ny.minute

def get_kill_zone(dt):
    m = ny_minutes(dt)
    for name, (s, e) in KILL_ZONES.items():
        if s <= m < e:
            return name
    return None

def kz_close_utc(zone: str, dt) -> datetime:
    ny    = utc_to_ny(dt)
    end_m = KILL_ZONES[zone][1]
    end   = ny.replace(hour=end_m // 60, minute=end_m % 60, second=0, microsecond=0)
    return end.astimezone(timezone.utc)


# ══════════════════════════════════════════════════════════════════
#   AUTOMATIC DAILY BIAS  (3-layer ICT hierarchy)
# ══════════════════════════════════════════════════════════════════

def find_d1_fvg(d1: pd.DataFrame, lb: int = 10):
    if len(d1) < lb + 2:
        return None, 0.0, 0.0
    recent = d1.iloc[-(lb + 2):-1]
    for i in range(len(recent) - 2, 0, -1):
        p, n = recent.iloc[i - 1], recent.iloc[i + 1]
        if p['high'] < n['low']:   return "BULLISH", n['low'],  p['high']
        if p['low']  > n['high']:  return "BEARISH", p['low'],  n['high']
    return None, 0.0, 0.0

def find_d1_ob(d1: pd.DataFrame, lb: int = 10):
    if len(d1) < lb + 1:
        return None, 0.0, 0.0
    recent = d1.iloc[-lb:]
    for i in range(len(recent) - 2, 0, -1):
        c, nx = recent.iloc[i], recent.iloc[i + 1]
        if c['close'] < c['open'] and nx['close'] > c['high']:
            return "BULLISH", c['high'], c['low']
        if c['close'] > c['open'] and nx['close'] < c['low']:
            return "BEARISH", c['high'], c['low']
    return None, 0.0, 0.0

def get_daily_bias(d1: pd.DataFrame, price: float) -> tuple[str, str]:
    if len(d1) < 3:
        return "BULLISH", "Insufficient D1 data"
    prev, pp = d1.iloc[-2], d1.iloc[-3]

    # Layer 1 — structure
    ms_bias, ms_reason = None, ""
    if prev['close'] > pp['high']:
        ms_bias,   ms_reason = "BULLISH", "D1 close above prior high"
    elif prev['close'] < pp['low']:
        ms_bias,   ms_reason = "BEARISH", "D1 close below prior low"

    # Layer 2 — FVG
    fb, ft, fbo = find_d1_fvg(d1, 10)
    if fb == "BULLISH" and fbo <= price <= ft:
        return "BULLISH", f"Inside D1 Bull FVG [{fbo:.5f}–{ft:.5f}]"
    if fb == "BEARISH" and fbo <= price <= ft:
        return "BEARISH", f"Inside D1 Bear FVG [{fbo:.5f}–{ft:.5f}]"

    # Layer 3 — OB
    ob, ot, obo = find_d1_ob(d1, 10)
    tol = 10 * get_pip_size("")
    if ob == "BULLISH" and (obo - tol) <= price <= (ot + tol):
        return "BULLISH", f"D1 Bull OB [{obo:.5f}–{ot:.5f}]"
    if ob == "BEARISH" and (obo - tol) <= price <= (ot + tol):
        return "BEARISH", f"D1 Bear OB [{obo:.5f}–{ot:.5f}]"

    if ms_bias:
        return ms_bias, ms_reason
    last = d1.iloc[-2]
    return ("BULLISH", "Fallback — bull candle") if last['close'] >= last['open'] \
        else ("BEARISH", "Fallback — bear candle")


# ══════════════════════════════════════════════════════════════════
#   SWING DETECTION
# ══════════════════════════════════════════════════════════════════

def detect_swings(df: pd.DataFrame, lb: int = 10) -> pd.DataFrame:
    highs, lows, n = df['high'].values, df['low'].values, len(df)
    sh, sl = np.zeros(n, bool), np.zeros(n, bool)
    for i in range(lb, n - lb):
        wh = highs[i - lb: i + lb + 1]
        wl = lows[i  - lb: i + lb + 1]
        if highs[i] == wh.max(): sh[i] = True
        if lows[i]  == wl.min(): sl[i] = True
    df = df.copy()
    df['swing_high'] = sh
    df['swing_low']  = sl
    return df


# ══════════════════════════════════════════════════════════════════
#   FIBONACCI OTE
# ══════════════════════════════════════════════════════════════════

def calc_fib(sh: float, sl: float, direction: str, pip: float) -> dict:
    r = sh - sl
    if direction == "BEARISH":
        return dict(fib_0=sl, fib_62=sl+r*FIB_ENTRY, fib_705=sl+r*FIB_705,
                    fib_79=sl+r*FIB_OTE_HIGH, fib_100=sh,
                    sl=sh + STOP_LOSS_PIPS*pip, tp=sl)
    else:
        return dict(fib_0=sh, fib_62=sh-r*FIB_ENTRY, fib_705=sh-r*FIB_705,
                    fib_79=sh-r*FIB_OTE_HIGH, fib_100=sl,
                    sl=sl - STOP_LOSS_PIPS*pip, tp=sh)


# ══════════════════════════════════════════════════════════════════
#   SWING PAIR FINDER
# ══════════════════════════════════════════════════════════════════

def find_swing_pair(m15: pd.DataFrame, idx: int, direction: str, pip: float, lb: int = 60):
    start  = max(0, idx - lb)
    window = m15.iloc[start:idx]
    sh_df  = window[window['swing_high']].tail(5)
    sl_df  = window[window['swing_low']].tail(5)
    if sh_df.empty or sl_df.empty:
        return None
    if direction == "BEARISH":
        for sl_t, slr in sl_df[::-1].iterrows():
            vsh = sh_df[sh_df.index < sl_t]
            if vsh.empty: continue
            sh_t = vsh.index[-1]
            sh_p, sl_p = vsh.loc[sh_t, 'high'], slr['low']
            if (sh_p - sl_p) >= 10 * pip:
                return sh_p, sl_p, sh_t, sl_t
    else:
        for sh_t, shr in sh_df[::-1].iterrows():
            vsl = sl_df[sl_df.index < sh_t]
            if vsl.empty: continue
            sl_t = vsl.index[-1]
            sl_p, sh_p = vsl.loc[sl_t, 'low'], shr['high']
            if (sh_p - sl_p) >= 10 * pip:
                return sh_p, sl_p, sh_t, sl_t
    return None


# ══════════════════════════════════════════════════════════════════
#   MAE / MFE
# ══════════════════════════════════════════════════════════════════

def mae_mfe(m5: pd.DataFrame, t0, t1, entry: float, direction: str, pip: float):
    bars = m5.loc[(m5.index >= t0) & (m5.index <= t1)]
    if bars.empty: return 0.0, 0.0
    if direction == "BEARISH":
        mae = max(0.0, (bars['high'].max() - entry) / pip)
        mfe = max(0.0, (entry - bars['low'].min())  / pip)
    else:
        mae = max(0.0, (entry - bars['low'].min())  / pip)
        mfe = max(0.0, (bars['high'].max() - entry) / pip)
    return round(mae, 1), round(mfe, 1)


# ══════════════════════════════════════════════════════════════════
#   BACKTEST ENGINE  (single symbol)
# ══════════════════════════════════════════════════════════════════

def backtest_symbol(symbol: str, m15: pd.DataFrame, m5: pd.DataFrame,
                     d1: pd.DataFrame) -> list[dict]:
    pip      = get_pip_size(symbol)
    m15      = detect_swings(m15, SWING_LOOKBACK)
    trades   = []
    fired    = {}
    bias_cache: dict[str, tuple[str, str]] = {}
    balance  = INITIAL_BALANCE
    n        = len(m15)

    for i in range(SWING_LOOKBACK + 5, n):
        c_time = m15.index[i]
        candle = m15.iloc[i]
        kz     = get_kill_zone(c_time)
        if kz is None: continue

        ny_date = utc_to_ny(c_time).strftime('%Y-%m-%d')
        kz_key  = f"{ny_date}_{kz}"
        if fired.get(kz_key): continue

        # Auto daily bias (no look-ahead)
        if ny_date not in bias_cache:
            cut      = pd.Timestamp(ny_date, tz='America/New_York')
            d1_slice = d1[d1.index < cut]
            if len(d1_slice) < 3: continue
            bias, reason = get_daily_bias(d1_slice, float(candle['close']))
            bias_cache[ny_date] = (bias, reason)
        bias, reason = bias_cache[ny_date]

        # Swing pair
        res = find_swing_pair(m15, i, bias, pip, 60)
        if res is None: continue
        sh_p, sl_p, _, _ = res

        fibs        = calc_fib(sh_p, sl_p, bias, pip)
        entry_price = fibs["fib_62"]
        sl_price    = fibs["sl"]
        tp_price    = fibs["tp"]

        # OTE touch check
        if bias == "BEARISH":
            touched = candle['high'] >= entry_price and entry_price <= fibs["fib_100"]
        else:
            touched = candle['low'] <= entry_price and entry_price >= fibs["fib_100"]
        if not touched: continue

        # Simulate on M5
        fired[kz_key] = True
        kz_end = kz_close_utc(kz, c_time)
        m5_win = m5.loc[(m5.index >= c_time) & (m5.index <= kz_end)]
        if m5_win.empty: continue

        exit_price, exit_time, exit_reason = None, None, None
        for m5t, bar in m5_win.iterrows():
            if bias == "BEARISH":
                if bar['high'] >= sl_price:
                    exit_price, exit_time, exit_reason = sl_price, m5t, "Stop Loss"; break
                if bar['low'] <= tp_price:
                    exit_price, exit_time, exit_reason = tp_price, m5t, "Take Profit"; break
            else:
                if bar['low'] <= sl_price:
                    exit_price, exit_time, exit_reason = sl_price, m5t, "Stop Loss"; break
                if bar['high'] >= tp_price:
                    exit_price, exit_time, exit_reason = tp_price, m5t, "Take Profit"; break

        if exit_price is None:
            lb = m5_win.iloc[-1]
            exit_price, exit_time = float(lb['close']), m5_win.index[-1]
            exit_reason = f"Time Exit ({kz[:2]})"

        pnl_pips = (entry_price - exit_price) / pip if bias == "BEARISH" \
                   else (exit_price - entry_price) / pip
        pnl_pips = round(pnl_pips, 1)

        # $ PnL simulation (fixed risk)
        risk_amt = balance * RISK_PCT
        pnl_usd  = risk_amt * 2 if pnl_pips > 0 else -risk_amt
        balance  = round(balance + pnl_usd, 2)

        adv, fav = mae_mfe(m5, c_time, exit_time, entry_price, bias, pip)

        trades.append({
            "symbol":      symbol,
            "time_ny":     utc_to_ny(c_time).strftime('%Y-%m-%d %H:%M'),
            "time_utc":    c_time,
            "kz":          kz,
            "direction":   bias,
            "bias_reason": reason,
            "sh":          round(sh_p, 5),
            "sl_lvl":      round(sl_p, 5),
            "entry":       round(entry_price, 5),
            "sl":          round(sl_price, 5),
            "tp":          round(tp_price, 5),
            "exit_time":   utc_to_ny(exit_time).strftime('%Y-%m-%d %H:%M'),
            "exit_price":  round(exit_price, 5),
            "exit_reason": exit_reason,
            "pnl_pips":    pnl_pips,
            "pnl_usd":     round(pnl_usd, 2),
            "balance":     balance,
            "mae":         adv,
            "mfe":         fav,
            "win":         pnl_pips > 0,
        })

    return trades


# ══════════════════════════════════════════════════════════════════
#   UNICORN-STYLE DISPLAY
# ══════════════════════════════════════════════════════════════════

def trades_table(all_trades: list[dict]) -> Table:
    """
    Combined trade log across all symbols — matches Unicorn UI style:
    compact, monospace feel, color-coded outcome, no borders between rows.
    """
    t = Table(
        box=box.SIMPLE_HEAVY, header_style="bold dim",
        border_style="dim", show_edge=True, expand=True,
        padding=(0, 1),
    )
    t.add_column("Time",      style="dim",    width=17)
    t.add_column("Pair",      justify="left", width=8)
    t.add_column("Type",      justify="center", width=6)
    t.add_column("Entry",     justify="right", width=10)
    t.add_column("SL",        justify="right", width=10)
    t.add_column("TP",        justify="right", width=10)
    t.add_column("Exit",      justify="right", width=10)
    t.add_column("Reason",    justify="left",  width=14)
    t.add_column("PnL p",     justify="right", width=7)
    t.add_column("MAE",       justify="right", width=5)
    t.add_column("MFE",       justify="right", width=5)
    t.add_column("Outcome",   justify="center", width=7)
    t.add_column("Balance",   justify="right", width=10)

    for tr in sorted(all_trades, key=lambda x: x['time_utc']):
        sc  = sym_color(tr['symbol'])
        dc  = "green" if tr['direction'] == "LONG" or tr['direction'] == "BULLISH" else "red"
        dir_label = "LONG" if tr['direction'] == "BULLISH" else "SHORT"
        oc  = "green" if tr['win'] else "red"
        out = "[green]WIN[/]" if tr['win'] else "[red]LOSS[/]"
        ps  = "+" if tr['pnl_pips'] > 0 else ""
        pc  = "green" if tr['pnl_pips'] > 0 else "red"
        t.add_row(
            tr['time_ny'],
            f"[{sc}]{tr['symbol']}[/]",
            f"[{dc}]{dir_label}[/]",
            f"{tr['entry']:.5f}",
            f"[red]{tr['sl']:.5f}[/]",
            f"[green]{tr['tp']:.5f}[/]",
            f"{tr['exit_price']:.5f}",
            f"[dim]{tr['exit_reason'][:14]}[/]",
            f"[{pc}]{ps}{tr['pnl_pips']:.1f}[/]",
            f"[dim]{tr['mae']:.1f}[/]",
            f"[dim]{tr['mfe']:.1f}[/]",
            out,
            f"[bold]${tr['balance']:,.2f}[/]",
        )
    return t


def per_symbol_report(all_trades: list[dict], days: int) -> Table:
    """
    Per-symbol performance table — identical format to Unicorn's report.
    """
    by_sym: dict[str, list] = {}
    for tr in all_trades:
        by_sym.setdefault(tr['symbol'], []).append(tr)

    t = Table(
        box=box.SIMPLE_HEAVY, header_style="bold dim",
        border_style="dim", show_edge=True, expand=True, padding=(0, 1),
    )
    t.add_column("Pair",          style="bold", width=10)
    t.add_column("Sessions",      justify="center", width=9)
    t.add_column("Wins",          justify="center", width=6)
    t.add_column("Losses",        justify="center", width=7)
    t.add_column("Win Rate",      justify="center", width=9)
    t.add_column("Total P&L",     justify="right",  width=12)
    t.add_column("Avg MAE",       justify="right",  width=8)
    t.add_column("Avg MFE",       justify="right",  width=8)
    t.add_column("Final Balance", justify="right",  width=14)
    t.add_column("Profit Factor", justify="center", width=13)

    total_combined = 0.0
    for sym in SYMBOLS:
        trades = by_sym.get(sym, [])
        sc = sym_color(sym)
        if not trades:
            t.add_row(f"[{sc}]{sym}[/]", "0", "—", "—", "—", "—", "—", "—", "—", "—")
            continue
        wins   = [tr for tr in trades if tr['win']]
        losses = [tr for tr in trades if not tr['win']]
        tot    = len(trades)
        wr     = len(wins) / tot * 100
        pnl    = sum(tr['pnl_pips'] for tr in trades)
        bal    = trades[-1]['balance']
        gw     = sum(tr['pnl_pips'] for tr in wins)
        gl     = abs(sum(tr['pnl_pips'] for tr in losses))
        pf     = gw / gl if gl > 0 else float('inf')
        am     = sum(tr['mae'] for tr in trades) / tot
        af     = sum(tr['mfe'] for tr in trades) / tot
        total_combined += pnl
        wc  = "green" if wr >= 50 else "red"
        pc  = "green" if pnl >= 0 else "red"
        ps  = "+" if pnl >= 0 else ""
        t.add_row(
            f"[{sc}]{sym}[/]",
            str(tot),
            f"[green]{len(wins)}[/]",
            f"[red]{len(losses)}[/]",
            f"[{wc}]{wr:.1f}%[/]",
            f"[{pc}]{ps}{pnl:.1f}p[/]",
            f"[dim]{am:.1f}p[/]",
            f"[dim]{af:.1f}p[/]",
            f"[bold]${bal:,.2f}[/]",
            f"[yellow]{pf:.2f}[/]",
        )

    return t, total_combined


def render_full_report(all_trades: list[dict], days: int):
    """
    Full Unicorn-style final output:
    1. Combined trade log (all symbols)
    2. Per-symbol performance table
    3. Combined P&L footer
    """
    total = len(all_trades)
    wins  = sum(1 for t in all_trades if t['win'])

    # ── Trade log ──────────────────────────────────────────────
    console.print(Rule(
        f"[bold white]ICT OTE — All Trades ({total} total)[/]"
    ))
    console.print(trades_table(all_trades))

    # ── Per-symbol report ─────────────────────────────────────
    console.print(Rule("[bold]ICT OTE — Performance Report[/]"))
    sym_table, combined_pnl = per_symbol_report(all_trades, days)
    console.print(sym_table)

    # ── Footer ────────────────────────────────────────────────
    wr  = wins / total * 100 if total else 0
    pc  = "green" if combined_pnl >= 0 else "red"
    ps  = "+" if combined_pnl >= 0 else ""
    console.print(Panel(
        f"[dim]Period: {days} days   "
        f"Symbols: {len(SYMBOLS)}   "
        f"Total Trades: {total}   "
        f"Win Rate: [{'green' if wr>=50 else 'red'}]{wr:.1f}%[/]   "
        f"Combined P&L:[/]  [bold {pc}]{ps}{combined_pnl:.1f} pips[/]",
        border_style=pc, padding=(0, 3)
    ))


# ══════════════════════════════════════════════════════════════════
#   SYMBOL SELECTOR (interactive checklist)
# ══════════════════════════════════════════════════════════════════

def ask_symbols() -> list[str]:
    """
    Present all SYMBOLS in an indexed list and let the user pick
    which ones to backtest. Default = all.
    """
    console.print(Panel(
        "[bold]Symbol Selection[/]\n\n"
        + "\n".join(
            f"  [{sym_color(s)}]{i+1:2d}[/] → [{sym_color(s)}]{s}[/]"
            for i, s in enumerate(SYMBOLS)
        )
        + "\n\n[dim]Enter numbers separated by commas, e.g. 1,3,5[/]"
          "\n[dim]Press Enter (blank) to select ALL symbols[/]",
        border_style="cyan", title="[bold]Symbols[/]", padding=(1, 3)
    ))
    raw = Prompt.ask("[bold cyan]Your selection[/]", default="").strip()
    if not raw:
        console.print(f"[dim]→ All {len(SYMBOLS)} symbols selected[/]")
        return list(SYMBOLS)
    chosen = []
    for part in raw.split(","):
        part = part.strip()
        if part.isdigit():
            idx = int(part) - 1
            if 0 <= idx < len(SYMBOLS):
                chosen.append(SYMBOLS[idx])
        elif part.upper() in SYMBOLS:
            chosen.append(part.upper())
    if not chosen:
        console.print("[yellow]Invalid input — selecting all symbols.[/]")
        return list(SYMBOLS)
    return chosen


def ask_period() -> int:
    console.print(Panel(
        "[bold]Backtest Period[/]\n\n"
        "  [cyan]1[/] →  1 week     [dim](7 days)[/]\n"
        "  [cyan]2[/] →  2 weeks    [dim](14 days)[/]\n"
        "  [cyan]3[/] →  1 month    [dim](30 days)[/]\n"
        "  [cyan]4[/] →  3 months   [dim](90 days)[/]\n"
        "  [cyan]5[/] →  6 months   [dim](180 days)[/]\n"
        "  [cyan]6[/] →  1 year     [dim](365 days)[/]\n"
        "  [cyan]7[/] →  2 years    [dim](730 days)[/]\n"
        "  [cyan]8[/] →  Custom days\n"
        "  [cyan]9[/] →  Custom months",
        border_style="cyan", title="[bold]Period[/]", padding=(1, 3)
    ))
    c = Prompt.ask("[bold cyan]Enter choice[/]", choices=[str(x) for x in range(1, 10)])
    m = {"1":7,"2":14,"3":30,"4":90,"5":180,"6":365,"7":730}
    if c in m: return m[c]
    if c == "8":
        return max(1, int(Prompt.ask("[cyan]Days[/]")))
    return max(1, int(Prompt.ask("[cyan]Months[/]"))) * 30


# ══════════════════════════════════════════════════════════════════
#   LIVE / PAPER TRADING
# ══════════════════════════════════════════════════════════════════

def calc_lot(symbol: str, sl_pips: float, balance: float, risk: float = 0.01) -> float:
    info = mt5.symbol_info(symbol)
    if info is None: return 0.01
    pip = get_pip_size(symbol)
    pv  = info.trade_tick_value * (pip / info.trade_tick_size)
    if pv <= 0 or sl_pips <= 0: return 0.01
    lot = (balance * risk) / (sl_pips * pv)
    return round(max(info.volume_min, min(lot, info.volume_max)), 2)


def place_order(symbol: str, direction: str,
                entry: float, sl: float, tp: float):
    info = mt5.symbol_info(symbol)
    if info is None: return None
    if not info.visible: mt5.symbol_select(symbol, True)
    tick    = mt5.symbol_info_tick(symbol)
    pip     = get_pip_size(symbol)
    sl_pips = abs(entry - sl) / pip
    lot     = calc_lot(symbol, sl_pips, mt5.account_info().balance)
    otype   = mt5.ORDER_TYPE_BUY  if direction == "BULLISH" else mt5.ORDER_TYPE_SELL
    price   = tick.ask            if direction == "BULLISH" else tick.bid
    req     = dict(
        action=mt5.TRADE_ACTION_DEAL, symbol=symbol, volume=lot,
        type=otype, price=price, sl=sl, tp=tp,
        deviation=20, magic=20240401, comment="ICT OTE v3",
        type_time=mt5.ORDER_TIME_GTC, type_filling=mt5.ORDER_FILLING_IOC,
    )
    res = mt5.order_send(req)
    if res.retcode == mt5.TRADE_RETCODE_DONE:
        return {"ticket": res.order, "volume": res.volume, "price": res.price}
    console.print(f"[red]Order failed: {res.retcode} — {res.comment}[/]")
    return None


def run_live(symbols: list[str], live: bool = False):
    mode = "[bold red]LIVE TRADING[/]" if live else "[bold yellow]Paper Trading[/]"
    kz_str = "  ".join(
        f"[cyan]{n}[/] [dim]{s//60:02d}:{s%60:02d}–{e//60:02d}:{e%60:02d} NY[/]"
        for n, (s, e) in KILL_ZONES.items()
    )
    console.print(Panel(
        f"{mode}  [bold]ICT OTE Bot v3[/]\n"
        f"[dim]Symbols: [/]{' '.join(f'[{sym_color(s)}]{s}[/]' for s in symbols)}\n"
        f"[dim]Kill Zones: [/]{kz_str}\n"
        f"[dim]Ctrl+C to stop[/]",
        border_style="red" if live else "yellow", title="Forward Test"
    ))
    if live:
        console.print(Panel(
            "[bold red]⚠ WARNING[/] — Real orders will be placed on your account.",
            border_style="red"
        ))
        if not Confirm.ask("Confirm live trading?", default=False):
            console.print("[yellow]Cancelled.[/]"); return

    fired:      dict[str, bool]         = {}
    bias_cache: dict[str, dict]         = {}   # sym → {date: (bias, reason)}
    last_candle: dict[str, object]      = {s: None for s in symbols}

    while True:
        try:
            now = datetime.now(timezone.utc)
            kz  = get_kill_zone(now)
            if kz is None:
                ny = utc_to_ny(now)
                console.print(
                    f"[dim]{now.strftime('%H:%M:%S')} UTC  NY: {ny.strftime('%H:%M')} — "
                    f"Outside kill zones — sleeping 60s[/]"
                )
                time.sleep(60); continue

            console.print(Rule(f"[dim]{now.strftime('%Y-%m-%d %H:%M:%S')} UTC — {kz}[/]"))

            for sym in symbols:
                sc  = sym_color(sym)
                pip = get_pip_size(sym)

                # Fetch data
                m15r = mt5.copy_rates_from_pos(sym, mt5.TIMEFRAME_M15, 0, 120)
                m5r  = mt5.copy_rates_from_pos(sym, mt5.TIMEFRAME_M5,  0, 300)
                d1r  = mt5.copy_rates_from_pos(sym, mt5.TIMEFRAME_D1,  0, 30)
                if m15r is None or m5r is None or d1r is None: continue

                def to_df(r):
                    df = pd.DataFrame(r)
                    df['time'] = pd.to_datetime(df['time'], unit='s', utc=True)
                    df.set_index('time', inplace=True)
                    return df[['open','high','low','close','tick_volume']]

                m15 = detect_swings(to_df(m15r), SWING_LOOKBACK)
                m5  = to_df(m5r)
                d1  = to_df(d1r)

                lc_time = m15.index[-2]
                lc      = m15.iloc[-2]
                if lc_time == last_candle[sym]: continue
                last_candle[sym] = lc_time

                ny_date  = utc_to_ny(lc_time).strftime('%Y-%m-%d')
                kz_key   = f"{sym}_{ny_date}_{kz}"
                if fired.get(kz_key):
                    console.print(f"  [{sc}]{sym:8s}[/] [dim]Already fired[/]"); continue

                # Bias
                cache_key = f"{sym}_{ny_date}"
                if cache_key not in bias_cache:
                    tick = mt5.symbol_info_tick(sym)
                    price = tick.bid if tick else float(lc['close'])
                    bias_cache[cache_key] = get_daily_bias(d1, price)
                bias, reason = bias_cache[cache_key]

                bc = "green" if bias == "BULLISH" else "red"
                dir_lbl = "LONG" if bias == "BULLISH" else "SHORT"

                res = find_swing_pair(m15, len(m15) - 2, bias, pip, 60)
                if res is None:
                    console.print(f"  [{sc}]{sym:8s}[/] [{bc}]{dir_lbl}[/] [dim]No swing pair[/]")
                    continue

                sh_p, sl_p, _, _ = res
                fibs  = calc_fib(sh_p, sl_p, bias, pip)
                entry = fibs["fib_62"]
                slv   = fibs["sl"]
                tp    = fibs["tp"]

                if bias == "BEARISH":
                    touched = lc['high'] >= entry and entry <= fibs["fib_100"]
                else:
                    touched = lc['low'] <= entry and entry >= fibs["fib_100"]

                if not touched:
                    tick = mt5.symbol_info_tick(sym)
                    pr   = tick.bid if tick else float(lc['close'])
                    console.print(
                        f"  [{sc}]{sym:8s}[/] [{bc}]{dir_lbl}[/]  "
                        f"[white]{pr:.5f}[/]  [dim]OTE @ {entry:.5f}[/]"
                    )
                    continue

                fired[kz_key] = True
                console.print(Panel(
                    f"[bold {bc}]{dir_lbl} — {sym}[/]\n\n"
                    f"  [dim]Kill Zone :[/]  [cyan]{kz}[/]\n"
                    f"  [dim]Entry 62% :[/]  [white]{entry:.5f}[/]\n"
                    f"  [dim]Stop Loss :[/]  [red]{slv:.5f}[/]\n"
                    f"  [dim]Take Profit:[/] [green]{tp:.5f}[/]\n"
                    f"  [dim]Bias      :[/]  [dim]{reason[:50]}[/]",
                    border_style=bc,
                    title=f"[{sc}]★ OTE SIGNAL — {sym}[/]", width=52
                ))
                if live:
                    r = place_order(sym, bias, entry, slv, tp)
                    if r:
                        console.print(Panel(
                            f"[bold green]✓ Order Placed[/]\n"
                            f"  Ticket: {r['ticket']}   Vol: {r['volume']}   Price: {r['price']}",
                            border_style="green", title=f"MT5 — {sym}"
                        ))
                else:
                    console.print(f"  [dim](Paper mode — no order sent)[/]")

            time.sleep(60)

        except KeyboardInterrupt:
            console.print(Rule("[bold red]Session Stopped[/]")); break


# ══════════════════════════════════════════════════════════════════
#   BANNER & MAIN
# ══════════════════════════════════════════════════════════════════

def banner():
    lines = "\n".join(
        f"  [{sym_color(s)}]{s}[/]" for s in SYMBOLS
    )
    console.print(Panel(
        Align.center(
            "[bold cyan]ICT Optimal Trade Entry  ·  OTE Bot  v3.0[/bold cyan]\n"
            "[dim]Multi-Symbol · Auto Daily Bias · FVG/OB/MSS Detection[/dim]\n"
            "[dim]M15 Swing Detection · M5 Execution · MAE / MFE Tracking[/dim]\n\n"
            "[dim]Loaded symbols:[/]\n" + lines
        ),
        border_style="cyan", padding=(1, 6), title="[dim]ICT OTE[/]"
    ))


def main():
    banner()

    if not connect_mt5():
        sys.exit(1)

    # ── Mode ────────────────────────────────────────────────────
    console.print(Panel(
        "[bold]Select Mode[/]\n\n"
        "  [cyan]1[/] → Backtest       [dim](multi-symbol historical simulation)[/]\n"
        "  [cyan]2[/] → Paper Trading  [dim](live signals — no real orders)[/]\n"
        "  [cyan]3[/] → Live Trading   [dim](real orders on MT5)[/]",
        border_style="cyan", title="[bold]Mode[/]", padding=(1, 3)
    ))
    mode = Prompt.ask("[bold cyan]Enter choice[/]", choices=["1", "2", "3"])

    # ── Symbol selection ─────────────────────────────────────
    selected = ask_symbols()

    # ══ BACKTEST ════════════════════════════════════════════════
    if mode == "1":
        days = ask_period()

        console.print(f"\n[bold cyan]Running ICT OTE Backtest — {days} days — "
                      f"{len(selected)} symbol(s)[/]\n")

        all_trades: list[dict] = []

        for sym in selected:
            sc       = sym_color(sym)
            m15_bars = int(days * 96  * 1.5)
            m5_bars  = int(days * 288 * 1.5)
            d1_bars  = days + 60

            with console.status(
                f"  [{sc}]{sym:8s}[/] fetching & scanning...", spinner="dots"
            ):
                try:
                    d1_df  = fetch_ohlcv(sym, mt5.TIMEFRAME_D1,  d1_bars)
                    m15_df = fetch_ohlcv(sym, mt5.TIMEFRAME_M15, m15_bars)
                    m5_df  = fetch_ohlcv(sym, mt5.TIMEFRAME_M5,  m5_bars)
                except RuntimeError as e:
                    console.print(f"  [{sc}]{sym:8s}[/] [red]Error: {e}[/]")
                    continue

            cutoff = pd.Timestamp.now(tz='UTC') - pd.Timedelta(days=days)
            m15_df = m15_df[m15_df.index >= cutoff]
            m5_df  = m5_df[m5_df.index  >= cutoff]
            d1_df  = d1_df[d1_df.index  >= cutoff]

            with console.status(
                f"  [{sc}]{sym:8s}[/] backtesting {len(m15_df):,} M15 candles...",
                spinner="dots"
            ):
                trades = backtest_symbol(sym, m15_df, m5_df, d1_df)

            all_trades.extend(trades)
            wc = "green" if sum(1 for t in trades if t['win']) >= len(trades)/2 else "red"
            console.print(
                f"  [{sc}]{sym:8s}[/] "
                f"[dim]{len(m15_df):,} candles[/]  →  "
                f"[yellow]{len(trades)} trades[/]  "
                f"[{wc}]{sum(t['pnl_pips'] for t in trades):+.1f} pips[/]"
            )

        if not all_trades:
            console.print(Panel(
                "[yellow]No trades triggered. Try a longer period or different symbols.[/]",
                border_style="yellow"
            ))
            mt5.shutdown(); return

        render_full_report(all_trades, days)

        # Save CSV
       

    # ══ PAPER / LIVE ════════════════════════════════════════════
    else:
        run_live(selected, live=(mode == "3"))

    mt5.shutdown()
    console.print(Rule("[dim]Session Ended[/]"))


if __name__ == "__main__":
    main()