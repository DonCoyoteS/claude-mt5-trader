#!/usr/bin/env python3
"""
Argus Dashboard — FastAPI web application.
Run: uvicorn dashboard.app:app --port 8080 --reload

Built on Lewis Jackson's TradingView MCP framework:
  https://github.com/LewisWJackson/tradingview-mcp-jackson
"""
import json, sqlite3, subprocess, sys, random
from pathlib import Path
from datetime import datetime, timedelta
from fastapi import FastAPI, Request
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates
from fastapi.responses import JSONResponse

REPO   = Path(__file__).parent.parent
DB     = REPO / 'db' / 'argus.db'
CFG    = REPO / 'argus.config'
RULES  = REPO / 'rules.json'
STATIC = REPO / 'dashboard' / 'static'
TMPL   = REPO / 'dashboard' / 'templates'

STATIC.mkdir(exist_ok=True)

app = FastAPI(title="Argus Trading System")
app.mount("/static", StaticFiles(directory=str(STATIC)), name="static")
templates = Jinja2Templates(directory=str(TMPL))

# ── Helpers ──────────────────────────────────────────────────────────
def db():
    if not DB.exists():
        return None
    conn = sqlite3.connect(DB)
    conn.row_factory = sqlite3.Row
    return conn

def cfg():
    return json.loads(CFG.read_text()) if CFG.exists() else {}

def rules():
    return json.loads(RULES.read_text()) if RULES.exists() else {}

def mt5_health():
    try:
        sys.path.insert(0, str(REPO / 'mt5-bridge'))
        import mt5_connector as m
        return m.health()
    except Exception as e:
        return {"mt5": False, "error": str(e)}

# ── Routes ────────────────────────────────────────────────────────────
@app.get("/")
async def dashboard(request: Request):
    return templates.TemplateResponse("index.html", {"request": request})

@app.get("/api/status")
async def status():
    config = cfg()
    r = rules()
    health = mt5_health()
    return {
        "mt5":            health.get("mt5", False),
        "tradingview":    config.get("connectors", {}).get("tradingview", False),
        "execution_mode": config.get("execution_mode", "off"),
        "deployment":     config.get("deployment", "local"),
        "has_strategy":   RULES.exists(),
        "strategy_name":  r.get("strategy", {}).get("name", "None"),
        "watchlist":      r.get("watchlist", []),
        "last_updated":   datetime.now().isoformat()
    }

@app.get("/api/strategy")
async def strategy():
    if not RULES.exists():
        return {"error": "No strategy. Use PROMPT_ARGUS_STRATEGY.md to add one."}
    r = rules()
    return {
        "name":        r.get("strategy", {}).get("name", ""),
        "source":      r.get("strategy", {}).get("source", ""),
        "watchlist":   r.get("watchlist", []),
        "timeframe":   r.get("default_timeframe", ""),
        "bullish_when":r.get("bias_criteria", {}).get("bullish", []),
        "bearish_when":r.get("bias_criteria", {}).get("bearish", []),
        "long_entry":  r.get("entry_rules", {}).get("long", []),
        "short_entry": r.get("entry_rules", {}).get("short", []),
        "risk":        r.get("risk_rules", {})
    }

@app.post("/api/strategy")
async def update_strategy(data: dict):
    """Called by the strategy widget to save a new strategy."""
    # In production Claude writes rules.json directly
    # This endpoint just confirms the save request was received
    return {"received": True, "strategy_id": data.get("strategy_id"),
            "note": "Open PROMPT_ARGUS_STRATEGY.md in Claude Code to fully configure this strategy."}

@app.get("/api/prices")
async def prices():
    r = rules()
    watchlist = r.get("watchlist", [])
    result = {}
    try:
        sys.path.insert(0, str(REPO / 'mt5-bridge'))
        import mt5_connector as m
        for sym in watchlist:
            result[sym] = m.price(sym)
    except Exception as e:
        for sym in watchlist:
            result[sym] = {"error": str(e)}
    return result

@app.get("/api/positions")
async def positions():
    try:
        sys.path.insert(0, str(REPO / 'mt5-bridge'))
        import mt5_connector as m
        return {"positions": m.positions()}
    except Exception as e:
        return {"positions": [], "error": str(e)}

@app.get("/api/signals")
async def signals(limit: int = 20):
    conn = db()
    if not conn:
        return {"signals": []}
    rows = conn.execute(
        "SELECT * FROM signals ORDER BY signal_time DESC LIMIT ?", (limit,)
    ).fetchall()
    conn.close()
    return {"signals": [dict(r) for r in rows]}

@app.get("/api/backtest")
async def backtest(limit: int = 5):
    conn = db()
    if not conn:
        return {"results": []}
    rows = conn.execute(
        "SELECT * FROM backtest_runs ORDER BY run_date DESC LIMIT ?", (limit,)
    ).fetchall()
    conn.close()
    return {"results": [dict(r) for r in rows]}

@app.get("/api/briefs")
async def briefs(limit: int = 10):
    conn = db()
    if not conn:
        return {"briefs": []}
    rows = conn.execute(
        "SELECT * FROM briefs ORDER BY created_at DESC LIMIT ?", (limit,)
    ).fetchall()
    conn.close()
    return {"briefs": [dict(r) for r in rows]}

@app.get("/api/equity")
async def equity(days: int = 30):
    """Returns equity curve data from closed trade history."""
    conn = db()
    if not conn:
        return {"labels": [], "values": []}
    since = (datetime.now() - timedelta(days=days)).isoformat()
    rows = conn.execute(
        "SELECT close_time, profit FROM trades WHERE close_time > ? ORDER BY close_time",
        (since,)
    ).fetchall()
    conn.close()
    if not rows:
        # Return flat line at 10000 as placeholder
        now = datetime.now()
        labels = [(now - timedelta(days=days-i)).strftime("%b %d") for i in range(0, days, max(1, days//15))]
        return {"labels": labels, "values": [10000] * len(labels)}
    equity = 10000.0
    labels, values = [], []
    for row in rows:
        equity += row["profit"]
        t = row["close_time"][:10] if row["close_time"] else ""
        labels.append(t)
        values.append(round(equity, 2))
    return {"labels": labels, "values": values}

@app.get("/api/heatmap")
async def heatmap(period: str = "week"):
    """Returns per-symbol P&L for heatmap."""
    r = rules()
    watchlist = r.get("watchlist", [])
    conn = db()
    pnls = {}
    if conn:
        days = {"day": 1, "week": 7, "month": 30}.get(period, 7)
        since = (datetime.now() - timedelta(days=days)).isoformat()
        for sym in watchlist:
            row = conn.execute(
                "SELECT COALESCE(SUM(profit),0) as total FROM trades WHERE symbol=? AND close_time>?",
                (sym, since)
            ).fetchone()
            pnls[sym] = round(row["total"], 2) if row else 0
        conn.close()
    else:
        for sym in watchlist:
            pnls[sym] = 0
    return {"watchlist": watchlist, "pnls": pnls, "period": period}

@app.get("/api/top_performers")
async def top_performers(losers: bool = False, limit: int = 5):
    conn = db()
    if not conn:
        return {"data": []}
    order = "ASC" if losers else "DESC"
    rows = conn.execute(
        f"SELECT symbol, SUM(profit) as pnl, COUNT(*) as n "
        f"FROM trades GROUP BY symbol ORDER BY pnl {order} LIMIT ?", (limit,)
    ).fetchall()
    conn.close()
    data = [{"symbol": r["symbol"], "pnl": round(r["pnl"], 2),
             "pct": round(r["pnl"] / 100, 1)} for r in rows]
    return {"data": data}

@app.get("/api/run_brief")
async def run_brief():
    """Generates and stores a brief. Claude calls this."""
    r = rules()
    watchlist = r.get("watchlist", [])
    if not watchlist:
        return {"error": "No watchlist configured."}
    # Placeholder — Claude fills this in with actual market reads
    brief = f"Brief at {datetime.now().strftime('%H:%M')} — Watching {', '.join(watchlist[:3])}{'...' if len(watchlist)>3 else ''}. No active strategy signals at this time. MT5 connected."
    conn = db()
    if conn:
        conn.execute("INSERT INTO briefs(created_at,content,delivered,channel) VALUES(?,?,?,?)",
                     (datetime.now().isoformat(), brief, 0, "dashboard"))
        conn.commit()
        conn.close()
    return {"brief": brief, "timestamp": datetime.now().isoformat()}

@app.get("/api/diagnose")
async def diagnose():
    result = {}
    checks = {
        "env": REPO / ".env",
        "rules_json": RULES,
        "argus_config": CFG,
        "database": DB,
        "mt5_connector": REPO / "mt5-bridge" / "mt5_connector.py",
        "argus_ea": REPO / "mt5-bridge" / "ArgusEA.mq5",
        "rules_engine": REPO / "rules_engine.py",
        "backtest_engine": REPO / "engine" / "backtest.py",
        "notify": REPO / "scripts" / "notify.py",
    }
    for name, path in checks.items():
        result[name] = path.exists()
    result["mt5_connected"] = mt5_health().get("mt5", False)
    return result

@app.get("/api/config")
async def config_get():
    return cfg()

@app.post("/api/config")
async def config_post(data: dict):
    config = cfg()
    config.update(data)
    CFG.write_text(json.dumps(config, indent=2))
    return {"updated": True, "config": config}
