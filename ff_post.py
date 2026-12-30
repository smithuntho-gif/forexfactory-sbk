"""Post today's Forex Factory red-folder news + bank holidays to Discord.

All times are shown in India time (IST, Asia/Kolkata).

The post covers the whole forex trading day, not just the IST calendar day:
it runs until the market close (New York 5pm), which is about 3:30am IST the
next morning (2:30am when the US is on summer time). So late-night news such
as FOMC at 12:30am IST is included in the same morning's post.

Main source: Forex Factory's calendar feed. If the feed can't be reached, it
falls back to a screenshot of the Forex Factory "today" page and says that
after-midnight news may be missing.
"""
import datetime as dt
import html
import json
import os
import sys
import time
from zoneinfo import ZoneInfo

import requests
from playwright.sync_api import sync_playwright

WEBHOOK = os.environ["DISCORD_WEBHOOK_URL"]
TZ = ZoneInfo("Asia/Kolkata")
NY = ZoneInfo("America/New_York")   # only used to find the market close time
TODAY = dt.datetime.now(TZ)
D = TODAY.date()
# Forex day = previous market close -> today's market close (NY 5pm, DST handled automatically).
WIN_END = dt.datetime.combine(D, dt.time(17, 0), NY)
WIN_START = WIN_END - dt.timedelta(days=1)
FEED = "https://nfs.faireconomy.media/ff_calendar_thisweek.json"
OUT = "calendar.png"
UA = ("Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/129.0.0.0 Safari/537.36")


def hm(t):
    return t.strftime("%-I:%M%p").lower()


# ---------------------------------------------------------------- feed (main)

def fetch_feed():
    last = None
    for attempt in range(3):
        try:
            r = requests.get(FEED, headers={"User-Agent": UA}, timeout=30)
            r.raise_for_status()
            return r.json()
        except Exception as ex:
            last = ex
            time.sleep(10 * (attempt + 1))
    raise last


def pick_rows(data):
    """Red news + holidays inside today's forex day, holidays first, then by time."""
    rows = []
    for e in data:
        if e.get("impact") not in ("High", "Holiday"):
            continue
        t = dt.datetime.fromisoformat(e["date"]).astimezone(TZ)
        if WIN_START <= t < WIN_END:
            rows.append((t, e))
    rows.sort(key=lambda x: (x[1]["impact"] != "Holiday", x[0]))
    return rows


def render_html(rows):
    esc = lambda s: html.escape(str(s or ""))
    end_ist = WIN_END.astimezone(TZ)
    trs, crossed = "", False
    for t, e in rows:
        if e["impact"] == "Holiday":
            when = "All Day"
            icon, cls = "#9aa0a6", ""
        else:
            if t.date() != D and not crossed:
                crossed = True
                trs += (f"<tr class=sep><td colspan=7>After midnight &middot; {t:%a %b %-d} "
                        f"&middot; still before market close</td></tr>")
            when = hm(t) + ("" if t.date() == D else f" {t:%a}")
            icon = "#d1252a"
            cls = " class=past" if t < TODAY else ""
        trs += (f"<tr{cls}><td>{when}</td><td>{esc(e['country'])}</td>"
                f"<td><span style='display:inline-block;width:18px;height:14px;background:{icon}'></span></td>"
                f"<td class=t>{esc(e['title'])}</td><td></td><td>{esc(e.get('forecast'))}</td>"
                f"<td>{esc(e.get('previous'))}</td></tr>")
    if not trs:
        trs = "<tr><td colspan=7 style='text-align:center;padding:16px'>No red news or holidays before market close</td></tr>"
    title = (f"{D:%a %b %-d} &middot; Red news &amp; holidays until market close "
             f"({hm(end_ist)} {end_ist:%a}) &middot; all times IST")
    return f"""<html><body style='margin:0;font-family:Verdana,Arial,sans-serif;font-size:15px'>
    <div id=card style='display:inline-block'>
    <div style='background:#2c3e70;color:#fff;padding:10px 14px;font-weight:bold'>{title}</div>
    <table style='border-collapse:collapse;width:1000px;background:#f3f4f8'>
    <tr style='background:#7a8bb8;color:#fff'><th>Time (IST)</th><th>Currency</th><th>Impact</th><th style='text-align:left'></th><th>Actual</th><th>Forecast</th><th>Previous</th></tr>
    {trs}</table></div>
    <style>td,th{{padding:10px 14px;border-bottom:1px solid #dde0e8;text-align:center}} td.t{{text-align:left}}
    tr.sep td{{background:#fde7c8;color:#8a4b00;font-weight:bold;text-align:left;padding:7px 14px}}
    tr.past td{{color:#9aa0a6}}</style>
    </body></html>"""


def draw_from_feed(pw, rows):
    browser = pw.chromium.launch()
    page = browser.new_page(viewport={"width": 1000, "height": 300})
    page.set_content(render_html(rows))
    page.query_selector("#card").screenshot(path=OUT)
    browser.close()


def late_night_summary(rows):
    """One text line per after-midnight time slot, so it shows in the notification too."""
    slots = {}
    for t, e in rows:
        if e["impact"] == "High" and t.date() != D:
            slots.setdefault(t, []).append(f"{e['country']} {e['title']}")
    return [f"\u2022 **{hm(t)} {t:%a}** \u2014 {', '.join(v)}" for t, v in sorted(slots.items())]


# ------------------------------------------------- Forex Factory page (fallback)

FILTER_JS = r"""
() => {
  const rows = [...document.querySelectorAll('tr.calendar__row')];
  let kept = 0;
  for (const r of rows) {
    if (r.classList.contains('calendar__row--day-breaker')) continue;
    const icon = r.querySelector('.calendar__impact span');
    const cls = icon ? icon.className : '';
    const keep = /impact-red|impact-gra|holiday/i.test(cls);
    if (keep) { kept++; } else { r.style.display = 'none'; }
  }
  document.querySelectorAll('header, footer, .sidebar, #flexBox_flex_minicalendar, .calendar__options')
    .forEach(e => e.style.display = 'none');
  return kept;
}
"""


def screenshot_forexfactory(pw):
    browser = pw.chromium.launch(args=["--disable-blink-features=AutomationControlled"])
    ctx = browser.new_context(user_agent=UA, timezone_id="Asia/Kolkata",
                              viewport={"width": 1280, "height": 1400}, locale="en-US")
    page = ctx.new_page()
    page.add_init_script("Object.defineProperty(navigator,'webdriver',{get:()=>undefined})")
    page.goto("https://www.forexfactory.com/calendar?day=today", wait_until="domcontentloaded", timeout=60000)
    try:
        page.wait_for_selector("table.calendar__table", timeout=25000)
    except Exception:
        browser.close()
        return None
    kept = page.evaluate(FILTER_JS)
    page.query_selector("table.calendar__table").screenshot(path=OUT)
    browser.close()
    return kept


# ------------------------------------------------------------------------ main

def main():
    end_ist = WIN_END.astimezone(TZ)
    note = (f"**Red news & holidays \u2014 {D:%a %b %-d}** \u00b7 until market close "
            f"({hm(end_ist)} {end_ist:%a}) \u00b7 all times IST")
    with sync_playwright() as pw:
        try:
            rows = pick_rows(fetch_feed())
            draw_from_feed(pw, rows)
            kept, source = len(rows), "feed"
            late = late_night_summary(rows)
            if late:
                note += "\n\u26a0\ufe0f **After midnight:**\n" + "\n".join(late)
        except Exception as ex:
            print("Feed failed, falling back to Forex Factory page:", ex)
            kept, source = screenshot_forexfactory(pw), "forexfactory"
            if kept is None:
                print("Forex Factory page blocked too; nothing to post.")
                sys.exit(1)
            note += ("\n\u26a0\ufe0f Calendar feed unavailable \u2014 this shows Forex Factory's page for today "
                     "only, so news after 12:00am may be missing.")
    if kept == 0:
        note += "\nNo red news or bank holidays before market close."
    # Tag @everyone so every member gets a notification.
    note = "@everyone\n" + note
    payload = {"username": "forex-factory", "content": note,
               "allowed_mentions": {"parse": ["everyone"]}}
    with open(OUT, "rb") as f:
        r = requests.post(WEBHOOK, data={"payload_json": json.dumps(payload)},
                          files={"files[0]": ("calendar.png", f, "image/png")}, timeout=30)
    print("source:", source, "rows:", kept, "window IST:", WIN_START.astimezone(TZ), "->", end_ist,
          "discord:", r.status_code)
    if r.status_code >= 300:
        print(r.text)
        sys.exit(1)


if __name__ == "__main__":
    main()
