"""
╔══════════════════════════════════════════════════════════════════════════════╗
║         ICT JUDAS SWING — BACKTEST RUNNER + RICH REPORTING                 ║
║         Run: python run_backtest.py                                         ║
╚══════════════════════════════════════════════════════════════════════════════╝
"""

import sys
import os
import argparse
import pandas as pd
import numpy as np
from pathlib import Path
from datetime import datetime

# ── Rich UI ──────────────────────────────────────────────────────────────────
from rich.console import Console
from rich.table   import Table
from rich.panel   import Panel
from rich.rule    import Rule
from rich         import box
from rich.prompt  import Prompt
from rich.columns import Columns

console = Console()

# ── Local ─────────────────────────────────────────────────────────────────────
from backtest_engine import (
    JudasBacktester, BacktestConfig,
    generate_synthetic_data,
    load_mt5_csv, load_databento_csv, load_vectorbt_feather,
)


# ─────────────────────────────────────────────────────────────────────────────
# OPTIONAL CHART OUTPUT  (matplotlib — graceful fallback)
# ─────────────────────────────────────────────────────────────────────────────

def save_charts(report: dict, out_dir: Path, symbol: str):
    try:
        import matplotlib
        matplotlib.use("Agg")
        import matplotlib.pyplot as plt
        import matplotlib.gridspec as gridspec

        ec  = report["_equity_curve"]
        mp  = report["_monthly_pnl"]
        tdf = report["_trades_df"]

        fig = plt.figure(figsize=(18, 12), facecolor="#0d1117")
        fig.suptitle(f"ICT Judas Swing — {symbol} Backtest Report",
                     color="#c9d1d9", fontsize=16, fontweight="bold", y=0.98)

        gs = gridspec.GridSpec(3, 3, figure=fig, hspace=0.45, wspace=0.35,
                               left=0.06, right=0.97, top=0.93, bottom=0.06)

        style = {
            "facecolor": "#161b22", "edgecolor": "#30363d",
            "axes_fc":   "#0d1117", "text":      "#c9d1d9",
            "green":     "#3fb950", "red":       "#f85149",
            "blue":      "#388bfd", "yellow":    "#e3b341",
            "grid":      "#21262d",
        }

        def ax_style(ax, title=""):
            ax.set_facecolor(style["axes_fc"])
            ax.tick_params(colors=style["text"], labelsize=8)
            ax.spines[:].set_color(style["grid"])
            ax.grid(True, color=style["grid"], alpha=0.6, linewidth=0.5)
            if title:
                ax.set_title(title, color=style["text"], fontsize=9, pad=6)

        # ── 1. Equity Curve ─────────────────────────────────────────────────
        ax1 = fig.add_subplot(gs[0, :])
        ax_style(ax1, "📈 Equity Curve")
        ec_values = ec.values
        dd = pd.Series(ec_values) / pd.Series(ec_values).cummax() - 1
        ax1.fill_between(range(len(ec)), ec_values, alpha=0.15, color=style["blue"])
        ax1.plot(ec_values, color=style["blue"], linewidth=1.5)
        ax1b = ax1.twinx()
        ax1b.fill_between(range(len(dd)), dd.values * 100, 0, alpha=0.25, color=style["red"])
        ax1b.tick_params(colors=style["red"], labelsize=7)
        ax1b.set_ylabel("Drawdown %", color=style["red"], fontsize=7)
        ax1b.spines[:].set_color(style["grid"])

        # ── 2. Monthly P&L ───────────────────────────────────────────────────
        ax2 = fig.add_subplot(gs[1, 0])
        ax_style(ax2, "📅 Monthly P&L")
        colors = [style["green"] if v >= 0 else style["red"] for v in mp.values]
        ax2.bar(range(len(mp)), mp.values, color=colors, width=0.7, alpha=0.85)
        ax2.set_xticks(range(len(mp)))
        ax2.set_xticklabels([str(p) for p in mp.index], rotation=45, ha="right",
                            fontsize=6, color=style["text"])
        ax2.axhline(0, color=style["grid"], linewidth=0.8)

        # ── 3. Win/Loss Distribution ─────────────────────────────────────────
        ax3 = fig.add_subplot(gs[1, 1])
        ax_style(ax3, "🏆 Outcome Distribution")
        wins = len(tdf[tdf["outcome"] == "WIN"])
        loss = len(tdf[tdf["outcome"] == "LOSS"])
        opn  = len(tdf[tdf["outcome"] == "OPEN"])
        ax3.pie([wins, loss, opn],
                labels=[f"WIN\n{wins}", f"LOSS\n{loss}", f"OPEN\n{opn}"],
                colors=[style["green"], style["red"], style["yellow"]],
                autopct="%1.0f%%", startangle=90,
                textprops={"color": style["text"], "fontsize": 8})

        # ── 4. P&L Distribution ──────────────────────────────────────────────
        ax4 = fig.add_subplot(gs[1, 2])
        ax_style(ax4, "📊 Net P&L Distribution")
        win_pnls  = tdf[tdf["outcome"]=="WIN"]["net_pnl"].values
        loss_pnls = tdf[tdf["outcome"]=="LOSS"]["net_pnl"].values
        bins = 25
        if len(win_pnls) > 0:
            ax4.hist(win_pnls,  bins=bins, color=style["green"], alpha=0.7, label="Wins")
        if len(loss_pnls) > 0:
            ax4.hist(loss_pnls, bins=bins, color=style["red"],   alpha=0.7, label="Losses")
        ax4.axvline(0, color=style["text"], linewidth=0.8)
        ax4.legend(fontsize=7, labelcolor=style["text"],
                   facecolor=style["axes_fc"], edgecolor=style["grid"])

        # ── 5. MAE vs MFE Scatter ────────────────────────────────────────────
        ax5 = fig.add_subplot(gs[2, 0])
        ax_style(ax5, "🎯 MAE vs MFE (pips)")
        c_map = tdf["outcome"].map({"WIN": style["green"], "LOSS": style["red"],
                                    "OPEN": style["yellow"]})
        ax5.scatter(tdf["mae_pips"], tdf["mfe_pips"],
                    c=c_map, alpha=0.7, s=18, edgecolors="none")
        ax5.set_xlabel("MAE (pips)", color=style["text"], fontsize=7)
        ax5.set_ylabel("MFE (pips)", color=style["text"], fontsize=7)

        # ── 6. LONG vs SHORT Win Rate ─────────────────────────────────────────
        ax6 = fig.add_subplot(gs[2, 1])
        ax_style(ax6, "📐 Direction Win Rate")
        directions = ["LONG", "SHORT"]
        wrs = []
        for d in directions:
            sub = tdf[tdf["direction"] == d]
            wr = len(sub[sub["outcome"]=="WIN"]) / len(sub) * 100 if len(sub) > 0 else 0
            wrs.append(wr)
        ax6.bar(directions, wrs,
                color=[style["green"] if w >= 50 else style["red"] for w in wrs],
                width=0.45, alpha=0.85)
        ax6.set_ylim(0, 100)
        ax6.axhline(50, color=style["yellow"], linestyle="--", linewidth=0.8)
        for i, (d, w) in enumerate(zip(directions, wrs)):
            ax6.text(i, w + 1, f"{w:.1f}%", ha="center", color=style["text"], fontsize=8)

        # ── 7. Bars Held Histogram ────────────────────────────────────────────
        ax7 = fig.add_subplot(gs[2, 2])
        ax_style(ax7, "⏱ Bars Held per Trade")
        ax7.hist(tdf["bars_held"], bins=30, color=style["blue"], alpha=0.8)
        ax7.set_xlabel("Bars", color=style["text"], fontsize=7)

        chart_path = out_dir / f"{symbol}_backtest_report.png"
        fig.savefig(chart_path, dpi=150, bbox_inches="tight",
                    facecolor=fig.get_facecolor())
        plt.close(fig)
        return chart_path

    except ImportError:
        console.print("[yellow]matplotlib not installed — charts skipped.[/]")
        return None


# ─────────────────────────────────────────────────────────────────────────────
# RICH REPORT PRINTER
# ─────────────────────────────────────────────────────────────────────────────

def print_trades_table(trades_df: pd.DataFrame, symbol: str):
    if trades_df.empty:
        console.print(Panel("[yellow]No trades.[/]", border_style="yellow"))
        return

    console.print(Rule(f"[bold white]{symbol} — Trade Log ({len(trades_df)} trades)[/]"))
    tbl = Table(box=box.SIMPLE_HEAVY, header_style="bold cyan",
                border_style="dim", expand=True)

    cols = [
        ("Date",      "dim",     14),
        ("Dir",       "center",   6),
        ("Entry",     "right",   10),
        ("Fill",      "right",   10),
        ("SL",        "right",   10),
        ("TP",        "right",   10),
        ("Sweep p",   "center",   8),
        ("FVG p",     "center",   7),
        ("D1 Bias",   "center",   8),
        ("Outcome",   "center",   8),
        ("Net P&L",   "right",   10),
        ("Comm $",    "right",    8),
        ("Balance",   "right",   12),
        ("Bars",      "center",   6),
        ("MAE",       "center",   7),
        ("MFE",       "center",   7),
    ]
    for name, justify, width in cols:
        tbl.add_column(name, justify=justify, width=width)

    for _, t in trades_df.iterrows():
        dc  = "green"  if t["direction"] == "LONG"  else "red"
        oc  = "green"  if t["outcome"]   == "WIN"   else ("red" if t["outcome"] == "LOSS" else "yellow")
        pc  = "green"  if t["net_pnl"]   >= 0       else "red"
        prs = "+" if t["net_pnl"] >= 0 else ""
        bc  = {1: "green", -1: "red", 0: "dim"}.get(int(t["d1_bias"]), "dim")
        bn  = {1: "↑Bull", -1: "↓Bear", 0: "—"}.get(int(t["d1_bias"]), "—")

        tbl.add_row(
            str(t["session_date"]),
            f"[{dc}]{t['direction']}[/]",
            f"{t['entry_price']:.5f}",
            f"{t['fill_price']:.5f}",
            f"{t['stop_loss']:.5f}",
            f"{t['take_profit']:.5f}",
            f"{t['sweep_pips']}p",
            f"{t['fvg_pips']}p",
            f"[{bc}]{bn}[/]",
            f"[{oc}]{t['outcome']}[/]",
            f"[{pc}]{prs}${t['net_pnl']:.2f}[/]",
            f"${t['commission']:.2f}",
            f"[bold]${t['balance']:,.2f}[/]",
            str(int(t["bars_held"])),
            f"{t['mae_pips']}p",
            f"{t['mfe_pips']}p",
        )
    console.print(tbl)


def print_summary(report: dict, symbol: str, days: int):
    console.print(Rule(f"[bold]Performance Summary — {symbol}[/]"))

    # Left panel
    left = Table(box=box.SIMPLE, show_header=False, border_style="dim", padding=(0, 1))
    left.add_column("Metric", style="dim",      width=22)
    left.add_column("Value",  style="bold",     width=18)

    right = Table(box=box.SIMPLE, show_header=False, border_style="dim", padding=(0, 1))
    right.add_column("Metric", style="dim",     width=22)
    right.add_column("Value",  style="bold",    width=18)

    skip = {"_equity_curve", "_monthly_pnl", "_trades_df"}
    items = [(k, v) for k, v in report.items() if k not in skip]
    mid = len(items) // 2

    for i, (k, v) in enumerate(items):
        if k.startswith("──"):
            continue
        color = ""
        if "P&L" in k or "Balance" in k or "Return" in k or "Factor" in k:
            color = "green" if (isinstance(v, str) and not v.startswith("-")) else "red"
        row_val = f"[{color}]{v}[/]" if color else str(v)
        if i < mid:
            left.add_row(k, row_val)
        else:
            right.add_row(k, row_val)

    console.print(Columns([
        Panel(left,  title="[cyan]Overview & Trade Stats[/]",  border_style="cyan",   padding=(0,1)),
        Panel(right, title="[yellow]Risk & Direction Split[/]", border_style="yellow", padding=(0,1)),
    ]))


# ─────────────────────────────────────────────────────────────────────────────
# CSV EXPORTER
# ─────────────────────────────────────────────────────────────────────────────

def export_csv(trades_df: pd.DataFrame, out_dir: Path, symbol: str):
    fname = out_dir / f"{symbol}_trades_{datetime.now().strftime('%Y%m%d_%H%M%S')}.csv"
    trades_df.to_csv(fname, index=False)
    return fname


# ─────────────────────────────────────────────────────────────────────────────
# MULTI-SYMBOL RUNNER
# ─────────────────────────────────────────────────────────────────────────────

def run_multi(symbols: list, days: int, cfg_overrides: dict = {}):
    """Run backtest across multiple symbols using synthetic data."""
    all_reports = {}

    for sym in symbols:
        console.print(f"\n[bold cyan]▶ Running {sym} — {days} days...[/]")

        # Auto-detect pip size from symbol name
        pip = 0.0001
        if sym in ("XAUUSD", "GOLD"):   pip = 0.1
        elif "JPY" in sym:              pip = 0.01
        elif sym in ("US30", "US500", "USTEC", "NAS100", "SPX500"): pip = 0.1

        cfg = BacktestConfig(
            symbol          = sym,
            pip_size        = pip,
            initial_balance = cfg_overrides.get("initial_balance", 10_000),
            risk_per_trade  = cfg_overrides.get("risk_per_trade",  0.02),
            slippage_pips   = cfg_overrides.get("slippage_pips",   0.5),
            commission_pct  = cfg_overrides.get("commission_pct",  0.00004),
            spread_pips     = cfg_overrides.get("spread_pips",     1.0),
            use_d1_bias     = cfg_overrides.get("use_d1_bias",     True),
            rr_ratio        = cfg_overrides.get("rr_ratio",        2.0),
        )

        df = generate_synthetic_data(sym, days=days, seed=hash(sym) % 9999)
        bt = JudasBacktester(df, cfg)
        bt.run()
        report = bt.report()
        all_reports[sym] = (bt, report)

    # ── Combined summary table ───────────────────────────────────────────────
    console.print(Rule("\n[bold white]═══ COMBINED RESULTS ═══[/]"))
    stbl = Table(box=box.SIMPLE_HEAVY, header_style="bold cyan",
                 border_style="cyan", expand=True)
    for col, jus, w in [
        ("Symbol","left",9), ("Trades","center",8), ("Wins","center",6),
        ("Losses","center",7), ("Win Rate","center",10), ("P&L","right",12),
        ("Max DD","center",9), ("Profit F","center",10), ("Return %","right",10),
    ]:
        stbl.add_column(col, justify=jus, width=w)

    total_pnl = 0.0
    for sym, (bt, rpt) in all_reports.items():
        if "error" in rpt:
            stbl.add_row(sym, "—","—","—","—","—","—","—","—")
            continue
        wr  = rpt["Win Rate"]
        pnl = rpt["Net P&L"]
        dd  = rpt["Max Drawdown"]
        pf  = rpt["Profit Factor"]
        ret = rpt["Return %"]
        n   = rpt["Total Trades"]
        nw  = rpt["Wins"]
        nl  = rpt["Losses"]
        pc  = "green" if "$" in pnl and "-" not in pnl else "red"
        wc  = "green" if float(wr.replace("%","")) >= 50 else "red"
        stbl.add_row(
            f"[white]{sym}[/]", str(n), f"[green]{nw}[/]", f"[red]{nl}[/]",
            f"[{wc}]{wr}[/]", f"[{pc}]{pnl}[/]", dd, pf, ret,
        )

    console.print(stbl)
    return all_reports


# ─────────────────────────────────────────────────────────────────────────────
# CLI ENTRY POINT
# ─────────────────────────────────────────────────────────────────────────────

def main():
    parser = argparse.ArgumentParser(description="ICT Judas Swing Backtester")
    parser.add_argument("--data",    type=str, default=None,         help="Path to CSV / feather data file")
    parser.add_argument("--format",  type=str, default="synthetic",  help="mt5 | databento | vectorbt | synthetic")
    parser.add_argument("--symbol",  type=str, default="EURUSD",     help="Symbol name")
    parser.add_argument("--days",    type=int, default=1000,          help="Lookback days (for synthetic data)")
    parser.add_argument("--balance", type=float, default=10_000,     help="Initial balance")
    parser.add_argument("--risk",    type=float, default=0.02,       help="Risk per trade (0.02 = 2%%)")
    parser.add_argument("--rr",      type=float, default=2.0,        help="Risk:Reward ratio")
    parser.add_argument("--slip",    type=float, default=0.5,        help="Slippage in pips")
    parser.add_argument("--spread",  type=float, default=1.0,        help="Spread in pips")
    parser.add_argument("--no-bias", action="store_true",            help="Disable D1 bias filter")
    parser.add_argument("--multi",   action="store_true",            help="Run across all default symbols")
    parser.add_argument("--export",  action="store_true",            help="Export trades to CSV")
    parser.add_argument("--charts",  action="store_true",            help="Save performance charts")
    parser.add_argument("--out",     type=str, default="./output",   help="Output directory")
    args = parser.parse_args()

    out_dir = Path(args.out)
    out_dir.mkdir(parents=True, exist_ok=True)

    console.print(Panel(
        "[bold cyan]ICT JUDAS SWING — PROFESSIONAL BACKTESTER[/]\n"
        "[dim]Slippage · Commissions · D1 Bias Filter · MAE/MFE Analytics[/]",
        border_style="cyan", padding=(0, 4)
    ))

    # ── Multi-symbol shortcut ───────────────────────────────────────────────
    if args.multi:
        SYMBOLS = ["EURUSD","GBPUSD","USDJPY","GBPJPY","EURJPY","AUDUSD","XAUUSD","US30","USTEC"]
        run_multi(SYMBOLS, args.days, {
            "initial_balance": args.balance,
            "risk_per_trade":  args.risk,
            "rr_ratio":        args.rr,
            "slippage_pips":   args.slip,
            "spread_pips":     args.spread,
            "use_d1_bias":     not args.no_bias,
        })
        return

    # ── Single-symbol run ───────────────────────────────────────────────────
    pip = 0.0001
    if args.symbol in ("XAUUSD","GOLD"):          pip = 0.1
    elif "JPY" in args.symbol:                    pip = 0.01
    elif args.symbol in ("US30","US500","USTEC"):  pip = 0.1

    cfg = BacktestConfig(
        symbol          = args.symbol,
        pip_size        = pip,
        initial_balance = args.balance,
        risk_per_trade  = args.risk,
        rr_ratio        = args.rr,
        slippage_pips   = args.slip,
        spread_pips     = args.spread,
        commission_pct  = 0.00004,
        use_d1_bias     = not args.no_bias,
    )

    # ── Load data ────────────────────────────────────────────────────────────
    with console.status(f"[cyan]Loading data ({args.format})...[/]", spinner="dots"):
        if args.format == "mt5" and args.data:
            df = load_mt5_csv(args.data)
        elif args.format == "databento" and args.data:
            df = load_databento_csv(args.data)
        elif args.format == "vectorbt" and args.data:
            df = load_vectorbt_feather(args.data)
        else:
            console.print(f"[yellow]Using synthetic data ({args.days} days)...[/]")
            df = generate_synthetic_data(args.symbol, days=args.days, seed=42)

    console.print(f"[dim]Loaded {len(df):,} M5 bars | {df.index[0].date()} → {df.index[-1].date()}[/]")

    # ── Run ──────────────────────────────────────────────────────────────────
    with console.status("[cyan]Running Judas Swing analysis...[/]", spinner="dots"):
        bt = JudasBacktester(df, cfg)
        trades = bt.run()

    console.print(f"[green]✓ {len(trades)} trades found.[/]\n")

    if not trades:
        console.print(Panel("[yellow]No setups triggered in this dataset.[/]", border_style="yellow"))
        return

    report = bt.report()
    tdf    = report["_trades_df"]

    print_trades_table(tdf, args.symbol)
    print_summary(report, args.symbol, args.days)

    if args.export:
        csv_path = export_csv(tdf, out_dir, args.symbol)
        console.print(f"\n[green]✓ Trades exported → {csv_path}[/]")

    if args.charts:
        chart_path = save_charts(report, out_dir, args.symbol)
        if chart_path:
            console.print(f"[green]✓ Charts saved → {chart_path}[/]")

    console.print(Rule("[dim]Done[/]"))


if __name__ == "__main__":
    main()