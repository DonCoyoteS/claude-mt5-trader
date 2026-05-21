#!/usr/bin/env python3
"""
Notification sender — Telegram or Gmail.
Used by the Claude MT5 Trader to push trade signals and daily briefs.

Usage:
    python scripts/notify.py "Your message here"

Config (in .env):
    TELEGRAM_BOT_TOKEN + TELEGRAM_CHAT_ID  → sends via Telegram
    GMAIL_USER + GMAIL_APP_PASSWORD        → sends via Gmail
    Neither set                            → prints to stdout

Credits:
    TradingView connector  — Lewis Jackson (@LewisWJackson)
      https://github.com/LewisWJackson/tradingview-mcp-jackson
    AI engine              — Anthropic Claude
"""
import os, sys, smtplib
from pathlib import Path
from email.mime.text import MIMEText

# Load .env from this repo, then fall back to tradingview-mcp-jackson
try:
    from dotenv import load_dotenv
    _repo_root = Path(__file__).parent.parent
    _tv_root = Path.home() / 'tradingview-mcp-jackson'
    load_dotenv(_repo_root / '.env')
    load_dotenv(_tv_root / '.env')
except ImportError:
    pass  # dotenv not installed — rely on actual env vars

msg = ' '.join(sys.argv[1:]).strip()
if not msg:
    print("Usage: python notify.py \"Your message\"")
    sys.exit(1)

TELEGRAM_TOKEN = os.getenv('TELEGRAM_BOT_TOKEN')
TELEGRAM_CHAT  = os.getenv('TELEGRAM_CHAT_ID')
GMAIL_USER     = os.getenv('GMAIL_USER')
GMAIL_PASS     = os.getenv('GMAIL_APP_PASSWORD')

sent = False

# ── Telegram ──────────────────────────────────────────────────────────────────
if TELEGRAM_TOKEN and TELEGRAM_CHAT:
    try:
        import urllib.request, json as _json
        payload = _json.dumps({"chat_id": TELEGRAM_CHAT, "text": msg}).encode()
        req = urllib.request.Request(
            f"https://api.telegram.org/bot{TELEGRAM_TOKEN}/sendMessage",
            data=payload,
            headers={"Content-Type": "application/json"}
        )
        with urllib.request.urlopen(req, timeout=10) as r:
            resp = _json.loads(r.read())
            if resp.get("ok"):
                print("telegram: sent ✓")
                sent = True
            else:
                print(f"telegram: FAILED — {resp}")
    except Exception as e:
        print(f"telegram: ERROR — {e}")

# ── Gmail ─────────────────────────────────────────────────────────────────────
elif GMAIL_USER and GMAIL_PASS:
    try:
        m = MIMEText(msg)
        m['Subject'] = 'Trading brief'
        m['From']    = GMAIL_USER
        m['To']      = GMAIL_USER
        with smtplib.SMTP_SSL('smtp.gmail.com', 465) as s:
            s.login(GMAIL_USER, GMAIL_PASS)
            s.send_message(m)
        print("gmail: sent ✓")
        sent = True
    except Exception as e:
        print(f"gmail: ERROR — {e}")

# ── Fallback: print ───────────────────────────────────────────────────────────
if not sent:
    print("\n── Brief (no delivery channel configured) ──")
    print(msg)
    print("────────────────────────────────────────────")
    print("Set TELEGRAM_BOT_TOKEN + TELEGRAM_CHAT_ID in .env to push to your phone.")
