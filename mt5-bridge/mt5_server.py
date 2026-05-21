#!/usr/bin/env python3
"""
MT5 MCP Bridge — exposes MetaTrader 5 data as MCP tools for Claude.
Reads prices, account info, history. Optionally writes execution signals.

Built on top of Lewis Jackson's TradingView MCP connector:
  https://github.com/LewisWJackson/tradingview-mcp-jackson

Credits:
  TradingView connector  — Lewis Jackson (@LewisWJackson)
  MT5 Python library     — MetaQuotes (pypi.org/project/MetaTrader5)
  AI engine              — Anthropic Claude
"""
import json, os, sys, datetime
from pathlib import Path
from dotenv import load_dotenv

# Load .env from this repo first, then fall back to tradingview-mcp-jackson
_repo_root = Path(__file__).parent.parent
_tv_root = Path.home() / 'tradingview-mcp-jackson'
load_dotenv(_repo_root / '.env')
load_dotenv(_tv_root / '.env')  # picks up APIFY_TOKEN, TELEGRAM vars if set there

try:
    import MetaTrader5 as mt5
except ImportError:
    print(json.dumps({"error": "MetaTrader5 not installed. Run: pip install MetaTrader5"}))
    sys.exit(1)

# Signal file — written by Claude, read by the MT5 EA
SIGNAL_FILE = Path(__file__).parent / 'signals' / 'pending_signal.json'
SIGNAL_FILE.parent.mkdir(exist_ok=True)

# Rules file — prefer this repo's copy, fall back to tradingview-mcp-jackson
_rules_override = os.getenv('RULES_PATH')
if _rules_override:
    RULES_FILE = Path(_rules_override)
elif (_repo_root / 'rules.json').exists():
    RULES_FILE = _repo_root / 'rules.json'
else:
    RULES_FILE = _tv_root / 'rules.json'


def connect():
    if not mt5.initialize():
        return False, mt5.last_error()
    return True, None


def get_account():
    ok, err = connect()
    if not ok:
        return {"error": str(err)}
    info = mt5.account_info()
    mt5.shutdown()
    if not info:
        return {"error": "No account info returned"}
    return {
        "balance": info.balance,
        "equity": info.equity,
        "margin": info.margin,
        "free_margin": info.margin_free,
        "profit": info.profit,
        "currency": info.currency,
        "leverage": info.leverage,
        "server": info.server,
        "is_demo": info.trade_mode == mt5.ACCOUNT_TRADE_MODE_DEMO
    }


def get_price(symbol):
    ok, err = connect()
    if not ok:
        return {"error": str(err)}
    tick = mt5.symbol_info_tick(symbol)
    mt5.shutdown()
    if not tick:
        return {"error": f"No tick data for {symbol}"}
    return {
        "symbol": symbol,
        "bid": tick.bid,
        "ask": tick.ask,
        "spread_pips": round((tick.ask - tick.bid) * 10000, 1),
        "time": tick.time
    }


def get_ohlcv(symbol, timeframe_str, count=500):
    TF_MAP = {
        "M1": mt5.TIMEFRAME_M1,   "M5": mt5.TIMEFRAME_M5,
        "M15": mt5.TIMEFRAME_M15, "M30": mt5.TIMEFRAME_M30,
        "H1": mt5.TIMEFRAME_H1,   "H4": mt5.TIMEFRAME_H4,
        "D1": mt5.TIMEFRAME_D1,   "W1": mt5.TIMEFRAME_W1,
        "MN1": mt5.TIMEFRAME_MN1
    }
    tf = TF_MAP.get(timeframe_str.upper())
    if tf is None:
        return {"error": f"Unknown timeframe: {timeframe_str}. Use M1/M5/M15/M30/H1/H4/D1/W1/MN1"}
    ok, err = connect()
    if not ok:
        return {"error": str(err)}
    rates = mt5.copy_rates_from_pos(symbol, tf, 0, count)
    mt5.shutdown()
    if rates is None:
        return {"error": f"No data for {symbol} {timeframe_str}"}
    return [
        {"time": int(r['time']), "open": r['open'], "high": r['high'],
         "low": r['low'], "close": r['close'], "volume": int(r['tick_volume'])}
        for r in rates
    ]


def get_history(days=30):
    ok, err = connect()
    if not ok:
        return {"error": str(err)}
    from_date = datetime.datetime.now() - datetime.timedelta(days=days)
    deals = mt5.history_deals_get(from_date, datetime.datetime.now())
    mt5.shutdown()
    if deals is None:
        return []
    results = []
    for d in deals:
        if d.entry == 1:  # entry=1 means closing deal
            results.append({
                "ticket": d.ticket,
                "symbol": d.symbol,
                "type": "buy" if d.type == 0 else "sell",
                "volume": d.volume,
                "price": d.price,
                "profit": d.profit,
                "time": datetime.datetime.fromtimestamp(d.time).isoformat()
            })
    return results


def get_positions():
    ok, err = connect()
    if not ok:
        return {"error": str(err)}
    positions = mt5.positions_get()
    mt5.shutdown()
    if positions is None:
        return []
    return [
        {
            "ticket": p.ticket,
            "symbol": p.symbol,
            "type": "buy" if p.type == 0 else "sell",
            "volume": p.volume,
            "open_price": p.price_open,
            "current_price": p.price_current,
            "sl": p.sl,
            "tp": p.tp,
            "profit": p.profit,
            "open_time": datetime.datetime.fromtimestamp(p.time).isoformat()
        }
        for p in positions
    ]


def write_signal(symbol, direction, volume, sl, tp, comment="claude-signal"):
    """Write a trade signal for the MT5 EA to pick up and execute."""
    signal = {
        "symbol": symbol,
        "direction": direction.upper(),
        "volume": volume,
        "sl": sl,
        "tp": tp,
        "comment": comment,
        "timestamp": datetime.datetime.now().isoformat(),
        "status": "pending"
    }
    SIGNAL_FILE.write_text(json.dumps(signal, indent=2))
    return {"signal_written": True, "file": str(SIGNAL_FILE)}


def get_rules():
    """Read and return the current rules.json strategy."""
    if not RULES_FILE.exists():
        return {"error": f"rules.json not found at {RULES_FILE}"}
    return json.loads(RULES_FILE.read_text())


def health_check():
    ok, err = connect()
    if not ok:
        return {"mt5_connected": False, "error": str(err)}
    info = mt5.terminal_info()
    mt5.shutdown()
    acct = get_account()
    return {
        "mt5_connected": True,
        "terminal": info.name if info else "unknown",
        "is_demo": acct.get("is_demo", True),
        "rules_file": str(RULES_FILE),
        "rules_found": RULES_FILE.exists()
    }


# ── MCP stdio interface ──────────────────────────────────────────────────────
if __name__ == '__main__':
    for line in sys.stdin:
        line = line.strip()
        if not line:
            continue
        try:
            req = json.loads(line)
            cmd = req.get("tool")
            args = req.get("args", {})

            if cmd == "mt5_health_check":
                result = health_check()
            elif cmd == "mt5_get_account":
                result = get_account()
            elif cmd == "mt5_get_price":
                result = get_price(args["symbol"])
            elif cmd == "mt5_get_ohlcv":
                result = get_ohlcv(args["symbol"], args["timeframe"], args.get("count", 500))
            elif cmd == "mt5_get_history":
                result = get_history(args.get("days", 30))
            elif cmd == "mt5_get_positions":
                result = get_positions()
            elif cmd == "mt5_write_signal":
                result = write_signal(
                    args["symbol"], args["direction"], args["volume"],
                    args["sl"], args["tp"], args.get("comment", "claude")
                )
            elif cmd == "mt5_get_rules":
                result = get_rules()
            else:
                result = {"error": f"Unknown tool: {cmd}"}

            print(json.dumps({"result": result}), flush=True)

        except Exception as e:
            print(json.dumps({"error": str(e)}), flush=True)
