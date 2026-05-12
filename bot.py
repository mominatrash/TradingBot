# ============================================================
# IMPORTS: Load the libraries we need
# ============================================================

# os: allows us to read environment variables from the system
import os

# time: lets us pause the loop (sleep) and work with timestamps
import time

# datetime: converts raw timestamps into human-readable dates
from datetime import datetime

# MetaTrader5: the official Python library to talk to MT5
import MetaTrader5 as mt5

# load_dotenv: reads the .env file and loads its values into the environment
from dotenv import load_dotenv


# ============================================================
# STEP 1 — LOAD CREDENTIALS FROM .env FILE
# ============================================================

# Read the .env file so we can access MT5_LOGIN, MT5_PASSWORD, MT5_SERVER
load_dotenv()

# Read each value from the environment
# int() converts the login from text to a number (MT5 requires a number)
LOGIN   = int(os.getenv("MT5_LOGIN"))
PASSWORD = os.getenv("MT5_PASSWORD")
SERVER   = os.getenv("MT5_SERVER")


# ============================================================
# STEP 2 — CONNECT TO MT5
# ============================================================

def connect_to_mt5():
    # Pass login credentials directly into initialize() in one step
    # This is more reliable than calling mt5.login() separately
    if not mt5.initialize(
        login=LOGIN,
        password=PASSWORD,
        server=SERVER
    ):
        print(f"❌ Failed to connect. Error: {mt5.last_error()}")
        return False

    print("✅ Connected to MetaTrader 5 successfully!")
    print(f"   Account: {mt5.account_info().login} | Server: {mt5.account_info().server}")
    print("-" * 60)
    return True


# ============================================================
# STEP 3 — FETCH THE LATEST CLOSED CANDLE
# ============================================================

def get_latest_candle(symbol, timeframe):
    """
    Fetches the most recently CLOSED candle for a given symbol and timeframe.

    symbol    : e.g. "EURUSD"
    timeframe : e.g. mt5.TIMEFRAME_M5 (1-minute candles)

    We ask for 2 candles:
      - Index 0 = the CURRENT (still forming) candle — we skip this
      - Index 1 = the LAST FULLY CLOSED candle — this is what we want
    """

    # copy_rates_from_pos fetches candles by position (0 = most recent)
    # count=2 gives us the last 2 candles
    rates = mt5.copy_rates_from_pos(symbol, timeframe, 0, 2)

    if rates is None or len(rates) < 2:
        print(f"⚠️  Could not fetch candle data. Error: {mt5.last_error()}")
        return None

    # Return the second-to-last candle (index 1), which is fully closed
    return rates[1]


# ============================================================
# STEP 4 — ANALYZE AND DISPLAY CANDLE DETAILS
# ============================================================

def analyze_candle(candle, symbol):
    """
    Takes raw candle data and calculates all the key properties:

    OHLC prices, direction, body size, upper wick, lower wick.

    Mathematical formulas used:
    ─────────────────────────────────────────────────────────
    Body Size   = |Close - Open|
                  The absolute difference between close and open.
                  We use abs() so the result is always positive.

    Upper Wick  = High - max(Open, Close)
                  Distance from the top of the body to the candle's highest point.
                  max(Open, Close) gives us the TOP of the body regardless of direction.

    Lower Wick  = min(Open, Close) - Low
                  Distance from the bottom of the body to the candle's lowest point.
                  min(Open, Close) gives us the BOTTOM of the body.

    Direction:
      - If Close > Open → price went UP → Bullish 🟢
      - If Close < Open → price went DOWN → Bearish 🔴
      - If Close == Open → no movement → Doji ⚪
    ─────────────────────────────────────────────────────────
    """

    # Extract the four main prices from the candle data
    open_price  = candle['open']
    high_price  = candle['high']
    low_price   = candle['low']
    close_price = candle['close']

    # Convert the UNIX timestamp (raw number) into a readable date/time string
    candle_time = datetime.fromtimestamp(candle['time']).strftime('%Y-%m-%d %H:%M:%S')

    # ── Direction ──────────────────────────────────────────
    # Compare close to open to determine if price rose or fell
    if close_price > open_price:
        direction = "🟢 Bullish (Rising)"
    elif close_price < open_price:
        direction = "🔴 Bearish (Falling)"
    else:
        direction = "⚪ Doji (No Change)"

    # ── Body Size ──────────────────────────────────────────
    # abs() ensures the result is positive whether bullish or bearish
    # Formula: Body = |Close - Open|
    body_size = abs(close_price - open_price)

    # ── Upper Wick ─────────────────────────────────────────
    # The top of the body is the higher of open/close
    # Formula: Upper Wick = High - max(Open, Close)
    upper_wick = high_price - max(open_price, close_price)

    # ── Lower Wick ─────────────────────────────────────────
    # The bottom of the body is the lower of open/close
    # Formula: Lower Wick = min(Open, Close) - Low
    lower_wick = min(open_price, close_price) - low_price

    # ── Print Everything Neatly ────────────────────────────
    print(f"\n{'='*60}")
    print(f"  📊 NEW CANDLE DETECTED — {symbol}")
    print(f"{'='*60}")
    print(f"  🕐 Time         : {candle_time}")
    print(f"  📈 Direction    : {direction}")
    print(f"  ─────────────────────────────────────────")
    print(f"  🟡 Open         : {open_price:.5f}")
    print(f"  🔵 Close        : {close_price:.5f}")
    print(f"  🔺 High         : {high_price:.5f}")
    print(f"  🔻 Low          : {low_price:.5f}")
    print(f"  ─────────────────────────────────────────")
    print(f"  📦 Body Size    : {body_size:.5f}  (|Close - Open|)")
    print(f"  ⬆️  Upper Wick   : {upper_wick:.5f}  (High - max(O,C))")
    print(f"  ⬇️  Lower Wick   : {lower_wick:.5f}  (min(O,C) - Low)")
    print(f"{'='*60}\n")


# ============================================================
# STEP 5 — THE MAIN LOOP
# ============================================================

def main():
    """
    Entry point of the bot.
    1. Connects to MT5
    2. Enters an infinite loop
    3. Every few seconds, checks if a NEW candle has closed
    4. If yes, fetches and analyzes it
    5. Waits for the next candle
    """

    # Define which symbol and timeframe to watch
    SYMBOL    = "EURUSD"
    TIMEFRAME = mt5.TIMEFRAME_M5   # M1 = 1-minute candles

    # How often (in seconds) to check for a new candle
    # 10 seconds is a good balance — frequent enough but not spammy
    CHECK_INTERVAL = 10

    # Connect to MT5 before starting the loop
    if not connect_to_mt5():
        return  # Stop here if connection failed

    print(f"👁️  Watching {SYMBOL} on M1 timeframe...")
    print(f"   Checking every {CHECK_INTERVAL} seconds for a new closed candle.\n")

    # This variable stores the timestamp of the last candle we analyzed
    # We use it to detect when a NEW candle appears
    last_candle_time = None

    # ── Infinite Loop ──────────────────────────────────────
    # This runs forever until you press Ctrl+C to stop it
    while True:
        try:
            # Fetch the most recently closed candle
            candle = get_latest_candle(SYMBOL, TIMEFRAME)

            if candle is not None:
                # candle['time'] is the opening timestamp of that candle
                current_candle_time = candle['time']

                # Check if this is a DIFFERENT candle from the last one we saw
                # If the timestamp changed, a new candle has closed
                if current_candle_time != last_candle_time:

                    # Update our tracker so we don't analyze this candle again
                    last_candle_time = current_candle_time

                    # Analyze and print the candle details
                    analyze_candle(candle, SYMBOL)

            # Wait before checking again
            # This prevents hammering MT5 with constant requests
            time.sleep(CHECK_INTERVAL)

        except KeyboardInterrupt:
            # This runs when you press Ctrl+C
            print("\n🛑 Bot stopped by user.")
            break

    # ── Clean Up ───────────────────────────────────────────
    # Always shut down the MT5 connection properly when done
    mt5.shutdown()
    print("✅ MT5 connection closed. Goodbye!")


# ============================================================
# ENTRY POINT — Run main() when this file is executed directly
# ============================================================

# This condition ensures main() only runs when YOU run this file
# and not if another file imports it as a module
if __name__ == "__main__":
    main()