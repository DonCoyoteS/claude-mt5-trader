#!/usr/bin/env python3
"""
Walk-forward backtester for rules.json strategies.
Reads OHLCV data from MT5, applies strategy rules, calculates statistics.

Walk-forward method:
  - 70% of data = training period (used to observe strategy behaviour)
  - 30% of data = validation period (completely unseen — the real test)
  If results hold on the validation period, the strategy has genuine edge.
  If they collapse, it was curve-fitted to the training data.

Credits:
  TradingView connector  — Lewis Jackson (@LewisWJackson)
    https://github.com/LewisWJackson/tradingview-mcp-jackson
  MT5 Python library     — MetaQuotes
  AI engine              — Anthropic Claude
"""
import json, sys
from pathlib import Path
from datetime import datetime
import MetaTrader5 as mt5

# ── Config ────────────────────────────────────────────────────────────────────
_repo_root = Path(__file__).parent.parent
_tv_root = Path.home() / 'tradingview-mcp-jackson'

import os
_rules_override = os.getenv('RULES_PATH')
if _rules_override:
    RULES_FILE = Path(_rules_override)
elif (_repo_root / 'rules.json').exists():
    RULES_FILE = _repo_root / 'rules.json'
else:
    RULES_FILE = _tv_root / 'rules.json'

RESULTS_FILE = Path(__file__).parent / 'backtest_results.json'

TF_MAP = {
    "M1": mt5.TIMEFRAME_M1,   "M5": mt5.TIMEFRAME_M5,
    "M15": mt5.TIMEFRAME_M15, "M30": mt5.TIMEFRAME_M30,
    "H1": mt5.TIMEFRAME_H1,   "H4": mt5.TIMEFRAME_H4,
    "D1": mt5.TIMEFRAME_D1,   "W1": mt5.TIMEFRAME_W1
}


# ── Data fetching ─────────────────────────────────────────────────────────────
def get_candles(symbol, tf_str, count=2000):
    tf = TF_MAP.get(tf_str.upper(), mt5.TIMEFRAME_H4)
    rates = mt5.copy_rates_from_pos(symbol, tf, 0, count)
    if rates is None:
        return []
    return [
        {"time": int(r['time']), "open": r['open'], "high": r['high'],
         "low": r['low'], "close": r['close'], "volume": int(r['tick_volume'])}
        for r in rates
    ]


# ── Signal detection ──────────────────────────────────────────────────────────
# NOTE: Claude rewrites this function based on the actual rules.json content
# before running the backtest. The template below is a structural placeholder.
# The agent translates bias_criteria + entry_rules into Python candlestick logic.

def detect_signal(candles, i, rules):
    """
    Detect a long or short signal at candle index i.
    Returns 'long', 'short', or None.

    Claude reads rules['bias_criteria'] and rules['entry_rules'] and
    rewrites this function to implement the actual strategy conditions.
    """
    if i < 3 or i >= len(candles) - 1:
        return None

    # ── AGENT FILLS IN THE STRATEGY LOGIC HERE ────────────────────────────
    # Example for a simple EMA crossover (replaced per rules.json):
    #
    # c = candles[i]
    # prev = candles[i-1]
    # ema_fast = sum(x['close'] for x in candles[i-9:i+1]) / 10
    # ema_slow = sum(x['close'] for x in candles[i-19:i+1]) / 20
    # prev_ema_fast = sum(x['close'] for x in candles[i-10:i]) / 10
    # prev_ema_slow = sum(x['close'] for x in candles[i-20:i]) / 20
    # if prev_ema_fast <= prev_ema_slow and ema_fast > ema_slow:
    #     return 'long'
    # if prev_ema_fast >= prev_ema_slow and ema_fast < ema_slow:
    #     return 'short'
    # ──────────────────────────────────────────────────────────────────────

    return None  # replaced by agent


# ── Outcome simulation ────────────────────────────────────────────────────────
def calculate_outcome(candles, entry_idx, direction, rules, max_bars=50):
    """
    Simulate forward from the entry candle.
    Uses stop and target from rules['risk_rules'] if available.
    Returns (outcome_str, r_multiple).
    """
    risk_rules = rules.get('risk_rules', {})
    min_rr = risk_rules.get('min_rr', 2.0) if isinstance(risk_rules, dict) else 2.0
    sl_pct = 0.02   # 2% default stop — agent replaces with ATR or rules-based stop
    tp_pct = sl_pct * min_rr

    entry_price = candles[entry_idx]['close']

    if direction == 'long':
        sl_price = entry_price * (1 - sl_pct)
        tp_price = entry_price * (1 + tp_pct)
    else:
        sl_price = entry_price * (1 + sl_pct)
        tp_price = entry_price * (1 - tp_pct)

    for j in range(entry_idx + 1, min(entry_idx + max_bars + 1, len(candles))):
        c = candles[j]
        if direction == 'long':
            if c['low'] <= sl_price:
                return 'loss', -1.0
            if c['high'] >= tp_price:
                return 'win', min_rr
        else:
            if c['high'] >= sl_price:
                return 'loss', -1.0
            if c['low'] <= tp_price:
                return 'win', min_rr

    return 'timeout', 0.0


# ── Statistics ────────────────────────────────────────────────────────────────
def calculate_stats(trades, label=""):
    if not trades:
        return {"label": label, "trades": 0, "message": "No signals found in this period"}

    wins   = [t for t in trades if t['outcome'] == 'win']
    losses = [t for t in trades if t['outcome'] == 'loss']

    win_rate    = len(wins) / len(trades) * 100
    avg_r       = sum(t['r'] for t in trades) / len(trades)
    total_r     = sum(t['r'] for t in trades)
    gross_win   = sum(t['r'] for t in wins)
    gross_loss  = abs(sum(t['r'] for t in losses))
    pf          = gross_win / max(gross_loss, 0.001)

    # Max drawdown (in R)
    equity, peak, max_dd = 0, 0, 0
    for t in trades:
        equity += t['r']
        if equity > peak: peak = equity
        dd = peak - equity
        if dd > max_dd: max_dd = dd

    # Worst consecutive losing streak
    streak, max_streak = 0, 0
    for t in trades:
        if t['outcome'] == 'loss':
            streak += 1
            max_streak = max(max_streak, streak)
        else:
            streak = 0

    return {
        "label": label,
        "total_trades": len(trades),
        "wins": len(wins),
        "losses": len(losses),
        "timeouts": len([t for t in trades if t['outcome'] == 'timeout']),
        "win_rate_pct": round(win_rate, 1),
        "avg_r": round(avg_r, 3),
        "total_r": round(total_r, 2),
        "profit_factor": round(pf, 2),
        "max_drawdown_r": round(max_dd, 2),
        "worst_losing_streak": max_streak,
        "statistically_meaningful": len(trades) >= 30
    }


# ── Backtest runner ───────────────────────────────────────────────────────────
def run_on_candles(candles, rules, label=""):
    trades = []
    for i in range(3, len(candles) - 50):
        direction = detect_signal(candles, i, rules)
        if direction:
            outcome, r = calculate_outcome(candles, i, direction, rules)
            trades.append({
                "time": datetime.fromtimestamp(candles[i]['time']).isoformat(),
                "direction": direction,
                "entry_price": candles[i]['close'],
                "outcome": outcome,
                "r": r
            })
    return calculate_stats(trades, label), trades


def walk_forward(candles, rules, train_pct=0.7):
    split = int(len(candles) * train_pct)
    train_candles    = candles[:split]
    validate_candles = candles[split:]
    train_stats,    train_trades = run_on_candles(train_candles,    rules, "train (70%)")
    val_stats,      val_trades   = run_on_candles(validate_candles, rules, "validate (30% unseen)")
    return train_stats, val_stats, train_trades, val_trades


# ── Main ──────────────────────────────────────────────────────────────────────
if __name__ == '__main__':
    if not mt5.initialize():
        print(json.dumps({"error": "MT5 not connected — is MetaTrader 5 running and logged in?"}))
        sys.exit(1)

    if not RULES_FILE.exists():
        print(json.dumps({"error": f"rules.json not found at {RULES_FILE}"}))
        sys.exit(1)

    rules = json.loads(RULES_FILE.read_text())
    watchlist = rules.get('watchlist', [])
    tf = rules.get('default_timeframe', 'H4')

    print(f"Strategy: {rules.get('strategy', {}).get('name', 'unnamed')}", file=sys.stderr)
    print(f"Watchlist: {watchlist}", file=sys.stderr)
    print(f"Timeframe: {tf}", file=sys.stderr)
    print(f"Rules file: {RULES_FILE}", file=sys.stderr)
    print("", file=sys.stderr)

    all_results = {}

    for symbol in watchlist:
        print(f"Fetching {symbol} {tf} (2000 candles)...", file=sys.stderr)
        candles = get_candles(symbol, tf, 2000)

        if not candles:
            print(f"  No data for {symbol}", file=sys.stderr)
            all_results[symbol] = {"error": "No data from MT5"}
            continue

        print(f"  {len(candles)} candles fetched. Running walk-forward...", file=sys.stderr)
        train_stats, val_stats, _, _ = walk_forward(candles, rules)
        all_results[symbol] = {"train": train_stats, "validate": val_stats}

        print(f"  Train:    win_rate={train_stats['win_rate_pct']}%  profit_factor={train_stats['profit_factor']}  trades={train_stats['total_trades']}", file=sys.stderr)
        print(f"  Validate: win_rate={val_stats['win_rate_pct']}%  profit_factor={val_stats['profit_factor']}  trades={val_stats['total_trades']}", file=sys.stderr)
        print("", file=sys.stderr)

    mt5.shutdown()
    RESULTS_FILE.write_text(json.dumps(all_results, indent=2))
    print(json.dumps(all_results))
