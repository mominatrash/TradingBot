import MetaTrader5 as mt5
import os
from dotenv import load_dotenv

load_dotenv()
mt5.initialize(
    login=int(os.getenv('MT5_LOGIN')),
    password=os.getenv('MT5_PASSWORD'),
    server=os.getenv('MT5_SERVER')
)

symbols = ["EURUSD", "GBPUSD", "AUDUSD", "NZDUSD", "USDCAD", "XAUUSD"]

for sym in symbols:
    mt5.symbol_select(sym, True)
    r = mt5.copy_rates_from_pos(sym, mt5.TIMEFRAME_M1, 0, 5)
    print(f"{sym}: {len(r) if r is not None else 0} candles | Error: {mt5.last_error()}")

mt5.shutdown()