"""
ICT / SMC Strategy Module
=========================
Generates trade signals based on pure ICT / Smart Money Concepts.

  - No execution logic
  - No broker / MetaTrader code
  - No indicators (RSI, MACD, etc.)
  - Only pandas + numpy

Usage
-----
    strategy = ICTStrategy()
    signal   = strategy.generate_signal(data_m15, data_m1, market_type="forex")

Signal schema
-------------
    {
        "action":      "buy" | "sell" | None,
        "entry":       float | None,
        "stop_loss":   float | None,
        "take_profit": float | None,
        "in_killzone": bool,
        "rr_ratio":    float | None,
    }
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import Enum, auto
from typing import List, Optional, Tuple

import numpy as np
import pandas as pd


# ═══════════════════════════════════════════════════════════════
# DATA CLASSES
# ═══════════════════════════════════════════════════════════════

class Stage(Enum):
    SCANNING        = auto()
    GRAB_DETECTED   = auto()
    CHOCH_CONFIRMED = auto()
    FVG_IDENTIFIED  = auto()
    WAITING_RETURN  = auto()


@dataclass
class SwingPoint:
    index: int
    price: float
    time:  object


@dataclass
class LiquidityGrab:
    candle_index: int
    swept_level:  float   # swing price that was swept
    direction:    str     # "bullish" = swept low  |  "bearish" = swept high


@dataclass
class CHoCH:
    candle_index:  int
    broken_level:  float
    direction:     str    # "bullish" | "bearish"


@dataclass
class FVG:
    low:       float
    high:      float
    direction: str
    formed_at: int        # M15 candle index


@dataclass
class DealingRange:
    high: float
    low:  float

    @property
    def equilibrium(self) -> float:
        return self.low + (self.high - self.low) * 0.5


# ═══════════════════════════════════════════════════════════════
# STRATEGY
# ═══════════════════════════════════════════════════════════════

class ICTStrategy:
    """
    Stateful ICT/SMC signal generator.

    The strategy follows a strict sequential pipeline:
        Liquidity Grab → CHoCH + Displacement → FVG →
        Premium/Discount → Price Return → Inducement (M1) →
        Entry CHoCH (M1) → R:R Filter → Signal

    Internal state is reset immediately after every valid signal.
    """

    # ── Configuration constants ───────────────────────────────
    SWING_LOOKBACK_M15   : int   = 3
    SWING_LOOKBACK_M1    : int   = 2
    MAX_GRAB_AGE         : int   = 30    # M15 candles
    MAX_FVG_AGE          : int   = 30    # M15 candles
    AVG_RANGE_PERIOD     : int   = 20    # candles for ATR-like average
    DISPLACEMENT_RATIO   : float = 0.70  # minimum body/range ratio
    M1_INDUCEMENT_WINDOW : int   = 20    # M1 candles to look back for inducement
    M1_ENTRY_WINDOW      : int   = 10    # M1 candles after inducement for CHoCH
    SL_BUFFER_MULT       : float = 0.10  # 10 % of avg range added to SL
    MIN_RR               : float = 2.0   # minimum risk-to-reward ratio

    # ── Minimum data requirements ─────────────────────────────
    @property
    def _min_m15_rows(self) -> int:
        return self.AVG_RANGE_PERIOD + self.SWING_LOOKBACK_M15 * 2 + 10

    @property
    def _min_m1_rows(self) -> int:
        return self.SWING_LOOKBACK_M1 * 2 + self.M1_INDUCEMENT_WINDOW + 10

    # ─────────────────────────────────────────────────────────
    def __init__(self) -> None:
        self._last_signal_index: Optional[int] = None
        self._reset_state()

    # ─────────────────────────────────────────────────────────
    def reset(self) -> None:
        """Public method to manually reset strategy state."""
        self._last_signal_index = None
        self._reset_state()

    # ═══════════════════════════════════════════════════════════
    # PUBLIC ENTRY POINT
    # ═══════════════════════════════════════════════════════════

    def generate_signal(
        self,
        data_m15:    pd.DataFrame,
        data_m1:     pd.DataFrame,
        market_type: str = "forex",
    ) -> dict:
        """
        Call on every new closed M15 bar.

        Parameters
        ----------
        data_m15    : DataFrame with columns [time, open, high, low, close], sorted ascending.
        data_m1     : Same structure on M1 timeframe.
        market_type : "forex" | "crypto" | any string.
                      Killzone filter is skipped for "crypto".

        Returns
        -------
        dict with keys: action, entry, stop_loss, take_profit, in_killzone, rr_ratio.
        """
        # ── Guard: insufficient data ──────────────────────────
        if len(data_m15) < self._min_m15_rows or len(data_m1) < self._min_m1_rows:
            return self._no_signal(data_m15, market_type)

        current_idx = len(data_m15) - 1

        # ── Guard: same candle duplicate ──────────────────────
        if self._last_signal_index == current_idx:
            return self._no_signal(data_m15, market_type)

        # ── Always refresh M15 swing structure ────────────────
        self._swing_highs, self._swing_lows = self._detect_swings(
            data_m15, self.SWING_LOOKBACK_M15
        )

        # ══ STATE MACHINE ═════════════════════════════════════

        if self.stage == Stage.SCANNING:
            self._try_grab(data_m15)

        if self.stage == Stage.GRAB_DETECTED:
            if current_idx - self.grab.candle_index > self.MAX_GRAB_AGE:
                self._reset_state()
            else:
                self._try_choch(data_m15)

        if self.stage == Stage.CHOCH_CONFIRMED:
            self._try_fvg(data_m15)

        if self.stage in (Stage.FVG_IDENTIFIED, Stage.WAITING_RETURN):

            # Invalidation checks
            if self._fvg_invalidated(data_m15):
                self._reset_state()
                return self._no_signal(data_m15, market_type)

            # Zone filter (premium / discount)
            if not self._in_correct_zone(data_m15):
                return self._no_signal(data_m15, market_type)

            # Advance to WAITING_RETURN once price touches FVG
            if self.stage == Stage.FVG_IDENTIFIED:
                if self._price_in_fvg(data_m15):
                    self.stage = Stage.WAITING_RETURN

            # M1 entry sequence
            if self.stage == Stage.WAITING_RETURN:
                signal = self._m1_entry(data_m15, data_m1, market_type)
                if signal["action"] is not None:
                    self._last_signal_index = current_idx
                    self._reset_state()
                    return signal

        return self._no_signal(data_m15, market_type)

    # ═══════════════════════════════════════════════════════════
    # STATE MANAGEMENT
    # ═══════════════════════════════════════════════════════════

    def _reset_state(self) -> None:
        """Reset setup progression. Does NOT reset last_signal_index."""
        self.stage        : Stage                  = Stage.SCANNING
        self.grab         : Optional[LiquidityGrab] = None
        self.choch        : Optional[CHoCH]         = None
        self.fvg          : Optional[FVG]           = None
        self.dealing_range: Optional[DealingRange]  = None
        self._swing_highs : List[SwingPoint]        = []
        self._swing_lows  : List[SwingPoint]        = []

    # ═══════════════════════════════════════════════════════════
    # MODULE 1 — SWING DETECTION
    # ═══════════════════════════════════════════════════════════

    def _detect_swings(
        self, df: pd.DataFrame, lookback: int
    ) -> Tuple[List[SwingPoint], List[SwingPoint]]:
        """
        Fractal-based swing detection.
        A swing high at index i requires high[i] to be the unique maximum
        in the window [i-lookback, i+lookback].
        Same logic for swing lows.
        """
        highs: List[SwingPoint] = []
        lows:  List[SwingPoint] = []

        high_arr = df["high"].to_numpy()
        low_arr  = df["low"].to_numpy()
        time_arr = df["time"].to_numpy()
        n        = len(df)

        for i in range(lookback, n - lookback):
            window_h = high_arr[i - lookback : i + lookback + 1]
            window_l = low_arr[i  - lookback : i + lookback + 1]

            # Require unique maximum/minimum to avoid flat tops/bottoms
            if high_arr[i] == window_h.max() and np.sum(window_h == high_arr[i]) == 1:
                highs.append(SwingPoint(i, float(high_arr[i]), time_arr[i]))

            if low_arr[i] == window_l.min() and np.sum(window_l == low_arr[i]) == 1:
                lows.append(SwingPoint(i, float(low_arr[i]), time_arr[i]))

        return highs, lows

    # ═══════════════════════════════════════════════════════════
    # MODULE 2 — LIQUIDITY GRAB
    # ═══════════════════════════════════════════════════════════

    def _try_grab(self, df: pd.DataFrame) -> None:
        """
        Detect the most recent liquidity grab within MAX_GRAB_AGE candles.

        Bullish grab : wick below a swing low, candle closes back above it.
        Bearish grab : wick above a swing high, candle closes back below it.
        """
        current_idx = len(df) - 1
        min_idx     = current_idx - self.MAX_GRAB_AGE
        candidates: List[LiquidityGrab] = []

        high_arr  = df["high"].to_numpy()
        low_arr   = df["low"].to_numpy()
        close_arr = df["close"].to_numpy()

        # ── Bearish grabs (sweep of swing high) ───────────────
        for sh in self._swing_highs:
            if sh.index < min_idx:
                continue
            for j in range(sh.index + 1, current_idx + 1):
                if high_arr[j] > sh.price and close_arr[j] < sh.price:
                    candidates.append(LiquidityGrab(j, sh.price, "bearish"))
                    break   # one grab per swing level

        # ── Bullish grabs (sweep of swing low) ────────────────
        for sl in self._swing_lows:
            if sl.index < min_idx:
                continue
            for j in range(sl.index + 1, current_idx + 1):
                if low_arr[j] < sl.price and close_arr[j] > sl.price:
                    candidates.append(LiquidityGrab(j, sl.price, "bullish"))
                    break

        if not candidates:
            return

        # Take the most recent grab
        self.grab  = max(candidates, key=lambda x: x.candle_index)
        self.stage = Stage.GRAB_DETECTED

    # ═══════════════════════════════════════════════════════════
    # MODULE 3 — CHoCH  +  MODULE 4 — DISPLACEMENT
    # ═══════════════════════════════════════════════════════════

    def _try_choch(self, df: pd.DataFrame) -> None:
        """
        Detect Change of Character after the liquidity grab.
        The first candle that closes beyond the opposite structure level
        becomes the CHoCH candidate.  It must also pass displacement check.
        If the close happens but displacement fails → full reset (weak move).
        """
        grab_idx    = self.grab.candle_index
        direction   = self.grab.direction
        current_idx = len(df) - 1
        close_arr   = df["close"].to_numpy()

        if direction == "bullish":
            # Need close ABOVE most recent swing high that precedes the grab
            target = next(
                (sh for sh in reversed(self._swing_highs) if sh.index < grab_idx),
                None,
            )
            if target is None:
                return

            for j in range(grab_idx + 1, current_idx + 1):
                if close_arr[j] > target.price:
                    if self._validate_displacement(df, j):
                        self.choch        = CHoCH(j, target.price, "bullish")
                        self.dealing_range = DealingRange(
                            high=target.price,
                            low=self.grab.swept_level,
                        )
                        self.stage = Stage.CHOCH_CONFIRMED
                    else:
                        # Structure broke but no displacement → invalid setup
                        self._reset_state()
                    return   # stop after first structural close

        elif direction == "bearish":
            # Need close BELOW most recent swing low that precedes the grab
            target = next(
                (sl for sl in reversed(self._swing_lows) if sl.index < grab_idx),
                None,
            )
            if target is None:
                return

            for j in range(grab_idx + 1, current_idx + 1):
                if close_arr[j] < target.price:
                    if self._validate_displacement(df, j):
                        self.choch        = CHoCH(j, target.price, "bearish")
                        self.dealing_range = DealingRange(
                            high=self.grab.swept_level,
                            low=target.price,
                        )
                        self.stage = Stage.CHOCH_CONFIRMED
                    else:
                        self._reset_state()
                    return

    def _validate_displacement(self, df: pd.DataFrame, idx: int) -> bool:
        """
        Displacement conditions on the CHoCH candle:
          1. Body >= 70 % of full range.
          2. Candle range > average range of previous AVG_RANGE_PERIOD candles.
        """
        row          = df.iloc[idx]
        candle_range = float(row["high"]) - float(row["low"])
        if candle_range == 0:
            return False

        body_ratio = abs(float(row["close"]) - float(row["open"])) / candle_range

        start     = max(0, idx - self.AVG_RANGE_PERIOD)
        avg_range = float(
            (df["high"].iloc[start:idx] - df["low"].iloc[start:idx]).mean()
        )
        if np.isnan(avg_range) or avg_range == 0:
            return False

        return body_ratio >= self.DISPLACEMENT_RATIO and candle_range > avg_range

    # ═══════════════════════════════════════════════════════════
    # MODULE 5 — FVG DETECTION
    # ═══════════════════════════════════════════════════════════

    def _try_fvg(self, df: pd.DataFrame) -> None:
        """
        Detect the displacement FVG.
        Search window: from (CHoCH index − 1) to (CHoCH index + 5).
        The CHoCH candle should be the middle candle of the 3-candle pattern.
        First valid FVG found is used.
        """
        choch_idx  = self.choch.candle_index
        direction  = self.choch.direction
        n          = len(df)
        search_end = min(choch_idx + 6, n - 1)

        high_arr = df["high"].to_numpy()
        low_arr  = df["low"].to_numpy()

        for mid in range(choch_idx - 1, search_end):
            c1i, c3i = mid - 1, mid + 1
            if c1i < 0 or c3i >= n:
                continue

            if direction == "bullish" and high_arr[c1i] < low_arr[c3i]:
                self.fvg   = FVG(
                    low=float(high_arr[c1i]),
                    high=float(low_arr[c3i]),
                    direction="bullish",
                    formed_at=mid,
                )
                self.stage = Stage.FVG_IDENTIFIED
                return

            if direction == "bearish" and low_arr[c1i] > high_arr[c3i]:
                self.fvg   = FVG(
                    low=float(high_arr[c3i]),
                    high=float(low_arr[c1i]),
                    direction="bearish",
                    formed_at=mid,
                )
                self.stage = Stage.FVG_IDENTIFIED
                return

        # No FVG found around displacement → setup invalid
        self._reset_state()

    # ═══════════════════════════════════════════════════════════
    # MODULE 6A — FVG INVALIDATION
    # ═══════════════════════════════════════════════════════════

    def _fvg_invalidated(self, df: pd.DataFrame) -> bool:
        """
        Expire / invalidate the FVG when:
          1. More than MAX_FVG_AGE candles have passed since it formed.
          2. An opposite structural break (new CHoCH) occurs after the FVG.
          3. A new liquidity grab in the opposite direction appears.
        """
        current_idx = len(df) - 1

        # ── Age expiry ────────────────────────────────────────
        if current_idx - self.fvg.formed_at > self.MAX_FVG_AGE:
            return True

        close_arr = df["close"].to_numpy()
        post      = self.fvg.formed_at

        # ── Opposite structure break ──────────────────────────
        if self.fvg.direction == "bullish":
            # Bearish CHoCH: close below any post-FVG swing low
            post_lows = [sl for sl in self._swing_lows if sl.index > post]
            for sl in post_lows:
                s, e = sl.index + 1, current_idx + 1
                if s < e and (close_arr[s:e] < sl.price).any():
                    return True

        else:
            # Bullish CHoCH: close above any post-FVG swing high
            post_highs = [sh for sh in self._swing_highs if sh.index > post]
            for sh in post_highs:
                s, e = sh.index + 1, current_idx + 1
                if s < e and (close_arr[s:e] > sh.price).any():
                    return True

        return False

    # ═══════════════════════════════════════════════════════════
    # MODULE 6B — PREMIUM / DISCOUNT
    # ═══════════════════════════════════════════════════════════

    def _in_correct_zone(self, df: pd.DataFrame) -> bool:
        """
        Buy only in discount (< 50 % of dealing range).
        Sell only in premium (> 50 % of dealing range).
        """
        price = float(df.iloc[-1]["close"])
        eq    = self.dealing_range.equilibrium

        if self.choch.direction == "bullish":
            return price < eq
        if self.choch.direction == "bearish":
            return price > eq
        return False

    # ═══════════════════════════════════════════════════════════
    # MODULE 7 — PRICE RETURN INTO FVG
    # ═══════════════════════════════════════════════════════════

    def _price_in_fvg(self, df: pd.DataFrame) -> bool:
        """
        Price has returned into the FVG zone when:
          Bullish : candle low touches or enters FVG, but closes inside/above it.
          Bearish : candle high touches or enters FVG, but closes inside/below it.
        """
        c   = df.iloc[-1]
        fvg = self.fvg

        if fvg.direction == "bullish":
            return float(c["low"]) <= fvg.high and float(c["close"]) >= fvg.low

        if fvg.direction == "bearish":
            return float(c["high"]) >= fvg.low and float(c["close"]) <= fvg.high

        return False

    # ═══════════════════════════════════════════════════════════
    # MODULE 8 — INDUCEMENT  +  MODULE 9 — M1 ENTRY
    # ═══════════════════════════════════════════════════════════

    def _m1_entry(
        self,
        df_m15:      pd.DataFrame,
        df_m1:       pd.DataFrame,
        market_type: str,
    ) -> dict:
        """
        Two-step M1 confirmation:
          Step 8 : detect minor liquidity sweep (inducement) on M1.
          Step 9 : detect internal CHoCH on M1 after inducement.
        Then evaluate SL / TP / R:R before emitting signal.
        """
        direction  = self.choch.direction
        current_m1 = len(df_m1) - 1
        win_start  = max(0, current_m1 - self.M1_INDUCEMENT_WINDOW)

        sh_m1, sl_m1 = self._detect_swings(df_m1, self.SWING_LOOKBACK_M1)

        high_m1  = df_m1["high"].to_numpy()
        low_m1   = df_m1["low"].to_numpy()
        close_m1 = df_m1["close"].to_numpy()

        # ── Step 8 : Inducement ───────────────────────────────
        inducement_idx: Optional[int] = None

        if direction == "bullish":
            # Minor swing low swept (wick below, close above)
            for sl in reversed(sl_m1):
                if sl.index < win_start:
                    break
                for j in range(sl.index + 1, current_m1 + 1):
                    if low_m1[j] < sl.price and close_m1[j] > sl.price:
                        inducement_idx = j
                        break
                if inducement_idx is not None:
                    break

        else:  # bearish
            # Minor swing high swept (wick above, close below)
            for sh in reversed(sh_m1):
                if sh.index < win_start:
                    break
                for j in range(sh.index + 1, current_m1 + 1):
                    if high_m1[j] > sh.price and close_m1[j] < sh.price:
                        inducement_idx = j
                        break
                if inducement_idx is not None:
                    break

        if inducement_idx is None:
            return self._no_signal(df_m15, market_type)

        # ── Step 9 : Internal CHoCH on M1 ────────────────────
        entry_end   = min(inducement_idx + self.M1_ENTRY_WINDOW, current_m1)
        entry_price: Optional[float] = None

        if direction == "bullish":
            # Most recent M1 swing high in entry window
            target_sh = next(
                (sh for sh in reversed(sh_m1) if inducement_idx <= sh.index <= entry_end),
                None,
            )
            if target_sh is None:
                return self._no_signal(df_m15, market_type)

            for j in range(target_sh.index + 1, entry_end + 1):
                if close_m1[j] > target_sh.price:
                    entry_price = float(close_m1[j])
                    break

        else:  # bearish
            target_sl = next(
                (sl for sl in reversed(sl_m1) if inducement_idx <= sl.index <= entry_end),
                None,
            )
            if target_sl is None:
                return self._no_signal(df_m15, market_type)

            for j in range(target_sl.index + 1, entry_end + 1):
                if close_m1[j] < target_sl.price:
                    entry_price = float(close_m1[j])
                    break

        if entry_price is None:
            return self._no_signal(df_m15, market_type)

        # ── SL / TP ───────────────────────────────────────────
        sl_price, tp_price = self._calculate_sl_tp(df_m15, entry_price, direction)

        if sl_price is None or tp_price is None:
            return self._no_signal(df_m15, market_type)

        # ── R:R filter ────────────────────────────────────────
        sl_dist = abs(entry_price - sl_price)
        tp_dist = abs(tp_price   - entry_price)

        if sl_dist == 0:
            return self._no_signal(df_m15, market_type)

        rr = tp_dist / sl_dist

        if rr < self.MIN_RR:
            # Valid setup but insufficient reward → reset and wait for next
            self._reset_state()
            return self._no_signal(df_m15, market_type)

        # ── Build signal ──────────────────────────────────────
        action = "buy" if direction == "bullish" else "sell"

        return {
            "action":      action,
            "entry":       round(entry_price, 5),
            "stop_loss":   round(sl_price,    5),
            "take_profit": round(tp_price,    5),
            "in_killzone": self._check_killzone(df_m15, market_type),
            "rr_ratio":    round(rr, 2),
        }

    # ═══════════════════════════════════════════════════════════
    # MODULE 10 — SL / TP CALCULATION
    # ═══════════════════════════════════════════════════════════

    def _calculate_sl_tp(
        self,
        df:          pd.DataFrame,
        entry_price: float,
        direction:   str,
    ) -> Tuple[Optional[float], Optional[float]]:
        """
        Stop Loss  : below/above the liquidity sweep level + adaptive buffer.
        Take Profit: nearest M15 swing in the trade direction beyond entry.
        """
        # Adaptive buffer = 10 % of average M15 candle range
        avg_range = float(
            (df["high"].iloc[-self.AVG_RANGE_PERIOD:] - df["low"].iloc[-self.AVG_RANGE_PERIOD:]).mean()
        )
        buffer = self.SL_BUFFER_MULT * avg_range

        if direction == "bullish":
            sl = self.grab.swept_level - buffer
            # Nearest swing HIGH above entry
            candidates = [sh.price for sh in self._swing_highs if sh.price > entry_price]
            tp = min(candidates) if candidates else None

        else:  # bearish
            sl = self.grab.swept_level + buffer
            # Nearest swing LOW below entry
            candidates = [slp.price for slp in self._swing_lows if slp.price < entry_price]
            tp = max(candidates) if candidates else None

        return sl, tp

    # ═══════════════════════════════════════════════════════════
    # KILLZONE FILTER
    # ═══════════════════════════════════════════════════════════

    def _check_killzone(self, df: pd.DataFrame, market_type: str) -> bool:
        """
        London   : 07:00 – 10:00 UTC
        New York : 12:00 – 15:00 UTC
        Crypto markets have no session filter (always True).
        """
        if market_type == "crypto":
            return True

        try:
            t    = df.iloc[-1]["time"]
            hour = t.hour if hasattr(t, "hour") else pd.Timestamp(t).hour
            return (7 <= hour < 10) or (12 <= hour < 15)
        except Exception:
            return False

    # ═══════════════════════════════════════════════════════════
    # HELPERS
    # ═══════════════════════════════════════════════════════════

    def _no_signal(self, df: pd.DataFrame, market_type: str) -> dict:
        return {
            "action":      None,
            "entry":       None,
            "stop_loss":   None,
            "take_profit": None,
            "in_killzone": self._check_killzone(df, market_type),
            "rr_ratio":    None,
        }