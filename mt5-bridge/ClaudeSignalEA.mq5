//+------------------------------------------------------------------+
//| ClaudeSignalEA.mq5                                               |
//| Reads signal files written by the Claude MT5 bridge and          |
//| executes them via OrderSend().                                    |
//|                                                                  |
//| Safe by default:                                                 |
//|   - ALLOW_LIVE must be explicitly set to true for live accounts  |
//|   - Kill switch stops all trading if daily loss limit is hit     |
//|   - Signal files are marked "executed" or "failed" after use     |
//|                                                                  |
//| Credits:                                                         |
//|   TradingView connector — Lewis Jackson (@LewisWJackson)         |
//|     https://github.com/LewisWJackson/tradingview-mcp-jackson     |
//|   AI engine — Anthropic Claude                                   |
//+------------------------------------------------------------------+
#property copyright "Claude MT5 Trader — built on Lewis Jackson's framework"
#property link      "https://github.com/LewisWJackson/tradingview-mcp-jackson"
#property version   "1.00"
#property strict

//--- Inputs
input bool   ALLOW_LIVE       = false;   // Set true to execute on a live account
input double MAX_RISK_PCT     = 1.0;     // Max % of balance to risk per trade
input double MAX_DAILY_LOSS   = 3.0;     // Kill switch: halt if daily loss exceeds this %
input int    CHECK_EVERY_MS   = 2000;    // Signal polling interval (milliseconds)

//--- State
string   SIGNAL_FILE = "";
double   day_start_equity = 0;
datetime last_signal_time = 0;

//+------------------------------------------------------------------+
int OnInit()
{
   // Signal file lives in the MT5 Files folder so the EA can access it
   // The Python bridge writes to the same path via FILE_COMMON
   SIGNAL_FILE = "claude_pending_signal.json";
   day_start_equity = AccountInfoDouble(ACCOUNT_EQUITY);
   EventSetMillisecondTimer(CHECK_EVERY_MS);

   Print("ClaudeSignalEA v1.0 started");
   Print("ALLOW_LIVE=", ALLOW_LIVE,
         "  MAX_RISK_PCT=", MAX_RISK_PCT, "%",
         "  MAX_DAILY_LOSS=", MAX_DAILY_LOSS, "%");
   Print("Signal file: ", TerminalInfoString(TERMINAL_DATA_PATH), "\\MQL5\\Files\\", SIGNAL_FILE);
   Print("Polling every ", CHECK_EVERY_MS, "ms");

   if(!ALLOW_LIVE && AccountInfoInteger(ACCOUNT_TRADE_MODE) != ACCOUNT_TRADE_MODE_DEMO)
      Print("WARNING: Live account detected but ALLOW_LIVE=false. Signals will be ignored.");

   return INIT_SUCCEEDED;
}

//+------------------------------------------------------------------+
void OnTimer()
{
   //--- Kill switch: check daily loss
   double equity = AccountInfoDouble(ACCOUNT_EQUITY);
   double daily_loss_pct = (day_start_equity - equity) / day_start_equity * 100.0;
   if(daily_loss_pct >= MAX_DAILY_LOSS)
   {
      static bool kill_logged = false;
      if(!kill_logged)
      {
         Print("KILL SWITCH ACTIVE: Daily loss ", DoubleToString(daily_loss_pct, 2),
               "% has reached the limit of ", MAX_DAILY_LOSS, "%. No new trades until tomorrow.");
         kill_logged = true;
      }
      return;
   }

   //--- Live account guard
   if(!ALLOW_LIVE && AccountInfoInteger(ACCOUNT_TRADE_MODE) != ACCOUNT_TRADE_MODE_DEMO)
      return;

   //--- Read signal file
   if(!FileIsExist(SIGNAL_FILE, FILE_COMMON))
      return;

   int fh = FileOpen(SIGNAL_FILE, FILE_READ | FILE_TXT | FILE_COMMON);
   if(fh == INVALID_HANDLE)
      return;

   string content = "";
   while(!FileIsEnding(fh))
      content += FileReadString(fh);
   FileClose(fh);

   if(StringLen(content) == 0)
      return;

   //--- Parse fields
   string symbol    = ExtractField(content, "symbol");
   string direction = ExtractField(content, "direction");
   string status    = ExtractField(content, "status");
   string ts        = ExtractField(content, "timestamp");
   double volume    = StringToDouble(ExtractField(content, "volume"));
   double sl        = StringToDouble(ExtractField(content, "sl"));
   double tp        = StringToDouble(ExtractField(content, "tp"));
   string comment   = ExtractField(content, "comment");

   //--- Only process pending signals
   if(status != "pending")
      return;

   //--- Basic validation
   if(symbol == "" || volume <= 0 || (direction != "BUY" && direction != "SELL"))
   {
      Print("Invalid signal — skipping: ", content);
      MarkSignalDone("invalid");
      return;
   }

   //--- Risk check: don't exceed MAX_RISK_PCT
   double balance    = AccountInfoDouble(ACCOUNT_BALANCE);
   double max_risk   = balance * MAX_RISK_PCT / 100.0;
   double tick_val   = SymbolInfoDouble(symbol, SYMBOL_TRADE_TICK_VALUE);
   double tick_size  = SymbolInfoDouble(symbol, SYMBOL_TRADE_TICK_SIZE);
   double price      = (direction == "BUY")
                       ? SymbolInfoDouble(symbol, SYMBOL_ASK)
                       : SymbolInfoDouble(symbol, SYMBOL_BID);

   if(sl > 0 && tick_val > 0 && tick_size > 0)
   {
      double sl_distance  = MathAbs(price - sl);
      double sl_ticks     = sl_distance / tick_size;
      double risk_amount  = sl_ticks * tick_val * volume;
      if(risk_amount > max_risk)
      {
         Print("Signal rejected: risk ", DoubleToString(risk_amount, 2),
               " exceeds max ", DoubleToString(max_risk, 2));
         MarkSignalDone("rejected-risk-limit");
         return;
      }
   }

   //--- Place order
   MqlTradeRequest req = {};
   MqlTradeResult  res = {};
   req.action       = TRADE_ACTION_DEAL;
   req.symbol       = symbol;
   req.type         = (direction == "BUY") ? ORDER_TYPE_BUY : ORDER_TYPE_SELL;
   req.volume       = volume;
   req.sl           = sl;
   req.tp           = tp;
   req.comment      = (comment != "") ? comment : "claude-signal";
   req.magic        = 20260101;
   req.price        = price;
   req.deviation    = 10;
   req.type_filling = ORDER_FILLING_IOC;

   bool ok = OrderSend(req, res);

   if(ok && res.retcode == TRADE_RETCODE_DONE)
   {
      Print("✓ Order executed: ", direction, " ", volume, " ", symbol,
            " @ ", price, "  SL=", sl, "  TP=", tp,
            "  ticket=", res.deal);
      MarkSignalDone("executed");
   }
   else
   {
      Print("✗ Order FAILED: retcode=", res.retcode,
            "  comment=", res.comment,
            "  signal=", symbol, " ", direction, " ", volume);
      MarkSignalDone("failed-" + IntegerToString(res.retcode));
   }
}

//+------------------------------------------------------------------+
string ExtractField(string json, string key)
{
   string search = "\"" + key + "\"";
   int pos = StringFind(json, search);
   if(pos < 0) return "";
   pos = StringFind(json, ":", pos) + 1;
   while(StringGetCharacter(json, pos) == ' ') pos++;
   bool is_str = StringGetCharacter(json, pos) == '"';
   if(is_str) pos++;
   int comma = StringFind(json, ",", pos);
   int brace = StringFind(json, "}", pos);
   int end   = is_str ? StringFind(json, "\"", pos)
                      : ((comma > 0 && (brace < 0 || comma < brace)) ? comma : brace);
   if(end < 0) end = StringLen(json);
   return StringSubstr(json, pos, end - pos);
}

//+------------------------------------------------------------------+
void MarkSignalDone(string new_status)
{
   int fh = FileOpen(SIGNAL_FILE, FILE_READ | FILE_TXT | FILE_COMMON);
   if(fh == INVALID_HANDLE) return;
   string content = "";
   while(!FileIsEnding(fh)) content += FileReadString(fh);
   FileClose(fh);
   StringReplace(content, "\"status\": \"pending\"", "\"status\": \"" + new_status + "\"");
   fh = FileOpen(SIGNAL_FILE, FILE_WRITE | FILE_TXT | FILE_COMMON);
   if(fh == INVALID_HANDLE) return;
   FileWriteString(fh, content);
   FileClose(fh);
}

//+------------------------------------------------------------------+
void OnDeinit(const int reason)
{
   EventKillTimer();
   Print("ClaudeSignalEA stopped. Reason: ", reason);
}
