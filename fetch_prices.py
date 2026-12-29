#!/usr/bin/env python3
"""Fetch public market prices and write prices.json.

Only public, whole-market data is stored. Nothing here knows which securities anyone owns.
Each section is refreshed on its own: if a source fails, the previous values are kept and the
failure is recorded under "status", so one broken source never wipes the others.
"""
import csv, datetime as dt, io, json, os, re, sys, time
import requests

OUT = os.environ.get("OUT", "prices.json")
IST = dt.timezone(dt.timedelta(hours=5, minutes=30))
NOW = dt.datetime.now(IST)
UA = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0 Safari/537.36",
      "Accept": "*/*", "Accept-Language": "en-US,en;q=0.9"}


def get(url, tries=3, timeout=40, headers=None):
    last = None
    for i in range(tries):
        try:
            r = requests.get(url, headers={**UA, **(headers or {})}, timeout=timeout)
            if r.status_code == 200 and r.content:
                return r
            last = "HTTP %s" % r.status_code
        except Exception as e:  # noqa
            last = str(e)[:120]
        time.sleep(2 + 3 * i)
    raise RuntimeError("%s: %s" % (url, last))


def num(x):
    try:
        return float(str(x).replace(",", "").strip())
    except Exception:
        return None


# ---------------------------------------------------------------- NSE: stocks, ETFs, SGBs
def parse_bhav(text):
    rd = csv.reader(io.StringIO(text))
    head = [h.strip().upper() for h in next(rd)]
    ix = {h: i for i, h in enumerate(head)}
    px, ser, date = {}, {}, None
    for row in rd:
        if len(row) < len(head):
            continue
        sym = row[ix["SYMBOL"]].strip()
        s = row[ix["SERIES"]].strip()
        c = num(row[ix["CLOSE_PRICE"]])
        if not sym or c is None or c <= 0:
            continue
        date = date or row[ix["DATE1"]].strip()
        # keep the EQ-type series if a symbol trades in several
        if sym in px and s not in ("EQ", "BE", "SM", "ST", "GB"):
            continue
        if sym in px and ser[sym] == "EQ" and s != "EQ":
            continue
        px[sym] = c
        ser[sym] = s
    return date, px, ser


def nse():
    errs = []
    for back in range(0, 8):
        d = NOW.date() - dt.timedelta(days=back)
        if d.weekday() > 4:
            continue
        stamp = d.strftime("%d%m%Y")
        for base in ("https://nsearchives.nseindia.com/products/content/",
                     "https://archives.nseindia.com/products/content/"):
            try:
                r = get(base + "sec_bhavdata_full_%s.csv" % stamp, tries=2)
                date, px, ser = parse_bhav(r.text)
                if len(px) > 1000:
                    iso = dt.datetime.strptime(date, "%d-%b-%Y").date().isoformat()
                    out = {"date": iso, "px": px, "series": ser}
                    try:  # symbol -> ISIN, best effort
                        e = get("https://nsearchives.nseindia.com/content/equities/EQUITY_L.csv", tries=2)
                        rd = csv.DictReader(io.StringIO(e.text))
                        out["isin"] = {(r2.get("SYMBOL") or "").strip(): (r2.get(" ISIN NUMBER") or r2.get("ISIN NUMBER") or "").strip()
                                       for r2 in rd}
                    except Exception as ex:  # noqa
                        out["isin"] = {}
                    return out
            except Exception as ex:  # noqa
                errs.append(str(ex)[:100])
    raise RuntimeError("no NSE bhav copy found; last errors: %s" % errs[-2:])


# ---------------------------------------------------------------- AMFI mutual fund NAVs
def parse_amfi(text):
    """Header driven, so it copes with columns being added (e.g. Plan, Option)."""
    mf, isin = {}, {}
    latest = ""
    ix = None
    for line in text.splitlines():
        p = [c.strip() for c in line.split(";")]
        if p and p[0].lower().startswith("scheme code"):
            ix = {h.lower(): i for i, h in enumerate(p)}
            continue
        if ix is None or len(p) < 6 or not p[0].isdigit():
            continue
        try:
            i_nav = next(i for h, i in ix.items() if h.startswith("net asset value"))
            i_dt = ix["date"]
        except (StopIteration, KeyError):
            continue
        if len(p) <= max(i_nav, i_dt):
            continue
        nav = num(p[i_nav])
        if nav is None:
            continue
        code, d = p[0], p[i_dt]
        mf[code] = [nav, d]
        for h, i in ix.items():
            if h.startswith("isin") and i < len(p):
                k = p[i]
                if k and k != "-":
                    isin[k] = code
        try:
            dd = dt.datetime.strptime(d, "%d-%b-%Y").date().isoformat()
            latest = max(latest, dd)
        except Exception:
            pass
    return latest, mf, isin


def amfi():
    errs = []
    for url in ("https://www.amfiindia.com/spages/NAVAll.txt",
                "https://portal.amfiindia.com/spages/NAVAll.txt"):
        try:
            txt = get(url).text
            latest, mf, isin = parse_amfi(txt)
            if len(mf) > 5000:
                return {"date": latest, "mf": mf, "isin": isin}
            errs.append("%s: parsed %d schemes from %d chars, starts %r" % (url, len(mf), len(txt), txt[:120]))
        except Exception as ex:  # noqa
            errs.append(str(ex)[:100])
    raise RuntimeError("AMFI NAV file not available: %s" % errs[-2:])


# ---------------------------------------------------------------- NPS NAVs
def parse_nps(text):
    """NPS Trust NAV report: tab separated with SCHEME NAME, SCHEME ID, DATE OF NAV, NAV VALUE."""
    rd = csv.reader(io.StringIO(text), delimiter="\t")
    out, date, ix = {}, "", None
    for row in rd:
        cells = [c.strip().strip('"') for c in row]
        up = [c.upper() for c in cells]
        if ix is None:
            if "SCHEME ID" in up and "NAV VALUE" in up:
                ix = {h: i for i, h in enumerate(up)}
            continue
        if len(cells) <= max(ix["SCHEME ID"], ix["NAV VALUE"]):
            continue
        nav = num(cells[ix["NAV VALUE"]])
        sid = cells[ix["SCHEME ID"]]
        if nav is None or nav <= 0 or not sid:
            continue
        name = cells[ix["SCHEME NAME"]] if "SCHEME NAME" in ix else ""
        d = cells[ix["DATE OF NAV"]] if "DATE OF NAV" in ix else ""
        out[sid.upper()] = [nav, name, d]
        date = max(date, d[:10])
    return date, out


def nps():
    errs = []
    for url in ("https://npstrust.org.in/nav-report-excel",):
        try:
            r = get(url, tries=3)
            date, out = parse_nps(r.content.decode("utf-8", "replace"))
            if len(out) > 20:
                return {"date": date, "nav": out}
            errs.append("%s: parsed %d schemes, starts %r" % (url, len(out), r.text[:150]))
        except Exception as ex:  # noqa
            errs.append(str(ex)[:150])
    raise RuntimeError("NPS NAV report not available: %s" % errs[-2:])


# ---------------------------------------------------------------- foreign stocks and FX
# A general basket of widely held tickers. Nothing here indicates what anyone holds.
BASKET = {
    "D05.SI": "DBS Group Holdings", "O39.SI": "OCBC", "U11.SI": "UOB", "Z74.SI": "Singtel",
    "AAPL": "Apple", "MSFT": "Microsoft", "GOOGL": "Alphabet", "AMZN": "Amazon", "NVDA": "Nvidia",
    "META": "Meta", "TSLA": "Tesla", "BRK-B": "Berkshire Hathaway", "JPM": "JPMorgan", "V": "Visa",
    "KO": "Coca-Cola", "TSM": "TSMC", "9988.HK": "Alibaba HK", "0700.HK": "Tencent",
}
FX = {"SGD": "SGDINR=X", "USD": "USDINR=X", "HKD": "HKDINR=X"}


def yahoo(sym):
    r = get("https://query1.finance.yahoo.com/v8/finance/chart/%s?range=5d&interval=1d" % sym, tries=2)
    m = r.json()["chart"]["result"][0]
    meta = m["meta"]
    px = meta.get("regularMarketPrice")
    ts = meta.get("regularMarketTime")
    return px, meta.get("currency"), (dt.datetime.fromtimestamp(ts, dt.timezone.utc).date().isoformat() if ts else "")


def investing_dbs():
    """DBS from investing.com (the source the user asked for). Often blocks automated requests."""
    r = get("https://www.investing.com/equities/dbs-group-holdings", tries=2)
    m = re.search(r'data-test="instrument-price-last"[^>]*>([\d.,]+)<', r.text)
    if not m:
        raise RuntimeError("price element not found on investing.com page")
    return num(m.group(1))


def foreign():
    px, notes = {}, []
    for sym in BASKET:
        try:
            p, cur, d = yahoo(sym)
            if p:
                px[sym] = {"px": p, "cur": cur, "date": d, "src": "yahoo"}
        except Exception as ex:  # noqa
            notes.append("%s: %s" % (sym, str(ex)[:60]))
    try:  # investing.com for DBS wins when it works
        v = investing_dbs()
        if v and "D05.SI" in px and abs(v / px["D05.SI"]["px"] - 1) < 0.15:
            px["D05.SI"].update(px=v, src="investing.com")
        elif v and "D05.SI" not in px:
            px["D05.SI"] = {"px": v, "cur": "SGD", "date": NOW.date().isoformat(), "src": "investing.com"}
    except Exception as ex:  # noqa
        notes.append("investing.com DBS: %s" % str(ex)[:80])
    fx = {}
    for cur, sym in FX.items():
        try:
            fx[cur] = yahoo(sym)[0]
        except Exception as ex:  # noqa
            notes.append("fx %s: %s" % (cur, str(ex)[:60]))
    if not px or "SGD" not in fx:
        raise RuntimeError("no foreign prices or SGD rate; %s" % notes[:3])
    return {"date": max(v["date"] for v in px.values() if v["date"]), "px": px, "fx": fx, "notes": notes}


# ---------------------------------------------------------------- EPF / PPF rates (month end)
def rates():
    r = json.load(open("rates.json"))
    r["checked"] = NOW.date().isoformat()
    return r


# ---------------------------------------------------------------- main
def main():
    try:
        old = json.load(open(OUT))
    except Exception:
        old = {}
    out = {k: v for k, v in old.items() if k not in ("generated", "status")}
    status = {}
    jobs = [("nse", nse), ("amfi", amfi), ("nps", nps), ("foreign", foreign)]
    last_day = (NOW.date() + dt.timedelta(days=1)).day == 1
    if last_day or "rates" not in out:
        jobs.append(("rates", rates))
    for name, fn in jobs:
        try:
            out[name] = fn()
            status[name] = {"ok": True, "date": out[name].get("date", out[name].get("checked"))}
            print("OK  ", name, status[name]["date"])
        except Exception as ex:  # noqa
            status[name] = {"ok": False, "error": str(ex)[:300],
                            "kept_date": (old.get(name) or {}).get("date")}
            print("FAIL", name, ex, file=sys.stderr)
    out["generated"] = NOW.isoformat(timespec="seconds")
    out["status"] = status
    with open(OUT, "w") as f:
        json.dump(out, f, separators=(",", ":"))
    print("wrote", OUT, os.path.getsize(OUT), "bytes")
    # fail the workflow only if nothing at all was refreshed
    if not any(s["ok"] for s in status.values()):
        sys.exit(1)


if __name__ == "__main__":
    main()
