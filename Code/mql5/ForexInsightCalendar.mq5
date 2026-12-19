//+------------------------------------------------------------------+
//| ForexInsightCalendar.mq5                                         |
//| MT5 service: exports the terminal's economic calendar for Forex  |
//| Insight. The MetaTrader5 Python package can't read the calendar, |
//| so this writes the coming days to a JSON file in the common data |
//| folder (Terminal\Common\Files\ForexInsight\calendar.json) every  |
//| few minutes. It reads data only and never trades.                |
//+------------------------------------------------------------------+
#property service
#property copyright "mustajab SOLUTIONS - Forex Insight"
#property version   "1.00"
#property description "Exports the economic calendar for the Forex Insight taskbar app."

input int DaysBack   = 1;    // days before today to include
input int DaysAhead  = 9;    // days after today to include
input int EverySecs  = 300;  // how often to refresh the file

#define OUT_DIR  "ForexInsight"
#define OUT_FILE "ForexInsight\\calendar.json"
#define TMP_FILE "ForexInsight\\calendar.tmp"

string JsonEscape(string s)
  {
   StringReplace(s, "\\", "\\\\");
   StringReplace(s, "\"", "\\\"");
   StringReplace(s, "\r", " ");
   StringReplace(s, "\n", " ");
   StringReplace(s, "\t", " ");
   return s;
  }

string FormatValue(const double v, const MqlCalendarEvent &ev)
  {
   string suffix = "";
   switch(ev.multiplier)
     {
      case CALENDAR_MULTIPLIER_THOUSANDS: suffix = "K"; break;
      case CALENDAR_MULTIPLIER_MILLIONS:  suffix = "M"; break;
      case CALENDAR_MULTIPLIER_BILLIONS:  suffix = "B"; break;
      case CALENDAR_MULTIPLIER_TRILLIONS: suffix = "T"; break;
      default: break;
     }
   string unit = "";
   if(ev.unit == CALENDAR_UNIT_PERCENT)
      unit = "%";
   return DoubleToString(v, (int)ev.digits) + suffix + unit;
  }

string Impact(const MqlCalendarEvent &ev)
  {
   if(ev.type == CALENDAR_TYPE_HOLIDAY)
      return "Holiday";
   switch(ev.importance)
     {
      case CALENDAR_IMPORTANCE_HIGH:     return "High";
      case CALENDAR_IMPORTANCE_MODERATE: return "Medium";
      default:                           return "Low";
     }
  }

bool Export()
  {
   // Calendar times are in trade-server time; convert them to UTC.
   datetime server = TimeTradeServer();
   datetime gmt    = TimeGMT();
   long offset = (long)MathRound((double)(server - gmt) / 1800.0) * 1800;

   datetime day0 = server - (server % 86400);
   datetime from = day0 - DaysBack * 86400;
   datetime to   = day0 + (DaysAhead + 1) * 86400;

   MqlCalendarValue values[];
   ResetLastError();
   int n = CalendarValueHistory(values, from, to, NULL, NULL);
   if(n < 0)
     {
      PrintFormat("Forex Insight calendar: CalendarValueHistory failed, error %d", GetLastError());
      return false;
     }

   FolderCreate(OUT_DIR, FILE_COMMON);
   int h = FileOpen(TMP_FILE, FILE_WRITE | FILE_TXT | FILE_ANSI | FILE_COMMON);
   if(h == INVALID_HANDLE)
     {
      PrintFormat("Forex Insight calendar: can't write %s, error %d", TMP_FILE, GetLastError());
      return false;
     }
   FileWriteString(h, StringFormat("{\"generated_utc\":%I64d,\"from_utc\":%I64d,\"to_utc\":%I64d,\"items\":[",
                                   (long)gmt, (long)from - offset, (long)to - offset));
   int written = 0;
   for(int i = 0; i < n; i++)
     {
      MqlCalendarEvent ev;
      MqlCalendarCountry co;
      if(!CalendarEventById(values[i].event_id, ev) || !CalendarCountryById(ev.country_id, co))
         continue;
      string forecast = values[i].HasForecastValue() ? FormatValue(values[i].GetForecastValue(), ev) : "";
      string previous = values[i].HasPreviousValue() ? FormatValue(values[i].GetPreviousValue(), ev) : "";
      string actual   = values[i].HasActualValue()   ? FormatValue(values[i].GetActualValue(), ev)   : "";
      string row = StringFormat("%s{\"utc\":%I64d,\"currency\":\"%s\",\"impact\":\"%s\",\"title\":\"%s\","
                                "\"forecast\":\"%s\",\"previous\":\"%s\",\"actual\":\"%s\",\"all_day\":%s}",
                                written ? "," : "", (long)values[i].time - offset, co.currency, Impact(ev),
                                JsonEscape(ev.name), forecast, previous, actual,
                                ev.time_mode == CALENDAR_TIMEMODE_DATETIME ? "false" : "true");
      FileWriteString(h, row);
      written++;
     }
   FileWriteString(h, "]}");
   FileClose(h);
   if(!FileMove(TMP_FILE, FILE_COMMON, OUT_FILE, FILE_COMMON | FILE_REWRITE))
     {
      PrintFormat("Forex Insight calendar: can't replace %s, error %d", OUT_FILE, GetLastError());
      return false;
     }
   return true;
  }

void OnStart()
  {
   Print("Forex Insight calendar service started");
   while(!IsStopped())
     {
      Export();
      for(int i = 0; i < EverySecs && !IsStopped(); i++)
         Sleep(1000);
     }
  }
//+------------------------------------------------------------------+
