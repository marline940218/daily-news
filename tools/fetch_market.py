# -*- coding: utf-8 -*-
"""每日市場數據一鍵抓取（只抓官方/交易所一手資料，不需要 AI）。

用法：
    python fetch_market.py            # 抓今天
    python fetch_market.py 20261208   # 抓指定日期

輸出（同資料夾的 out/）：
    market-YYYYMMDD.json   完整數據
    market.js              給網頁用（window.MKT = {...}）
    summary-YYYYMMDD.txt   精簡文字摘要（給排程讀，省 token）

某些資料公布時間較晚（法人約 15:00–16:30、融資券約 21:00），
當天還沒公布時會自動改用前一個交易日，並在資料上標註日期。
"""
import csv, io, json, math, os, re, subprocess, sys, time, urllib.parse
from datetime import date, datetime, timedelta

UA = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64)", "Accept": "application/json,text/csv,text/html,*/*"}
HERE = os.path.dirname(os.path.abspath(__file__))
OUT = os.path.join(HERE, "out")
CACHE = os.path.join(HERE, "cache")
os.makedirs(OUT, exist_ok=True)
os.makedirs(CACHE, exist_ok=True)
ERR = []


def get(url, data=None, enc="utf-8", tries=2, plain=False):
    """用系統內建的 curl 下載（正常驗證憑證）。"""
    cmd = ["curl", "-s", "-L", "--fail", "-m", "25", "-A", UA["User-Agent"], "-H", "Accept: " + UA["Accept"], url]
    if plain:  # 用 curl 自己的身分（FRED 會擋偽裝成瀏覽器的請求）
        cmd = ["curl", "-s", "-L", "--fail", "-m", "25", url]
    if data:
        cmd[1:1] = ["--data", urllib.parse.urlencode(data)]
    for i in range(tries):
        try:
            r = subprocess.run(cmd, capture_output=True, timeout=40)
            if r.returncode == 0 and r.stdout:
                return r.stdout.decode(enc, errors="ignore")
            last = RuntimeError(f"curl exit {r.returncode}")
        except Exception as e:  # noqa
            last = e
        time.sleep(1.5)
    raise last


def getj(url, **kw):
    return json.loads(get(url, **kw))


def safe(name):
    def deco(fn):
        def run(*a, **k):
            try:
                return fn(*a, **k)
            except Exception as e:  # noqa
                ERR.append(f"{name}: {type(e).__name__} {e}"[:200])
                return None
        return run
    return deco


def num(s):
    s = re.sub(r"<[^>]+>", "", str(s)).replace(",", "").replace("+", "").strip()
    try:
        return float(s)
    except ValueError:
        return None


def sign_of(cell):
    c = str(cell)
    return -1 if "green" in c or c.strip().startswith("-") else (1 if "red" in c or "+" in c else 0)


def tick(p):
    return 0.01 if p < 10 else 0.05 if p < 50 else 0.1 if p < 100 else 0.5 if p < 500 else 1 if p < 1000 else 5


def limit_price(prev, up):
    x = prev * (1.1 if up else 0.9)
    t = tick(x)
    v = math.floor(x / t + 1e-9) * t if up else math.ceil(x / t - 1e-9) * t
    return round(v, 2)


def roc(d):  # 20261208 -> 115/12/08
    return f"{int(d[:4]) - 1911}/{d[4:6]}/{d[6:]}"


def twse(path, **params):
    params["response"] = "json"
    return getj(f"https://www.twse.com.tw/rwd/zh/{path}?" + urllib.parse.urlencode(params))


# ---------------------------------------------------------------- 交易日
@safe("trading_days")
def trading_days(d):
    """回傳本月與上月的交易日清單（含加權指數），由證交所 FMTQIK 取得。"""
    rows = []
    first = date(int(d[:4]), int(d[4:6]), 1)
    prev = (first - timedelta(days=1)).strftime("%Y%m%d")
    for q in (prev, d):
        j = twse("afterTrading/FMTQIK", date=q)
        for r in j.get("data", []):
            y, m, dd = r[0].split("/")
            rows.append({"date": f"{int(y) + 1911}{m}{dd}", "value": num(r[2]), "vol": num(r[1]),
                         "index": num(r[4]), "chg": num(r[5])})
    return rows


def with_fallback(days, d, fn):
    """先試當天，沒資料就往前一個交易日。"""
    cands = [x["date"] for x in days if x["date"] <= d][::-1][:3] if days else [d]
    for q in cands:
        r = fn(q)
        if r:
            return r
    return None


# ---------------------------------------------------------------- 台股（證交所）
def industry_map():
    p = os.path.join(CACHE, "industry.json")
    if os.path.exists(p) and time.time() - os.path.getmtime(p) < 7 * 86400:
        return json.load(open(p, encoding="utf-8"))
    names = {"01": "水泥", "02": "食品", "03": "塑膠", "04": "紡織纖維", "05": "電機機械", "06": "電器電纜", "08": "玻璃陶瓷",
             "09": "造紙", "10": "鋼鐵", "11": "橡膠", "12": "汽車", "14": "建材營造", "15": "航運", "16": "觀光餐旅",
             "17": "金融保險", "18": "貿易百貨", "19": "綜合", "20": "其他", "21": "化學", "22": "生技醫療", "23": "油電燃氣",
             "24": "半導體", "25": "電腦及週邊設備", "26": "光電", "27": "通信網路", "28": "電子零組件", "29": "電子通路",
             "30": "資訊服務", "31": "其他電子", "35": "綠能環保", "36": "數位雲端", "37": "運動休閒", "38": "居家生活"}
    m = {}
    for c in getj("https://openapi.twse.com.tw/v1/opendata/t187ap03_L"):
        m[c["公司代號"]] = names.get(c["產業別"], c["產業別"])
    json.dump(m, open(p, "w", encoding="utf-8"), ensure_ascii=False)
    return m


@safe("twse_market")
def twse_market(d):
    j = twse("afterTrading/MI_INDEX", date=d, type="ALLBUT0999")
    if j.get("stat") != "OK":
        return None
    tabs = {t.get("title", ""): t for t in j.get("tables", []) if t.get("title")}
    out = {"date": d}
    for title, t in tabs.items():
        if "價格指數(臺灣證券交易所)" in title:
            out["indices"] = [[r[0], num(r[1]), sign_of(r[2]) * (num(r[3]) or 0), num(r[4])] for r in t["data"]]
        if "漲跌證券數合計" in title:
            for r in t["data"]:
                m = re.match(r"([\d,]+)\((\d+)\)", r[2] or "")
                if r[0].startswith("上漲") and m:
                    out["up"], out["limit_up_n"] = int(m.group(1).replace(",", "")), int(m.group(2))
                elif r[0].startswith("下跌") and m:
                    out["down"], out["limit_down_n"] = int(m.group(1).replace(",", "")), int(m.group(2))
                elif r[0].startswith("持平"):
                    out["flat"] = int(r[2].replace(",", ""))
    stocks = next((t for k, t in tabs.items() if "每日收盤行情" in k), None)
    ind = industry_map() or {}
    lu, ld, rows = [], [], []
    for r in stocks["data"] if stocks else []:
        code, name = r[0], r[1]
        close, ch = num(r[8]), num(r[10])
        if not close or ch is None:
            continue
        s = sign_of(r[9])
        prev = round(close - s * ch, 2)
        common = len(code) == 4 and code.isdigit()
        val = (num(r[4]) or 0) / 1e8
        pct = s * ch / prev * 100 if prev else 0
        rows.append([code, name.strip(), close, round(s * ch, 2), round(pct, 2), round(val, 2), common])
        if common and prev > 0:
            item = [code, name.strip(), close, round(pct, 2), ind.get(code, "其他"), round(val, 2)]
            if s > 0 and close == limit_price(prev, True):
                lu.append(item)
            if s < 0 and close == limit_price(prev, False):
                ld.append(item)
    out["limit_up"], out["limit_down"] = lu, ld
    out["top_value"] = [x[:6] for x in sorted([x for x in rows if x[6]], key=lambda x: -x[5])[:15]]
    out["top_gain"] = [x[:6] for x in sorted([x for x in rows if x[6] and x[5] >= 1], key=lambda x: -x[4])[:10]]
    out["top_loss"] = [x[:6] for x in sorted([x for x in rows if x[6] and x[5] >= 1], key=lambda x: x[4])[:10]]
    return out


@safe("sector_flow")
def sector_flow(d, prev):
    def load(q):
        j = twse("afterTrading/BFIAMU", date=q)
        return {r[0].strip(): num(r[2]) for r in j.get("data", [])} if j.get("stat") == "OK" else None
    a, b = load(d), load(prev)
    if not a:
        return None
    skip = {"電子類指數", "化學生技醫療類指數"}
    res = []
    for k, v in a.items():
        if k in skip:
            continue
        nm = k.replace("類指數", "").replace("業", "")
        res.append([nm, round(v / 1e8, 1), round((b or {}).get(k, 0) / 1e8, 1)])
    return {"date": d, "prev": prev, "rows": sorted(res, key=lambda x: -x[1])}


@safe("inst_total")
def inst_total(q):
    j = twse("fund/BFI82U", type="day", dayDate=q)
    if j.get("stat") != "OK":
        return None
    return {"date": q, "rows": [[r[0], round(num(r[3]) / 1e8, 2)] for r in j["data"]]}


@safe("inst_stocks")
def inst_stocks(q):
    j = twse("fund/T86", date=q, selectType="ALLBUT0999")
    if j.get("stat") != "OK":
        return None
    f = j["fields"]
    fi = f.index("外陸資買賣超股數(不含外資自營商)")
    ti = f.index("投信買賣超股數")
    tot = f.index("三大法人買賣超股數")
    rows = [[r[0], r[1].strip(), int(num(r[fi]) or 0), int(num(r[ti]) or 0), int(num(r[tot]) or 0)] for r in j["data"]
            if len(r[0]) == 4 and r[0].isdigit()]
    lots = lambda x: round(x / 1000)  # 張
    pick = lambda i, rev: [[r[0], r[1], lots(r[i])] for r in sorted(rows, key=lambda r: r[i], reverse=rev)[:10]]
    return {"date": q, "unit": "張", "foreign_buy": pick(2, True), "foreign_sell": pick(2, False),
            "trust_buy": pick(3, True), "trust_sell": pick(3, False)}


@safe("margin")
def margin(q):
    j = twse("marginTrading/MI_MARGN", date=q, selectType="MS")
    if j.get("stat") != "OK" or not j.get("tables"):
        return None
    t = j["tables"][0]["data"]
    res = {"date": q}
    for r in t:
        k = r[0]
        if k.startswith("融資金額"):
            res["margin_amt"] = [round(num(r[5]) / 1e5, 2), round((num(r[5]) - num(r[4])) / 1e5, 2)]  # 億
        elif k.startswith("融資"):
            res["margin_lots"] = [int(num(r[5])), int(num(r[5]) - num(r[4]))]
        elif k.startswith("融券"):
            res["short_lots"] = [int(num(r[5])), int(num(r[5]) - num(r[4]))]
    return res


@safe("sbl")
def sbl(q):
    j = twse("marginTrading/TWT93U", date=q)
    if j.get("stat") != "OK" or not j.get("data"):
        return None
    rows = []
    for r in j["data"]:
        if not (len(r[0]) == 4 and r[0].isdigit()):
            continue
        sold = num(r[9]) or 0  # 借券當日賣出
        rows.append([r[0], r[1].strip(), round(sold / 1000), round((num(r[12]) or 0) / 1000)])
    return {"date": q, "unit": "張", "top_sold": sorted(rows, key=lambda x: -x[2])[:10]}


@safe("punish")
def punish():
    return [[x["Code"], x["Name"], x["DispositionPeriod"], x["DispositionMeasures"], x["ReasonsOfDisposition"]]
            for x in getj("https://openapi.twse.com.tw/v1/announcement/punish") if x.get("Code")]


@safe("notice")
def notice():
    return [[x["Code"], x["Name"], x.get("TradingInfoForAttention", "")[:60]]
            for x in getj("https://openapi.twse.com.tw/v1/announcement/notice") if x.get("Code")]


@safe("mops")
def mops(d):
    want = {roc(d).replace("/", ""), roc((datetime.strptime(d, "%Y%m%d") - timedelta(days=1)).strftime("%Y%m%d")).replace("/", "")}
    out = []
    for x in getj("https://openapi.twse.com.tw/v1/opendata/t187ap04_L"):
        subj = (x.get("主旨 ") or x.get("主旨") or "").strip()
        if (x.get("發言日期") or "") >= min(want) and not re.search(r"代子公司|取得.*使用權資產|處分.*有價證券|公司債.*付息|董事會召開日期", subj):
            out.append([x["公司代號"], x["公司名稱"], x["發言日期"], subj[:80]])
    return out[:40]


@safe("confs")
def confs(d):
    """公開資訊觀測站：上市櫃公司法人說明會（今天起 14 天內）。"""
    t0 = date.today()
    t1 = t0 + timedelta(days=14)
    months = sorted({(t0.year, t0.month), (t1.year, t1.month)})
    out = []
    for typ, mk in [("sii", "上市"), ("otc", "上櫃")]:
        for y, m in months:
            html = get("https://mopsov.twse.com.tw/mops/web/ajax_t100sb02_1",
                       data={"encodeURIComponent": 1, "step": 1, "firstin": 1, "off": 1, "TYPEK": typ,
                             "year": y - 1911, "month": f"{m:02d}", "co_id": ""})
            for tr in re.findall(r"<tr class='(?:even|odd)' data-type='body'\s*>(.*?)</tr>", html, re.S):
                td = [re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", x)).strip() for x in re.findall(r"<td[^>]*>(.*?)</td>", tr, re.S)]
                if len(td) < 6 or not re.match(r"\d{3}/\d\d/\d\d", td[2]):
                    continue
                ry, rm, rd = td[2][:9].split("/")
                day = date(int(ry) + 1911, int(rm), int(rd))
                if t0 <= day <= t1:
                    out.append([day.strftime("%Y%m%d"), td[3][:5], td[0], td[1], mk, td[5][:60]])
    out = sorted({tuple(r) for r in out})
    return [list(r) for r in out]


@safe("us_earn")
def us_earn(d):
    """Nasdaq 財報行事曆：未來 7 天、市值 300 億美元以上的美股（美東日期）。"""
    out = []
    for i in range(0, 8):
        day = date.today() + timedelta(days=i)
        if day.weekday() >= 5:
            continue
        rows = (getj(f"https://api.nasdaq.com/api/calendar/earnings?date={day:%Y-%m-%d}").get("data") or {}).get("rows") or []
        for r in rows:
            cap = num((r.get("marketCap") or "").replace("$", "")) or 0
            if cap >= 3e10:
                tm = {"time-pre-market": "盤前", "time-after-hours": "盤後"}.get(r.get("time"), "未定")
                out.append([day.strftime("%Y%m%d"), r.get("symbol", ""), r.get("name", "")[:40], tm,
                            round(cap / 1e9), r.get("fiscalQuarterEnding", ""), r.get("epsForecast", "")])
    seen, uniq = set(), []
    for r in sorted(out, key=lambda r: (r[0], -r[4], len(r[1]))):
        if (r[0], r[2]) not in seen:  # 同公司不同股別只留一筆
            seen.add((r[0], r[2])); uniq.append(r)
    return uniq


@safe("us_movers")
def us_movers():
    """Nasdaq 官方排行：成交金額前 10、那斯達克 100 漲跌幅前 5。"""
    d = getj("https://api.nasdaq.com/api/marketmovers?assetclass=stocks&exchangestatus=currentMarket&limit=100")["data"]["STOCKS"]
    def rows(k):
        return d[k]["table"]["rows"]
    def pct(x):
        return num(str(x.get("change", "")).replace("%", ""))
    def item(x):
        nm = re.split(r",? (?:Inc\b|Corporation\b|Corp\b|Common Stock|Class [A-C]\b|Ordinary Shares|American Depositary|N\.V\.|plc\b|Ltd\b|Holdings\b)", x["name"])[0]
        return [x["symbol"], nm[:30],
                num(str(x["lastSalePrice"]).replace("$", "")), num(x["lastSaleChange"]), pct(x)]
    ndx = [item(x) for x in rows("Nasdaq100Movers") if pct(x) is not None]
    return {"asof": d["Nasdaq100Movers"].get("dataAsOf", ""),
            "dollar": [item(x) for x in rows("MostActiveByDollarVolume")][:10],
            "ndx_up": sorted(ndx, key=lambda r: -r[4])[:5], "ndx_dn": sorted(ndx, key=lambda r: r[4])[:5]}


@safe("us_pcr")
def us_pcr(d):
    """Cboe 每日 Put/Call 比（近 5 個交易日，美東日期）。"""
    out, day = [], datetime.strptime(d, "%Y%m%d").date() + timedelta(days=1)
    for _ in range(12):
        if len(out) >= 5:
            break
        day -= timedelta(days=1)
        if day.weekday() >= 5:
            continue
        try:
            j = getj(f"https://cdn.cboe.com/data/us/options/market_statistics/daily/{day:%Y-%m-%d}_daily_options", tries=1)
        except Exception:  # noqa  假日沒有檔案
            continue
        r = {x["name"]: num(x["value"]) for x in j.get("ratios", [])}
        out.append([day.strftime("%Y%m%d"), r.get("TOTAL PUT/CALL RATIO"), r.get("EQUITY PUT/CALL RATIO"), r.get("INDEX PUT/CALL RATIO")])
    return out


@safe("cot")
def cot():
    """CFTC 期貨交易人持倉報告（金融期貨）：S&P 500 合併部位，近 2 週。"""
    q = ("https://publicreporting.cftc.gov/resource/gpe5-46if.json?$where=contract_market_name%20like%20"
         "'%25S%26P%20500%20Consolidated%25'&$order=report_date_as_yyyy_mm_dd%20DESC&$limit=1")
    x = getj(q)[0]
    n = lambda k: int(num(x.get(k)) or 0)
    grp = [("資產管理機構", "asset_mgr_positions", "asset_mgr"), ("槓桿基金（避險基金等）", "lev_money_positions", "lev_money"),
           ("交易商（券商、銀行）", "dealer_positions", "dealer")]
    rows = []
    for name, pos, chg in grp:
        lo, sh = n(pos + "_long" + ("_all" if chg == "dealer" else "")), n(pos + "_short" + ("_all" if chg == "dealer" else ""))
        dl, ds = n(f"change_in_{chg}_long" + ("_all" if chg == "dealer" else "")), n(f"change_in_{chg}_short" + ("_all" if chg == "dealer" else ""))
        rows.append([name, lo - sh, dl - ds])
    return {"date": x["report_date_as_yyyy_mm_dd"][:10].replace("-", ""), "oi": n("open_interest_all"), "rows": rows}


BIG = ["2330", "2317", "2454", "2308", "2382", "2881", "2882", "2891", "3711", "2412", "2303", "2357", "3231", "2345", "6669"]


def prev_market():
    """讀上一次產生的數據（GitHub Actions 用 data/market.js，本機用 out/market.js），用來算週變化。"""
    for p in (os.path.join(HERE, "..", "data", "market.js"), os.path.join(OUT, "market.js")):
        try:
            t = open(p, encoding="utf-8").read()
            return json.loads(t[t.index("{"):t.rstrip().rstrip(";").rindex("}") + 1])
        except Exception:  # noqa
            continue
    return {}


@safe("daytrade")
def daytrade(days, last):
    """證交所當日沖銷交易統計（近 5 個交易日）。"""
    out = []
    for q in [x["date"] for x in days if x["date"] <= last][-5:]:
        j = getj(f"https://www.twse.com.tw/rwd/zh/dayTrading/TWTB4U?response=json&date={q}&selectType=All")
        r = (j.get("tables") or [{}])[0].get("data") or []
        if r:
            r = r[0]
            out.append([q, num(r[1]), round((num(r[2]) or 0) / 1e8), num(r[3])])
        time.sleep(0.6)
    return out


@safe("qfii")
def qfii(days, last):
    """證交所外資及陸資持股統計：大型股外資持股比率變化。"""
    def load(q):
        j = twse("fund/MI_QFIIS", date=q, selectType="ALLBUT0999")
        return {r[0].strip(): (r[1].strip(), num(r[3]) or 0, num(r[7])) for r in j.get("data", [])}
    ds = [x["date"] for x in days if x["date"] <= last][::-1][:4]
    got = []
    for q in ds:  # 當天資料約傍晚才公布，沒有就往前找
        t = load(q)
        if t:
            got.append((q, t))
        if len(got) == 2:
            break
        time.sleep(0.5)
    (last, a), (prev, b) = got[0], got[1]
    rows = []
    for c, (n, issued, ratio) in a.items():
        if c in b and ratio is not None and b[c][2] is not None and len(c) == 4:
            rows.append([c, n, ratio, round(ratio - b[c][2], 2), issued])
    big = [r[:4] for r in rows if r[0] in BIG]
    rows = [r[:4] for r in rows if r[4] >= 1e9]
    big.sort(key=lambda r: BIG.index(r[0]))
    return {"date": last, "prev": prev, "up": sorted(rows, key=lambda r: -r[3])[:10],
            "down": sorted(rows, key=lambda r: r[3])[:10], "big": big}


@safe("tdcc")
def tdcc(old):
    """集保結算所股權分散表（每週）：千張大戶與 50 張以下散戶持股比例。"""
    t = get("https://opendata.tdcc.com.tw/getOD.ashx?id=1-5", enc="utf-8-sig")
    agg, day = {}, ""
    for line in t.splitlines()[1:]:
        f = [x.strip() for x in line.split(",")]
        if len(f) < 6 or f[1] not in BIG:
            continue
        day = f[0]
        g, pct = int(f[2]), num(f[5]) or 0
        a = agg.setdefault(f[1], [0.0, 0.0])
        if g == 15:
            a[0] += pct
        elif 1 <= g <= 8:
            a[1] += pct
    prev = {}
    po = (old or {}).get("tdcc") or {}
    if po.get("date") and po["date"] != day:
        prev = {r[0]: r for r in po.get("rows", [])}
    elif po.get("prev_rows"):
        prev = {r[0]: r for r in po["prev_rows"]}
    rows = [[c, round(agg[c][0], 2), round(agg[c][1], 2)] for c in BIG if c in agg]
    return {"date": day, "rows": rows, "prev_date": (po.get("date") if po.get("date") != day else po.get("prev_date")) or "",
            "prev_rows": list(prev.values())}


def fred_series(sid, months=30):
    start = (date.today() - timedelta(days=31 * months)).isoformat()
    rows = list(csv.reader(io.StringIO(get(FRED_URL.format(sid, start), plain=True))))[1:]
    return [(r[0], num(r[1])) for r in rows if len(r) > 1 and num(r[1]) is not None]


@safe("macro")
def macro():
    """美國總經數據（FRED，原始來源為 BLS、BEA、普查局、聯準會）。"""
    out = []
    def add(name, sid, kind, unit, src):
        try:
            v = fred_series(sid)
            if kind == "yoy":
                ser = [(v[i][0], round((v[i][1] / v[i - 12][1] - 1) * 100, 1)) for i in range(12, len(v))]
            elif kind == "mom":
                ser = [(v[i][0], round((v[i][1] / v[i - 1][1] - 1) * 100, 1)) for i in range(1, len(v))]
            elif kind == "diff":
                ser = [(v[i][0], round(v[i][1] - v[i - 1][1])) for i in range(1, len(v))]
            else:
                ser = v
            (d0, x0), (d1, x1) = ser[-2], ser[-1]
            out.append([name, x1, x0, d1, unit, src, f"https://fred.stlouisfed.org/series/{sid}"])
        except Exception as e:  # noqa
            ERR.append(f"macro {sid}: {type(e).__name__}"[:80])
    add("CPI 年增率", "CPIAUCSL", "yoy", "%", "BLS")
    add("核心 CPI 年增率", "CPILFESL", "yoy", "%", "BLS")
    add("核心 PCE 年增率", "PCEPILFE", "yoy", "%", "BEA")
    add("非農就業新增", "PAYEMS", "diff", "千人", "BLS")
    add("失業率", "UNRATE", "lvl", "%", "BLS")
    add("實質 GDP（季增年率）", "A191RL1Q225SBEA", "lvl", "%", "BEA")
    add("零售銷售月增率", "RSAFS", "mom", "%", "普查局")
    add("工業生產年增率", "INDPRO", "yoy", "%", "聯準會")
    return out


@safe("risk")
def risk():
    """信用與殖利率曲線：高收益債利差、10 年減 2 年公債利差（近 1 個月）。"""
    res = {}
    for k, sid, name in [("hy", "BAMLH0A0HYM2", "高收益債利差"), ("curve", "T10Y2Y", "10 年減 2 年公債利差")]:
        v = fred_series(sid, 2)[-23:]
        res[k] = {"name": name, "series": v, "url": f"https://fred.stlouisfed.org/series/{sid}"}
    return res


@safe("spx_month")
def spx_month():
    return fred_series("SP500", 2)[-23:]


@safe("revenue")
def revenue():
    data = getj("https://openapi.twse.com.tw/v1/opendata/t187ap05_L")
    ym = max(x["資料年月"] for x in data)
    rows = []
    for x in data:
        if x["資料年月"] != ym:
            continue
        cur = num(x["營業收入-當月營收"]) or 0
        rows.append([x["公司代號"], x["公司名稱"], x["產業別"], round(cur / 1e5, 1),
                     round(num(x["營業收入-去年同月增減(%)"]) or 0, 1), round(num(x["營業收入-上月比較增減(%)"]) or 0, 1)])
    big = [r for r in rows if r[3] >= 30]  # 月營收 30 億以上
    return {"month": f"{int(ym[:3]) + 1911}-{ym[3:]}", "count": len(rows),
            "top_yoy": sorted(big, key=lambda r: -r[4])[:10], "low_yoy": sorted(big, key=lambda r: r[4])[:10],
            "largest": sorted(rows, key=lambda r: -r[3])[:10]}


@safe("exright")
def exright(d):
    j = twse("exRight/TWT48U")
    out = []
    end = (datetime.strptime(d, "%Y%m%d") + timedelta(days=7)).strftime("%Y%m%d")
    for r in j.get("data", []):
        m = re.match(r"(\d+)年(\d+)月(\d+)日", r[0])
        if not m:
            continue
        dd = f"{int(m.group(1)) + 1911}{int(m.group(2)):02d}{int(m.group(3)):02d}"
        if d <= dd <= end:
            cash = re.sub(r"<[^>]+>", "", r[7]).strip()
            out.append([dd, r[1], r[2], r[3], cash])
    return out


@safe("top_volume")
def top_volume(d):
    j = twse("afterTrading/MI_INDEX20", date=d)
    if j.get("stat") != "OK":
        return None
    return [[r[1], r[2], round((num(r[3]) or 0) / 1000), num(r[8]), sign_of(r[9]) * (num(r[10]) or 0)] for r in j["data"]]


# ---------------------------------------------------------------- 上櫃（櫃買中心）
def tpex(path, d, **params):
    params.update(date=f"{d[:4]}/{d[4:6]}/{d[6:]}", response="json")
    return getj(f"https://www.tpex.org.tw/www/zh-tw/{path}?" + urllib.parse.urlencode(params))


@safe("tpex_index")
def tpex_index(d):
    j = tpex("afterTrading/tradingIndex", d)
    rows = j["tables"][0]["data"]
    last = rows[-1]
    y, m, dd = last[0].split("/")
    return {"date": f"{int(y) + 1911}{m}{dd}", "index": num(last[4]), "chg": num(last[5]),
            "value": round((num(last[2]) or 0) * 1000 / 1e8, 2),
            "days": [[r[0][4:], num(r[4]), num(r[5])] for r in rows[-5:]]}


@safe("tpex_market")
def tpex_market(d):
    j = tpex("afterTrading/otc", d, type="EW")
    t = j["tables"][0]
    f = [x.strip() for x in t["fields"]]
    ci, chi, vi = f.index("收盤"), f.index("漲跌"), f.index("成交金額(元)")
    up = down = 0
    lu, ld = [], []
    for r in t["data"]:
        code = r[0]
        close, ch = num(r[ci]), num(r[chi])
        if not close or ch is None or not (len(code) == 4 and code.isdigit()):
            continue
        prev = round(close - ch, 2)
        if ch > 0:
            up += 1
        elif ch < 0:
            down += 1
        if prev <= 0:
            continue
        item = [code, r[1], close, round(ch / prev * 100, 2), round((num(r[vi]) or 0) / 1e8, 2)]
        if ch > 0 and close == limit_price(prev, True):
            lu.append(item)
        if ch < 0 and close == limit_price(prev, False):
            ld.append(item)
    return {"date": d, "up": up, "down": down, "limit_up": lu, "limit_down": ld}


@safe("tpex_inst")
def tpex_inst(d):
    j = tpex("insti/dailyTrade", d, type="Daily", sect="EW")
    t = j["tables"][0]
    rows = []
    for r in t["data"]:
        if len(r[0]) == 4 and r[0].isdigit():
            rows.append([r[0], r[1].strip(), round((num(r[4]) or 0) / 1000), round((num(r[13]) or 0) / 1000), round((num(r[-1]) or 0) / 1000)])
    return {"date": d, "unit": "張", "foreign_buy": sorted(rows, key=lambda r: -r[2])[:10],
            "foreign_sell": sorted(rows, key=lambda r: r[2])[:10], "trust_buy": sorted(rows, key=lambda r: -r[3])[:10]}


# ---------------------------------------------------------------- 期交所
@safe("taifex_fut")
def taifex_fut(q):
    ds = f"{q[:4]}/{q[4:6]}/{q[6:]}"
    txt = get("https://www.taifex.com.tw/cht/3/futContractsDateDown", data={"queryStartDate": ds, "queryEndDate": ds, "commodityId": "TXF"}, enc="big5")
    rows = list(csv.reader(io.StringIO(txt)))
    res = {}
    for r in rows[1:]:
        if len(r) > 13 and r[1] == "臺股期貨":
            res[r[2]] = {"trade_net": int(r[7]), "oi_net": int(r[13]), "oi_net_amt": round(int(r[14]) / 1e5, 1)}
    return {"date": q, "rows": res} if res else None


@safe("taifex_pcr")
def taifex_pcr(q):
    ds = f"{q[:4]}/{q[4:6]}/{q[6:]}"
    start = (datetime.strptime(q, "%Y%m%d") - timedelta(days=10)).strftime("%Y/%m/%d")
    txt = get("https://www.taifex.com.tw/cht/3/pcRatioDown", data={"queryStartDate": start, "queryEndDate": ds}, enc="big5")
    rows = [r for r in csv.reader(io.StringIO(txt)) if r and re.match(r"\d{4}/", r[0])]
    if not rows:
        return None
    return {"date": rows[0][0].replace("/", ""), "rows": [[r[0][5:], num(r[3]), num(r[6])] for r in rows[:5]]}


@safe("taifex_fx")
def taifex_fx(q):
    h = get("https://www.taifex.com.tw/cht/3/dailyFXRate")
    t = re.sub(r"\s+", " ", re.sub(r"<[^>]+>", "|", h))
    rows = re.findall(r"(\d{4}/\d{2}/\d{2})[| ]+([\d.]+)[| ]+([\d.]+)[| ]+([\d.]+)[| ]+([\d.]+)", t)
    if not rows:
        return None
    rows = [r for r in rows if r[0].replace("/", "") <= q][-6:]
    out = [{"date": r[0].replace("/", ""), "usdtwd": float(r[1]), "cnytwd": float(r[2]), "eurusd": float(r[3]),
            "usdjpy": float(r[4]), "jpytwd": round(float(r[1]) / float(r[4]), 4)} for r in rows]
    return {"latest": out[-1], "prev": out[-2] if len(out) > 1 else None, "rows": out}


@safe("taifex_night")
def taifex_quotes(q):
    """台指期近月（一般交易時段）收盤。"""
    ds = f"{q[:4]}/{q[4:6]}/{q[6:]}"
    txt = get("https://www.taifex.com.tw/cht/3/futDataDown", data={"down_type": "1", "commodity_id": "TX", "queryStartDate": ds, "queryEndDate": ds}, enc="big5")
    rows = [r for r in csv.reader(io.StringIO(txt)) if len(r) > 10 and r[1].strip() == "TX"]
    day = [r for r in rows if "一般" in r[-1] or "一般" in "".join(r[15:18])] or rows
    if not day:
        return None
    r = day[0]
    return {"date": q, "month": r[2].strip(), "close": num(r[6]), "chg": num(r[7])}


# ---------------------------------------------------------------- 國際
@safe("nasdaq")
def nasdaq():
    res = {}
    for sym, cls, name in [("SOX", "index", "費城半導體"), ("COMP", "index", "那斯達克綜合"), ("NDX", "index", "那斯達克 100"),
                           ("TSM", "stocks", "台積電 ADR"), ("NVDA", "stocks", "輝達")]:
        try:
            d = getj(f"https://api.nasdaq.com/api/quote/{sym}/info?assetclass={cls}")["data"]
            p = d["primaryData"]
            res[sym] = {"name": name, "last": num(p["lastSalePrice"].replace("$", "")), "chg": num(p["netChange"]),
                        "pct": p["percentageChange"], "time": p["lastTradeTimestamp"], "realtime": p.get("isRealTime")}
        except Exception as e:  # noqa
            ERR.append(f"nasdaq {sym}: {e}"[:120])
    return res


@safe("treasury")
def treasury(d):
    y = d[:4]
    txt = get(f"https://home.treasury.gov/resource-center/data-chart-center/interest-rates/daily-treasury-rates.csv/{y}/all?type=daily_treasury_yield_curve&field_tdr_date_value={y}&page&_format=csv")
    rows = list(csv.DictReader(io.StringIO(txt)))[:5]
    keys = ["3 Mo", "2 Yr", "5 Yr", "10 Yr", "30 Yr"]
    return {"cols": keys, "rows": [[r["Date"], *[num(r.get(k)) for k in keys]] for r in rows]}


@safe("wti")
def wti():
    h = get("https://www.eia.gov/dnav/pet/hist/RWTCD.htm")
    rows = re.findall(r"<td class='B6'>&nbsp;&nbsp;(\d{4} \w{3}-\s?\d+)\s*to\s*(\w{3}-\s?\d+)</td>(.*?)</tr>", h, re.S)
    if not rows:
        return None
    wk, _, cells = rows[-1]
    vals = [num(v) for v in re.findall(r"<td class='B3'>([\d.]*)</td>", cells)]
    vals = [v for v in vals if v]
    return {"week_of": wk.strip(), "last": vals[-1] if vals else None, "values": vals}


# ---------------------------------------------------------------- 全球指數、匯率（允許程式下載的官方／公開來源）
FRED_URL = "https://fred.stlouisfed.org/graph/fredgraph.csv?id={}&cosd={}"


def fred(sid, name, unit=""):
    """聖路易聯邦準備銀行 FRED 公開 CSV（不需金鑰）。回傳最新一筆與前一筆。"""
    start = (date.today() - timedelta(days=20)).isoformat()
    try:
        rows = list(csv.reader(io.StringIO(get(FRED_URL.format(sid, start), plain=True))))[1:]
        vals = [(r[0], num(r[1])) for r in rows if len(r) > 1 and num(r[1]) is not None]
        (d0, v0), (d1, v1) = vals[-2], vals[-1]
        return {"name": name, "last": v1, "chg": round(v1 - v0, 4), "pct": round((v1 / v0 - 1) * 100, 2), "date": d1,
                "unit": unit, "src": "FRED（聖路易聯準銀行）", "url": f"https://fred.stlouisfed.org/series/{sid}"}
    except Exception as e:  # noqa
        ERR.append(f"FRED {sid}: {type(e).__name__} {e}"[:120])
        return None


def ecb_fx():
    """歐洲央行每日參考匯率（近 90 日），換算成對美元匯率，並依 ICE 公式計算美元指數近似值。"""
    try:
        x = get("https://www.ecb.europa.eu/stats/eurofxref/eurofxref-hist-90d.xml")
        days = re.findall(r"<Cube time=['\"]([\d-]+)['\"]>(.*?)</Cube>\s*(?=<Cube time|</Cube>)", x, re.S)
        tab = [(d, {c: float(r) for c, r in re.findall(r"currency=['\"](\w+)['\"] rate=['\"]([\d.]+)['\"]", body)}) for d, body in days[:2]]
    except Exception as e:  # noqa
        ERR.append(f"ECB 匯率: {type(e).__name__} {e}"[:120])
        return {}
    if len(tab) < 2:
        ERR.append("ECB 匯率: 資料不足")
        return {}
    (d1, a), (_, b) = tab  # a = 最新，b = 前一日

    def usd(r, c):  # 1 美元 = ? 外幣
        return r[c] / r["USD"]

    def dxy(r):
        e = r["USD"]
        return (50.14348112 * e ** -0.576 * usd(r, "JPY") ** 0.136 * (e / r["GBP"]) ** -0.119 * usd(r, "CAD") ** 0.091
                * usd(r, "SEK") ** 0.042 * usd(r, "CHF") ** 0.036)
    url = "https://www.ecb.europa.eu/stats/policy_and_exchange_rates/euro_reference_exchange_rates/html/index.en.html"
    out = {}

    def put(k, name, v1, v0, dec):
        out[k] = {"name": name, "last": round(v1, dec), "chg": round(v1 - v0, dec), "pct": round((v1 / v0 - 1) * 100, 2),
                  "date": d1, "unit": "", "src": "歐洲央行參考匯率", "url": url, "dec": dec}
    put("dxy", "美元指數（近似值）", dxy(a), dxy(b), 2)
    put("eurusd", "歐元兌美元", a["USD"], b["USD"], 4)
    put("usdjpy", "美元兌日圓", usd(a, "JPY"), usd(b, "JPY"), 2)
    put("usdcny", "美元兌人民幣", usd(a, "CNY"), usd(b, "CNY"), 4)
    put("usdkrw", "美元兌韓元", usd(a, "KRW"), usd(b, "KRW"), 1)
    out["dxy"]["note"] = "依 ICE 公式計算"
    return out


def coingecko_btc():
    try:
        d = getj("https://api.coingecko.com/api/v3/simple/price?ids=bitcoin&vs_currencies=usd"
                 "&include_24hr_change=true&include_last_updated_at=true")["bitcoin"]
        v, pct = d["usd"], d["usd_24h_change"]
        return {"name": "比特幣", "last": v, "chg": round(v - v / (1 + pct / 100), 2), "pct": round(pct, 2),
                "date": datetime.fromtimestamp(d["last_updated_at"]).strftime("%Y-%m-%d %H:%M"), "unit": "美元",
                "src": "CoinGecko", "url": "https://www.coingecko.com/en/coins/bitcoin", "note": "24 小時漲跌", "dec": 0}
    except Exception as e:  # noqa
        ERR.append(f"CoinGecko BTC: {type(e).__name__} {e}"[:120])
        return None


def world():
    w = {"spx": fred("SP500", "標普 500"), "dji": fred("DJIA", "道瓊工業"), "comp": fred("NASDAQCOM", "那斯達克綜合"),
         "vix": fred("VIXCLS", "VIX 恐慌指數"), "n225": fred("NIKKEI225", "日經 225"), "btc": coingecko_btc()}
    w.update(ecb_fx())
    return {k: v for k, v in w.items() if v}


# ---------------------------------------------------------------- main
def main():
    sys.stdout.reconfigure(encoding="utf-8")
    d = sys.argv[1] if len(sys.argv) > 1 else date.today().strftime("%Y%m%d")
    days = trading_days(d) or []
    tdays = [x["date"] for x in days]
    last = max([x for x in tdays if x <= d], default=d)
    prev = max([x for x in tdays if x < last], default=last)
    M = {"generated": datetime.now().strftime("%Y-%m-%d %H:%M"), "trade_date": last, "prev_date": prev}
    M["taiex_days"] = [x for x in days if x["date"] <= last][-6:]
    M["taiex_month"] = [[x["date"], x["index"]] for x in days if x["date"] <= last][-23:]
    M["twse"] = twse_market(last)
    M["sector_flow"] = sector_flow(last, prev)
    M["inst_total"] = with_fallback(days, last, inst_total)
    M["inst_stocks"] = with_fallback(days, last, inst_stocks)
    M["margin"] = with_fallback(days, last, margin)
    M["sbl"] = with_fallback(days, last, sbl)
    M["top_volume"] = top_volume(last)
    M["punish"] = punish()
    M["notice"] = notice()
    M["mops"] = mops(last)
    M["revenue"] = revenue()
    M["exright"] = exright(last)
    old = prev_market()
    M["daytrade"] = daytrade(days, last)
    M["qfii"] = qfii(days, last)
    M["tdcc"] = tdcc(old)
    M["confs"] = confs(last)
    M["us_earn"] = us_earn(last)
    M["tpex_index"] = tpex_index(last)
    M["tpex"] = tpex_market(last)
    M["tpex_inst"] = with_fallback(days, last, tpex_inst)
    M["fut_inst"] = with_fallback(days, last, taifex_fut)
    M["pcr"] = taifex_pcr(last)
    M["fx"] = taifex_fx(d)
    M["txf"] = taifex_quotes(last)
    M["us"] = nasdaq()
    M["us_movers"] = us_movers()
    M["us_pcr"] = us_pcr(d)
    M["cot"] = cot()
    M["ffr"] = fred("DFF", "聯邦基金有效利率", "%")
    M["macro"] = macro()
    M["risk"] = risk()
    M["spx_month"] = spx_month()
    M["ust"] = treasury(d)
    M["wti"] = wti()
    M["world"] = world()
    M["errors"] = ERR
    js = json.dumps(M, ensure_ascii=False)
    open(os.path.join(OUT, f"market-{last}.json"), "w", encoding="utf-8").write(js)
    open(os.path.join(OUT, "market.js"), "w", encoding="utf-8").write("window.MKT=" + js + ";\n")
    open(os.path.join(OUT, f"summary-{last}.txt"), "w", encoding="utf-8").write(summary(M))
    print(summary(M))


def summary(M):
    L = [f"交易日 {M['trade_date']}（產生 {M['generated']}）"]
    t = M.get("taiex_days") or []
    if t:
        L.append(f"加權 {t[-1]['index']:,.2f} {t[-1]['chg']:+,.2f}；成交 {t[-1]['value'] / 1e8:,.0f} 億")
    w = M.get("twse") or {}
    if w:
        L.append(f"上漲 {w.get('up')}（漲停 {len(w.get('limit_up', []))}）下跌 {w.get('down')}（跌停 {len(w.get('limit_down', []))}）")
    p = M.get("tpex_index")
    if p:
        L.append(f"櫃買 {p['index']:,.2f} {p['chg']:+.2f}（{p['date']}）")
    i = M.get("inst_total")
    if i:
        L.append(f"法人（{i['date']}）" + "、".join(f"{r[0]} {r[1]:+,.2f}億" for r in i["rows"][-4:]))
    f = M.get("fut_inst")
    if f and "外資及陸資" in f["rows"]:
        L.append(f"外資台指期未平倉淨 {f['rows']['外資及陸資']['oi_net']:,} 口（{f['date']}）")
    fx = (M.get("fx") or {}).get("latest")
    if fx:
        L.append(f"USD/TWD {fx['usdtwd']}、USD/JPY {fx['usdjpy']}、JPY/TWD {fx['jpytwd']}（{fx['date']}）")
    for k, v in (M.get("us") or {}).items():
        L.append(f"{v['name']} {v['last']:,} {v['chg']:+} ({v['pct']}) {v['time']}")
    for k, v in (M.get("world") or {}).items():
        L.append(f"{v['name']} {v['last']:,} {v['chg']:+} ({v['pct']:+}%) {v['date']} {v['src']}")
    c = M.get("confs") or []
    if c:
        L.append(f"法說會（14 天內 {len(c)} 場）：" + "、".join(f"{r[0][4:6]}/{r[0][6:]} {r[3]}" for r in c[:15]))
    f2 = M.get("ffr")
    if f2:
        L.append(f"聯邦基金有效利率 {f2['last']}% {f2['chg']:+}（{f2['date']}）")
    pc = M.get("us_pcr") or []
    if pc:
        L.append(f"Cboe 全市場 Put/Call {pc[0][1]}、個股 {pc[0][2]}（{pc[0][0]}）")
    ct = M.get("cot")
    if ct:
        L.append(f"CFTC S&P 500 期貨淨部位（{ct['date']}）：" + "、".join(f"{r[0]} {r[1]:+,}（週變動 {r[2]:+,}）" for r in ct["rows"]))
    dt = M.get("daytrade") or []
    if dt:
        L.append(f"當沖占成交股數 {dt[-1][1]}%、占買進金額 {dt[-1][3]}%（{dt[-1][0]}）")
    for r in (M.get("macro") or []):
        L.append(f"{r[0]} {r[1]}{r[4]}（前期 {r[2]}{r[4]}，{r[3][:7]}，{r[5]}）")
    e = M.get("us_earn") or []
    if e:
        L.append("美股財報（7 天內，市值≥300億美元）：" + "、".join(f"{r[0][4:6]}/{r[0][6:]} {r[1]}{r[3]}" for r in e[:15]))
    if M.get("errors"):
        L.append("未取得：" + "；".join(M["errors"]))
    return "\n".join(L) + "\n"


if __name__ == "__main__":
    main()
