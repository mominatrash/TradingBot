"""
╔══════════════════════════════════════════════════════════════════════════════╗
║         ICT JUDAS SWING — PROFESSIONAL BACKTESTING ENGINE                  ║
║         Compatible with VectorBT PRO | Databento | MT5 CSV data            ║
║         Features: Slippage · Commissions · D1 Bias Filter · Analytics      ║
╚══════════════════════════════════════════════════════════════════════════════╝
"""

import pandas as pd
import numpy as np
from datetime import datetime, timezone, timedelta
from dataclasses import dataclass, field
from typing import Optional, List, Dict, Tuple
import warnings
warnings.filterwarnings("ignore")

# ─────────────────────────────────────────────────────────────────────────────
# DATA LOADERS  (MT5 CSV  |  Databento  |  VectorBT PRO)
# ─────────────────────────────────────────────────────────────────────────────

def load_mt5_csv(path: str) -> pd.DataFrame:
    """
    Load an MT5-exported CSV (Date, Time, Open, High, Low, Close, Volume).
    Returns a UTC-indexed OHLCV DataFrame.
    """
    df = pd.read_csv(path, sep="\t" if "\t" in open(path).readline() else ",")
    df.columns = [c.strip().lower().replace("<","").replace(">","") for c in df.columns]
    if "date" in df.columns and "time" in df.columns:
        df["datetime"] = pd.to_datetime(df["date"] + " " + df["time"])
    elif "datetime" in df.columns:
        df["datetime"] = pd.to_datetime(df["datetime"])
    else:
        raise ValueError("Cannot parse datetime columns from CSV.")
    df = df.set_index("datetime")
    df.index = df.index.tz_localize("UTC", ambiguous="infer", nonexistent="shift_forward")
    df = df.rename(columns={"open":"Open","high":"High","low":"Low","close":"Close","vol":"Volume","volume":"Volume","tickvol":"TickVol"})
    return df[["Open","High","Low","Close","Volume"]].sort_index()


def load_databento_csv(path: str) -> pd.DataFrame:
    """
    Load a Databento OHLCV CSV.
    Expected columns: ts_event, open, high, low, close, volume
    """
    df = pd.read_csv(path, parse_dates=["ts_event"])
    df = df.rename(columns={"ts_event":"datetime","open":"Open","high":"High",
                             "low":"Low","close":"Close","volume":"Volume"})
    df["datetime"] = pd.to_datetime(df["datetime"], utc=True)
    df = df.set_index("datetime").sort_index()
    # Databento stores prices as fixed-point integers × 1e-9 for futures
    # Auto-detect and scale if needed
    if df["Close"].median() > 1_000_000:
        for col in ["Open","High","Low","Close"]:
            df[col] = df[col] / 1e9
    return df[["Open","High","Low","Close","Volume"]]


def load_vectorbt_feather(path: str) -> pd.DataFrame:
    """
    Load a feather file saved by VectorBT PRO's data API.
    """
    try:
        import pyarrow.feather as feather
        df = feather.read_feather(path)
    except ImportError:
        df = pd.read_feather(path)
    if not isinstance(df.index, pd.DatetimeIndex):
        df.index = pd.to_datetime(df.index, utc=True)
    elif df.index.tz is None:
        df.index = df.index.tz_localize("UTC")
    return df[["Open","High","Low","Close","Volume"]].sort_index()


def generate_synthetic_data(symbol: str = "EURUSD",
                            days: int = 365,
                            timeframe_minutes: int = 5,
                            seed: int = 42) -> pd.DataFrame:
    """
    Generates realistic synthetic OHLCV data for testing when no feed is available.
    Uses geometric Brownian motion + intraday volatility regime.
    """
    rng = np.random.default_rng(seed)
    n = days * 24 * 60 // timeframe_minutes
    is_gold = symbol in ("XAUUSD", "GOLD")

    start_price = 1900.0 if is_gold else 1.0850
    mu    = 0.0
    sigma = 0.0008 if is_gold else 0.00015
    dt    = timeframe_minutes / (252 * 24 * 60)

    prices = [start_price]
    for _ in range(n - 1):
        ret = mu * dt + sigma * np.sqrt(dt) * rng.standard_normal()
        prices.append(prices[-1] * np.exp(ret))

    prices = np.array(prices)
    hl_range = prices * (rng.uniform(0.0003, 0.0012, n) if not is_gold else rng.uniform(0.002, 0.008, n))
    opens  = prices * (1 + rng.uniform(-0.0002, 0.0002, n))
    highs  = np.maximum(opens, prices) + hl_range * rng.uniform(0.3, 0.7, n)
    lows   = np.minimum(opens, prices) - hl_range * rng.uniform(0.3, 0.7, n)
    closes = prices

    freq = f"{timeframe_minutes}min"
    idx = pd.date_range("2024-01-01 00:00", periods=n, freq=freq, tz="UTC")

    df = pd.DataFrame({"Open": opens, "High": highs, "Low": lows,
                       "Close": closes, "Volume": rng.integers(100, 5000, n)},
                      index=idx)
    return df


# ─────────────────────────────────────────────────────────────────────────────
# CONFIGURATION
# ─────────────────────────────────────────────────────────────────────────────

@dataclass
class BacktestConfig:
    # Capital & Risk
    initial_balance:  float = 10_000.0
    risk_per_trade:   float = 0.02          # 2 % per trade
    rr_ratio:         float = 2.0           # TP = RR × risk

    # Costs (realistic forex/CFD)
    slippage_pips:    float = 0.5           # half-pip spread slippage
    commission_pct:   float = 0.00004       # 0.004% per side (round-trip = 0.008%)
    spread_pips:      float = 1.0           # fixed spread

    # Strategy parameters
    min_sweep_pips:   float = 8.0
    min_fvg_pips:     float = 1.0
    sl_buffer_pips:   float = 5.0
    max_sl_pips:      float = 20.0
    fvg_retrace_bars: int   = 120           # max bars to wait for FVG retrace
    session_start_h:  int   = 0            # NY hour (00:00)
    session_end_h:    int   = 5            # NY hour (05:00)

    # D1 Bias filter
    use_d1_bias:      bool  = True
    d1_ema_fast:      int   = 20
    d1_ema_slow:      int   = 50
    d1_atr_period:    int   = 14

    # Symbol metadata
    symbol:           str   = "EURUSD"
    pip_size:         float = 0.0001        # auto-detected if 0


# ─────────────────────────────────────────────────────────────────────────────
# UTILITY HELPERS
# ─────────────────────────────────────────────────────────────────────────────

def detect_pip_size(price: float) -> float:
    if price > 1000:   return 0.1     # Gold
    if price > 100:    return 0.01    # JPY, indices
    return 0.0001                     # Forex majors


def to_ny(dt_utc: pd.Timestamp) -> pd.Timestamp:
    """Convert UTC timestamp to New York time (handles DST)."""
    return dt_utc.tz_convert("America/New_York")


def get_ny_session_id(dt_utc: pd.Timestamp) -> str:
    ny = to_ny(dt_utc)
    return ny.strftime("%Y-%m-%d")


def is_in_judas_window(dt_utc: pd.Timestamp, cfg: BacktestConfig) -> bool:
    ny = to_ny(dt_utc)
    minutes = ny.hour * 60 + ny.minute
    return cfg.session_start_h * 60 <= minutes < cfg.session_end_h * 60


# ─────────────────────────────────────────────────────────────────────────────
# D1 BIAS FILTER
# ─────────────────────────────────────────────────────────────────────────────

def compute_d1_bias(m5_df: pd.DataFrame, cfg: BacktestConfig) -> pd.Series:
    """
    Resamples M5 data to D1, computes EMAs, and returns a daily bias Series.
    bias =  1  → Bullish (only LONG signals allowed)
    bias = -1  → Bearish (only SHORT signals allowed)
    bias =  0  → Neutral / no filter override
    """
    d1 = m5_df["Close"].resample("1D").last().dropna()

    ema_fast = d1.ewm(span=cfg.d1_ema_fast, adjust=False).mean()
    ema_slow = d1.ewm(span=cfg.d1_ema_slow, adjust=False).mean()

    bias = pd.Series(0, index=d1.index, name="D1_Bias")
    bias[ema_fast > ema_slow] =  1   # Bullish
    bias[ema_fast < ema_slow] = -1   # Bearish

    # Forward-fill to M5 index (each day's bias covers that full day)
    bias_m5 = bias.reindex(m5_df.index, method="ffill")
    return bias_m5


def compute_d1_atr(m5_df: pd.DataFrame, cfg: BacktestConfig) -> pd.Series:
    """Daily ATR resampled to M5 — used for volatility-aware SL sizing."""
    d1_h = m5_df["High"].resample("1D").max()
    d1_l = m5_df["Low"].resample("1D").min()
    d1_c = m5_df["Close"].resample("1D").last()

    prev_c = d1_c.shift(1)
    tr = pd.concat([d1_h - d1_l,
                    (d1_h - prev_c).abs(),
                    (d1_l - prev_c).abs()], axis=1).max(axis=1)
    atr = tr.ewm(span=cfg.d1_atr_period, adjust=False).mean()
    return atr.reindex(m5_df.index, method="ffill")


# ─────────────────────────────────────────────────────────────────────────────
# SWING DETECTION
# ─────────────────────────────────────────────────────────────────────────────

def get_swings(candles: List[dict], lookback: int = 2) -> Tuple[list, list]:
    highs, lows = [], []
    n = len(candles)
    for i in range(lookback, n - lookback):
        h_neighbors = [candles[i-j]['High'] for j in range(1, lookback+1)] + \
                      [candles[i+j]['High'] for j in range(1, lookback+1)]
        if candles[i]['High'] > max(h_neighbors):
            highs.append({"index": i, "price": candles[i]['High']})

        l_neighbors = [candles[i-j]['Low'] for j in range(1, lookback+1)] + \
                      [candles[i+j]['Low'] for j in range(1, lookback+1)]
        if candles[i]['Low'] < min(l_neighbors):
            lows.append({"index": i, "price": candles[i]['Low']})
    return highs, lows


# ─────────────────────────────────────────────────────────────────────────────
# CORE STRATEGY ANALYSIS
# ─────────────────────────────────────────────────────────────────────────────

def analyze_judas_session(session_candles: List[dict], pip_size: float, cfg: BacktestConfig) -> dict:
    """
    Full ICT Judas Swing analysis on a single session's M5 candles.
    Returns a setup dict or None.
    """
    if len(session_candles) < 5:
        return None

    midnight_open = session_candles[0]['Open']
    min_sweep = cfg.min_sweep_pips * pip_size
    min_fvg   = cfg.min_fvg_pips   * pip_size

    highest_c = max(session_candles, key=lambda x: x['High'])
    lowest_c  = min(session_candles, key=lambda x: x['Low'])

    sweep_info = None

    if highest_c['High'] > midnight_open + min_sweep:
        dist = highest_c['High'] - midnight_open
        sweep_info = {
            "direction":   "SHORT",
            "extreme":     highest_c['High'],
            "extreme_idx": session_candles.index(highest_c),
            "dist":        dist,
        }

    if lowest_c['Low'] < midnight_open - min_sweep:
        dist = midnight_open - lowest_c['Low']
        if sweep_info is None or dist > sweep_info['dist']:
            sweep_info = {
                "direction":   "LONG",
                "extreme":     lowest_c['Low'],
                "extreme_idx": session_candles.index(lowest_c),
                "dist":        dist,
            }

    if sweep_info is None:
        return None

    ext_idx   = sweep_info["extreme_idx"]
    direction = sweep_info["direction"]

    if ext_idx >= len(session_candles) - 3:
        return None

    highs, lows = get_swings(session_candles)
    mss_level, mss_idx = None, None

    if direction == "SHORT":
        valid_lows = [l for l in lows if l['index'] < ext_idx]
        if valid_lows:
            mss_level = valid_lows[-1]['price']
            for i in range(ext_idx + 1, len(session_candles)):
                if session_candles[i]['Close'] < mss_level:
                    mss_idx = i
                    break
    else:
        valid_highs = [h for h in highs if h['index'] < ext_idx]
        if valid_highs:
            mss_level = valid_highs[-1]['price']
            for i in range(ext_idx + 1, len(session_candles)):
                if session_candles[i]['Close'] > mss_level:
                    mss_idx = i
                    break

    if mss_idx is None:
        return None

    fvg = None
    search_end = min(mss_idx + 5, len(session_candles))

    for i in range(ext_idx + 1, search_end - 1):
        c1 = session_candles[i - 1]
        c3 = session_candles[i + 1]
        if direction == "SHORT":
            gap = c1['Low'] - c3['High']
            if gap >= min_fvg:
                fvg = {
                    "type":        "Bearish FVG",
                    "top":         c1['Low'],
                    "bottom":      c3['High'],
                    "entry_price": c1['Low'],
                    "gap_pips":    round(gap / pip_size, 1),
                }
                break
        else:
            gap = c3['Low'] - c1['High']
            if gap >= min_fvg:
                fvg = {
                    "type":        "Bullish FVG",
                    "top":         c3['Low'],
                    "bottom":      c1['High'],
                    "entry_price": c1['High'],
                    "gap_pips":    round(gap / pip_size, 1),
                }
                break

    if fvg is None:
        return None

    sl_buf  = cfg.sl_buffer_pips * pip_size
    entry   = fvg['entry_price']
    max_sl  = cfg.max_sl_pips * pip_size

    if direction == "LONG":
        sl   = sweep_info['extreme'] - sl_buf
        risk = entry - sl
        tp   = entry + risk * cfg.rr_ratio
    else:
        sl   = sweep_info['extreme'] + sl_buf
        risk = sl - entry
        tp   = entry - risk * cfg.rr_ratio

    if risk <= 0 or risk > max_sl:
        return None

    return {
        "direction":     direction,
        "midnight_open": midnight_open,
        "sweep_extreme": sweep_info["extreme"],
        "sweep_pips":    round(sweep_info["dist"] / pip_size, 1),
        "mss_level":     mss_level,
        "fvg":           fvg,
        "entry":         round(entry, 5),
        "stop_loss":     round(sl, 5),
        "take_profit":   round(tp, 5),
        "risk_pips":     round(risk / pip_size, 1),
    }


# ─────────────────────────────────────────────────────────────────────────────
# SLIPPAGE & COMMISSION ENGINE
# ─────────────────────────────────────────────────────────────────────────────

@dataclass
class CostModel:
    slippage_pips:  float = 0.5
    commission_pct: float = 0.00004
    spread_pips:    float = 1.0
    pip_size:       float = 0.0001

    def apply_entry_cost(self, price: float, direction: str) -> float:
        """Returns actual fill price including spread + slippage."""
        spread = self.spread_pips * self.pip_size
        slip   = self.slippage_pips * self.pip_size
        if direction == "LONG":
            return price + spread / 2 + slip    # buying at the ask + slippage
        else:
            return price - spread / 2 - slip    # selling at the bid - slippage

    def apply_exit_cost(self, price: float, direction: str) -> float:
        """Returns exit fill price (also crosses spread + slippage)."""
        spread = self.spread_pips * self.pip_size
        slip   = self.slippage_pips * self.pip_size
        if direction == "LONG":
            return price - spread / 2 - slip    # exit long → selling at bid
        else:
            return price + spread / 2 + slip    # exit short → buying at ask

    def commission(self, entry_price: float, position_size: float) -> float:
        """Round-trip commission as % of notional."""
        return entry_price * position_size * self.commission_pct * 2


# ─────────────────────────────────────────────────────────────────────────────
# TRADE RECORD
# ─────────────────────────────────────────────────────────────────────────────

@dataclass
class Trade:
    session_date:  str
    symbol:        str
    direction:     str
    entry_time:    pd.Timestamp
    entry_price:   float
    fill_price:    float         # after slippage
    stop_loss:     float
    take_profit:   float
    risk_pips:     float
    sweep_pips:    float
    fvg_pips:      float
    d1_bias:       int           # 1 / -1 / 0
    bias_aligned:  bool
    exit_time:     Optional[pd.Timestamp] = None
    exit_price:    float = 0.0
    fill_exit:     float = 0.0   # after slippage
    outcome:       str  = "OPEN"
    gross_pnl:     float = 0.0
    commission:    float = 0.0
    net_pnl:       float = 0.0
    balance:       float = 0.0
    risk_amount:   float = 0.0
    lot_size:      float = 0.01
    bars_held:     int   = 0
    mae_pips:      float = 0.0   # Maximum Adverse Excursion
    mfe_pips:      float = 0.0   # Maximum Favorable Excursion


# ─────────────────────────────────────────────────────────────────────────────
# POSITION SIZING
# ─────────────────────────────────────────────────────────────────────────────

def fixed_fractional_lot(balance: float, risk_pct: float,
                         sl_pips: float, pip_value: float = 10.0) -> float:
    """
    Standard fixed-fractional position sizing.
    pip_value = value of 1 pip per standard lot in account currency.
    Default 10.0 USD/pip for 1 lot on EURUSD.
    """
    if sl_pips <= 0:
        return 0.01
    risk_amt  = balance * risk_pct
    lot = risk_amt / (sl_pips * pip_value)
    return round(max(0.01, min(lot, 100.0)), 2)


# ─────────────────────────────────────────────────────────────────────────────
# MAIN BACKTESTER
# ─────────────────────────────────────────────────────────────────────────────

class JudasBacktester:
    """
    Vectorised-style backtester for the ICT Judas Swing strategy.

    Usage:
        bt = JudasBacktester(df_m5, cfg)
        results = bt.run()
        report  = bt.report()
    """

    def __init__(self, df: pd.DataFrame, cfg: BacktestConfig):
        self.df   = df.copy()
        self.cfg  = cfg
        self.cost = CostModel(
            slippage_pips  = cfg.slippage_pips,
            commission_pct = cfg.commission_pct,
            spread_pips    = cfg.spread_pips,
            pip_size       = cfg.pip_size if cfg.pip_size > 0
                             else detect_pip_size(df["Close"].iloc[-1]),
        )
        self.pip_size = self.cost.pip_size
        self.trades: List[Trade] = []
        self._d1_bias: Optional[pd.Series] = None
        self._d1_atr:  Optional[pd.Series] = None

    # ── Preprocessing ──────────────────────────────────────────────────────

    def _prepare(self):
        df = self.df
        if self.cfg.use_d1_bias:
            self._d1_bias = compute_d1_bias(df, self.cfg)
            self._d1_atr  = compute_d1_atr(df, self.cfg)

    # ── Session Grouping ───────────────────────────────────────────────────

    def _group_sessions(self) -> Dict[str, List[dict]]:
        sessions: Dict[str, List[dict]] = {}
        for ts, row in self.df.iterrows():
            if not is_in_judas_window(ts, self.cfg):
                continue
            sid = get_ny_session_id(ts)
            if sid not in sessions:
                sessions[sid] = []
            sessions[sid].append({
                "time":  ts,
                "Open":  row["Open"],
                "High":  row["High"],
                "Low":   row["Low"],
                "Close": row["Close"],
            })
        return sessions

    # ── Trade Simulation ───────────────────────────────────────────────────

    def _simulate_trade(self, setup: dict, trigger_ts: pd.Timestamp,
                        session_date: str, d1_bias: int) -> Optional[Trade]:
        cfg     = self.cfg
        ps      = self.pip_size
        cost    = self.cost
        df      = self.df

        direction = setup["direction"]

        # ── D1 bias filter ──────────────────────────────────────────────────
        bias_aligned = True
        if cfg.use_d1_bias and d1_bias != 0:
            if direction == "LONG"  and d1_bias == -1:
                bias_aligned = False
            if direction == "SHORT" and d1_bias ==  1:
                bias_aligned = False
            if not bias_aligned:
                return None   # skip counter-trend setups

        # ── Entry fill ──────────────────────────────────────────────────────
        entry_price = setup["entry"]
        fill_entry  = cost.apply_entry_cost(entry_price, direction)
        risk_amt    = cfg.initial_balance * cfg.risk_per_trade   # approximate
        sl_pips     = setup["risk_pips"]
        lot         = fixed_fractional_lot(cfg.initial_balance, cfg.risk_per_trade, sl_pips)
        commission  = cost.commission(fill_entry, lot)

        # Adjust SL / TP to fill price
        if direction == "LONG":
            sl = fill_entry - sl_pips * ps
            tp = fill_entry + sl_pips * ps * cfg.rr_ratio
        else:
            sl = fill_entry + sl_pips * ps
            tp = fill_entry - sl_pips * ps * cfg.rr_ratio

        # ── Forward simulate ────────────────────────────────────────────────
        future = df[df.index > trigger_ts].head(500)

        outcome    = "OPEN"
        exit_ts    = None
        exit_price = 0.0
        fill_exit  = 0.0
        bars_held  = 0
        mae_pips   = 0.0
        mfe_pips   = 0.0

        for ts, row in future.iterrows():
            bars_held += 1
            # MAE / MFE tracking (in pips)
            if direction == "LONG":
                adverse   = (fill_entry - row["Low"])  / ps
                favorable = (row["High"] - fill_entry) / ps
            else:
                adverse   = (row["High"] - fill_entry) / ps
                favorable = (fill_entry - row["Low"])  / ps

            mae_pips = max(mae_pips, adverse)
            mfe_pips = max(mfe_pips, favorable)

            # Check SL first (worst-case within bar)
            if direction == "LONG"  and row["Low"]  <= sl:
                outcome    = "LOSS"
                exit_price = sl
                exit_ts    = ts
                break
            if direction == "SHORT" and row["High"] >= sl:
                outcome    = "LOSS"
                exit_price = sl
                exit_ts    = ts
                break

            # Check TP
            if direction == "LONG"  and row["High"] >= tp:
                outcome    = "WIN"
                exit_price = tp
                exit_ts    = ts
                break
            if direction == "SHORT" and row["Low"]  <= tp:
                outcome    = "WIN"
                exit_price = tp
                exit_ts    = ts
                break

        if outcome == "OPEN":
            exit_price = future.iloc[-1]["Close"] if len(future) > 0 else fill_entry
            exit_ts    = future.index[-1] if len(future) > 0 else trigger_ts

        fill_exit = cost.apply_exit_cost(exit_price, direction)

        if direction == "LONG":
            gross_pnl = (fill_exit - fill_entry) / ps * lot * 10
        else:
            gross_pnl = (fill_entry - fill_exit) / ps * lot * 10

        net_pnl = gross_pnl - commission

        return Trade(
            session_date  = session_date,
            symbol        = cfg.symbol,
            direction     = direction,
            entry_time    = trigger_ts,
            entry_price   = entry_price,
            fill_price    = fill_entry,
            stop_loss     = sl,
            take_profit   = tp,
            risk_pips     = sl_pips,
            sweep_pips    = setup["sweep_pips"],
            fvg_pips      = setup["fvg"]["gap_pips"],
            d1_bias       = d1_bias,
            bias_aligned  = bias_aligned,
            exit_time     = exit_ts,
            exit_price    = exit_price,
            fill_exit     = fill_exit,
            outcome       = outcome,
            gross_pnl     = round(gross_pnl, 2),
            commission    = round(commission, 2),
            net_pnl       = round(net_pnl, 2),
            risk_amount   = round(risk_amt, 2),
            lot_size      = lot,
            bars_held     = bars_held,
            mae_pips      = round(mae_pips, 1),
            mfe_pips      = round(mfe_pips, 1),
        )

    # ── Main Run ───────────────────────────────────────────────────────────

    def run(self) -> List[Trade]:
        self._prepare()
        sessions = self._group_sessions()
        balance  = self.cfg.initial_balance
        trades   = []

        for sid in sorted(sessions.keys()):
            sc = sessions[sid]
            if len(sc) < 5:
                continue

            setup = analyze_judas_session(sc, self.pip_size, self.cfg)
            if setup is None:
                continue

            fvg = setup["fvg"]
            tol = 2 * self.pip_size
            session_end = sc[-1]["time"]

            # Look for FVG retrace in future bars
            future_df = self.df[self.df.index > session_end].head(self.cfg.fvg_retrace_bars)

            triggered_ts = None
            for ts, row in future_df.iterrows():
                in_fvg = ((fvg["bottom"] - tol) <= row["Low"]  <= (fvg["top"] + tol) or
                          (fvg["bottom"] - tol) <= row["High"] <= (fvg["top"] + tol))
                if in_fvg:
                    triggered_ts = ts
                    break

            if triggered_ts is None:
                continue

            # D1 bias at trigger time
            d1_bias = 0
            if self._d1_bias is not None and triggered_ts in self._d1_bias.index:
                d1_bias = int(self._d1_bias.loc[triggered_ts])

            trade = self._simulate_trade(setup, triggered_ts, sid, d1_bias)
            if trade is None:
                continue

            balance += trade.net_pnl
            trade.balance = round(balance, 2)
            trades.append(trade)

        self.trades = trades
        return trades

    # ── Analytics ──────────────────────────────────────────────────────────

    def report(self) -> dict:
        trades = self.trades
        if not trades:
            return {"error": "No trades executed."}

        df_t = pd.DataFrame([t.__dict__ for t in trades])
        wins  = df_t[df_t["outcome"] == "WIN"]
        loss  = df_t[df_t["outcome"] == "LOSS"]

        n_total   = len(df_t)
        n_wins    = len(wins)
        n_loss    = len(loss)
        win_rate  = n_wins / n_total * 100 if n_total > 0 else 0

        gross_profit = wins["net_pnl"].sum()
        gross_loss   = abs(loss["net_pnl"].sum())
        net_pnl      = df_t["net_pnl"].sum()
        total_comm   = df_t["commission"].sum()
        profit_factor = gross_profit / gross_loss if gross_loss > 0 else float('inf')

        equity_curve = pd.Series(
            [self.cfg.initial_balance] + list(df_t["balance"]),
            name="Equity"
        )
        drawdown = (equity_curve - equity_curve.cummax()) / equity_curve.cummax() * 100
        max_dd   = drawdown.min()

        avg_win  = wins["net_pnl"].mean()  if n_wins > 0 else 0
        avg_loss = loss["net_pnl"].mean()  if n_loss > 0 else 0
        avg_rr   = abs(avg_win / avg_loss) if avg_loss != 0 else 0

        avg_mae  = df_t["mae_pips"].mean()
        avg_mfe  = df_t["mfe_pips"].mean()
        avg_bars = df_t["bars_held"].mean()

        long_trades  = df_t[df_t["direction"] == "LONG"]
        short_trades = df_t[df_t["direction"] == "SHORT"]

        bias_aligned     = df_t[df_t["bias_aligned"] == True]
        bias_aligned_wr  = (len(bias_aligned[bias_aligned["outcome"] == "WIN"]) /
                            len(bias_aligned) * 100) if len(bias_aligned) > 0 else 0

        monthly = df_t.copy()
        monthly["month"] = pd.to_datetime(monthly["session_date"]).dt.to_period("M")
        monthly_pnl = monthly.groupby("month")["net_pnl"].sum()

        return {
            "── OVERVIEW ──────────────────────────────": "",
            "Symbol":              self.cfg.symbol,
            "Initial Balance":     f"${self.cfg.initial_balance:,.2f}",
            "Final Balance":       f"${self.cfg.initial_balance + net_pnl:,.2f}",
            "Net P&L":             f"${net_pnl:,.2f}",
            "Total Commissions":   f"${total_comm:,.2f}",
            "Return %":            f"{net_pnl / self.cfg.initial_balance * 100:.2f}%",
            "── TRADE STATS ───────────────────────────": "",
            "Total Trades":        n_total,
            "Wins":                n_wins,
            "Losses":              n_loss,
            "Win Rate":            f"{win_rate:.1f}%",
            "Profit Factor":       f"{profit_factor:.2f}",
            "Avg Win":             f"${avg_win:.2f}",
            "Avg Loss":            f"${avg_loss:.2f}",
            "Avg R:R":             f"{avg_rr:.2f}",
            "Avg Bars Held":       f"{avg_bars:.1f}",
            "── RISK ──────────────────────────────────": "",
            "Max Drawdown":        f"{max_dd:.2f}%",
            "Avg MAE (pips)":      f"{avg_mae:.1f}",
            "Avg MFE (pips)":      f"{avg_mfe:.1f}",
            "── D1 BIAS FILTER ────────────────────────": "",
            "Bias-Aligned Trades": len(bias_aligned),
            "Bias-Aligned WR":     f"{bias_aligned_wr:.1f}%",
            "── DIRECTION SPLIT ───────────────────────": "",
            "Long  Trades":        len(long_trades),
            "Short Trades":        len(short_trades),
            "Long  Win Rate":      f"{len(long_trades[long_trades['outcome']=='WIN'])/len(long_trades)*100:.1f}%" if len(long_trades) > 0 else "N/A",
            "Short Win Rate":      f"{len(short_trades[short_trades['outcome']=='WIN'])/len(short_trades)*100:.1f}%" if len(short_trades) > 0 else "N/A",
            "_equity_curve":       equity_curve,
            "_monthly_pnl":        monthly_pnl,
            "_trades_df":          df_t,
        }

    def to_dataframe(self) -> pd.DataFrame:
        return pd.DataFrame([t.__dict__ for t in self.trades])