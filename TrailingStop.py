# ============================================================
# trailing_stop.py — ICT Judas Swing Smart Trailing Stop
# ============================================================
#
# كيف يعمل النظام (3 مراحل):
#
# المرحلة 1 — BREAKEVEN (عند 1R ربح):
#   يحرك الـ SL لنقطة الدخول تماماً → صفقة بلا خسارة
#
# المرحلة 2 — TRAILING بـ ATR (عند 1.5R ربح):
#   يبدأ يتبع السعر بمسافة 1x ATR
#   يتحرك فقط للأمام (لا يرجع للخلف أبداً)
#
# المرحلة 3 — TIGHT TRAIL (عند 2R ربح):
#   يضيّق المسافة لـ 0.5x ATR
#   يحافظ على أكبر قدر من الربح
#
# ============================================================

import MetaTrader5 as mt5
from datetime import datetime, timezone
import math


# ── إعدادات النظام ────────────────────────────────────────
ATR_PERIOD        = 14     # عدد الشموع لحساب ATR
ATR_TRAIL_MULT    = 1.0    # مضاعف ATR في المرحلة 2
ATR_TIGHT_MULT    = 0.5    # مضاعف ATR في المرحلة 3
BREAKEVEN_AT_R    = 1.0    # نشط الـ breakeven عند 1R
TRAIL_START_AT_R  = 1.5    # ابدأ الـ trailing عند 1.5R
TIGHT_TRAIL_AT_R  = 2.0    # ضيّق الـ trail عند 2R


# ── حساب ATR ─────────────────────────────────────────────
def calculate_atr(symbol, period=ATR_PERIOD, timeframe=mt5.TIMEFRAME_M5):
    """
    يحسب ATR (Average True Range) لأي زوج.
    True Range = أكبر قيمة من:
      1. High - Low
      2. |High - Close السابق|
      3. |Low  - Close السابق|
    """
    rates = mt5.copy_rates_from_pos(symbol, timeframe, 0, period + 1)
    if rates is None or len(rates) < period + 1:
        return None

    true_ranges = []
    for i in range(1, len(rates)):
        high      = rates[i]['high']
        low       = rates[i]['low']
        prev_close = rates[i-1]['close']
        tr = max(
            high - low,
            abs(high - prev_close),
            abs(low  - prev_close)
        )
        true_ranges.append(tr)

    atr = sum(true_ranges[-period:]) / period
    return atr


# ── الـ Trailing Stop Manager ─────────────────────────────
class TrailingStopManager:
    """
    يدير الـ trailing stop لكل صفقة مفتوحة بذكاء.
    
    الاستخدام في fetch_data_loop:
        manager = TrailingStopManager()
        ...
        manager.update_all()  # استدعيها في كل loop
    """

    def __init__(self):
        # ticket → بيانات الصفقة المتتبعة
        self._tracked = {}

    def update_all(self):
        """
        يمر على كل الصفقات المفتوحة ويحدث الـ SL بذكاء.
        استدعيها مرة واحدة في كل دورة (loop).
        """
        positions = mt5.positions_get()
        if not positions:
            # نظّف الذاكرة من الصفقات المغلقة
            self._tracked.clear()
            return

        open_tickets = {p.ticket for p in positions}

        # احذف الصفقات المغلقة من الذاكرة
        closed = [t for t in self._tracked if t not in open_tickets]
        for t in closed:
            del self._tracked[t]

        # حدّث كل صفقة مفتوحة
        for pos in positions:
            # تجاهل الصفقات التي ليست من البوت
            if pos.magic != 20240101:
                continue
            self._process_position(pos)

    def _process_position(self, pos):
        ticket = pos.ticket
        symbol = pos.symbol
        entry  = pos.price_open
        sl_now = pos.sl
        tp     = pos.tp

        # استخرج الـ risk الأصلي (1R)
        risk_1r = abs(entry - sl_now)
        if risk_1r == 0:
            return

        # احسب الـ ATR الحالي
        atr = calculate_atr(symbol)
        if atr is None:
            return

        # السعر الحالي
        tick = mt5.symbol_info_tick(symbol)
        if tick is None:
            return

        is_long   = pos.type == mt5.ORDER_TYPE_BUY
        cur_price = tick.bid if is_long else tick.ask

        # احسب كم R الربح الحالي
        if is_long:
            current_profit_r = (cur_price - entry) / risk_1r
        else:
            current_profit_r = (entry - cur_price) / risk_1r

        # ── حدد المرحلة الحالية ──────────────────────────
        phase = self._get_phase(current_profit_r)

        # احسب الـ SL الجديد بناءً على المرحلة
        new_sl = self._calculate_new_sl(
            phase, is_long, cur_price, entry, atr, sl_now
        )

        if new_sl is None:
            return

        # ── قاعدة ذهبية: الـ SL يتحرك للأمام فقط ────────
        if is_long  and new_sl <= sl_now:
            return
        if not is_long and new_sl >= sl_now:
            return

        # ── تحقق أن الـ SL منطقي (لا يتجاوز السعر) ──────
        info = mt5.symbol_info(symbol)
        if info is None:
            return
        digits = info.digits
        new_sl = round(new_sl, digits)

        if is_long  and new_sl >= cur_price:
            return
        if not is_long and new_sl <= cur_price:
            return

        # ── أرسل التعديل لـ MT5 ────────────────────────────
        self._modify_sl(pos, new_sl, phase, current_profit_r)

    def _get_phase(self, profit_r):
        """تحدد المرحلة بناءً على الربح الحالي بالـ R"""
        if profit_r >= TIGHT_TRAIL_AT_R:
            return 3  # Tight Trail
        elif profit_r >= TRAIL_START_AT_R:
            return 2  # ATR Trail
        elif profit_r >= BREAKEVEN_AT_R:
            return 1  # Breakeven
        else:
            return 0  # لا شيء بعد

    def _calculate_new_sl(self, phase, is_long, cur_price, entry, atr, sl_now):
        """يحسب الـ SL الجديد حسب المرحلة"""

        if phase == 0:
            return None

        elif phase == 1:
            # ── المرحلة 1: Breakeven ──────────────────────
            # حرّك الـ SL لنقطة الدخول بالضبط
            return entry

        elif phase == 2:
            # ── المرحلة 2: ATR Trail ──────────────────────
            # SL = السعر الحالي - (1x ATR) للـ LONG
            # SL = السعر الحالي + (1x ATR) للـ SHORT
            if is_long:
                return cur_price - (atr * ATR_TRAIL_MULT)
            else:
                return cur_price + (atr * ATR_TRAIL_MULT)

        elif phase == 3:
            # ── المرحلة 3: Tight Trail ────────────────────
            # SL = السعر الحالي - (0.5x ATR) للـ LONG
            if is_long:
                return cur_price - (atr * ATR_TIGHT_MULT)
            else:
                return cur_price + (atr * ATR_TIGHT_MULT)

        return None

    def _modify_sl(self, pos, new_sl, phase, profit_r):
        """يرسل أمر تعديل الـ SL لـ MT5"""
        phase_labels = {
            1: "BREAKEVEN",
            2: "ATR TRAIL",
            3: "TIGHT TRAIL"
        }
        label = phase_labels.get(phase, "")

        request = {
            "action":   mt5.TRADE_ACTION_SLTP,
            "position": pos.ticket,
            "symbol":   pos.symbol,
            "sl":       new_sl,
            "tp":       pos.tp,
        }

        result = mt5.order_send(request)

        if result and result.retcode == mt5.TRADE_RETCODE_DONE:
            print(
                f"[TRAIL {label}] {pos.symbol} | "
                f"Profit: {profit_r:.2f}R | "
                f"SL: {pos.sl:.5f} → {new_sl:.5f}"
            )
        else:
            err = result.retcode if result else "No response"
            print(f"[TRAIL ERROR] {pos.symbol} — {err}")