"""Collect THS discussions, align daily signals with stock returns, render a portable dashboard."""
import argparse
import bisect
import collections
import datetime as dt
import fcntl
import hashlib
import html
import json
import math
import os
import re
import statistics
import tempfile
import time
import urllib.parse
import urllib.request
from pathlib import Path
from zoneinfo import ZoneInfo

ROOT = Path(__file__).resolve().parent
DATA = ROOT / "data"
STATE = DATA / "history.json"
PUBLIC_SEED = DATA / "initial-history.json"
TZ = ZoneInfo("Asia/Shanghai")
STOCKS = {
    "600036": ["招商银行", "银行"], "601398": ["工商银行", "银行"],
    "688981": ["中芯国际", "半导体"], "002371": ["北方华创", "半导体"],
    "600519": ["贵州茅台", "白酒"], "000858": ["五粮液", "白酒"],
}
FEED = "https://c.10jqka.com.cn/lgt/post/open/api/forum/content/v1/hot_feed"
QUOTES = "https://q.stock.sohu.com/hisHq"
TOPICS = {"基本面": "营收|利润|业绩|订单|财报|盈利|估值|分红|股息", "技术走势": "均线|放量|缩量|支撑|压力位|突破|回调|涨停|跌停|短线", "行业政策": "政策|补贴|央行|降息|监管|关税|国产替代", "仓位配置": "持仓|加仓|减仓|仓位|定投|配置|抄底"}
BULL = "不看空|不悲观|看好|看多|低估|利好|增持|加仓|看涨|会上涨|主升浪|有望反弹|会收复|继续看涨|上涨空间"
BEAR = "不看好|不看多|不乐观|看空|看跌|高估|利空|减持|减仓|要下跌|还要跌|仍会下跌|继续下跌|继续看跌|下跌空间"


def clock():
    return dt.datetime.now(TZ)


def get(url, params):
    request = urllib.request.Request(url + "?" + urllib.parse.urlencode(params),
                                     headers={"User-Agent": "DaA-QingQingSongSong/1.0"})
    with urllib.request.urlopen(request, timeout=18) as response:
        return json.loads(response.read().decode("utf-8", errors="replace"))


def plain(value):
    if isinstance(value, dict):
        value = value.get("content") or ""
    return re.sub(r"\s+", " ", html.unescape(re.sub(r"<[^>]*>", " ", str(value or "")))).strip()


def label(text, ambiguous):
    topic = [tag for tag, terms in TOPICS.items() if re.search(terms, text)]
    matches = re.findall(f"{BEAR}|{BULL}", text)
    sides = {1 if re.fullmatch(BULL, m) else -1 for m in matches}
    uncertain = re.search(r"[?？]|是否|能否|未必|不一定|不宜|别再|并非|不要|不建议|别加仓|不是.{0,3}(加仓|增持|减仓|减持)|不能.{0,2}(加仓|增持|减仓|减持)", text)
    score = sides.pop() if len(sides) == 1 and not ambiguous and not uncertain else 0
    return score, topic


def feed_params(code):
    market = "17" if code.startswith("6") else "151" if code[0] in "489" else "33"
    return dict(code=code, marketId=market, page=1, pageSize=15)


def read_feed(params):
    payload = get(FEED, params)
    if payload.get("status_code") != 0 or not isinstance(payload.get("data", {}).get("feed"), list):
        raise ValueError("讨论列表返回异常")
    return payload["data"]


def next_cursor(data):
    if not data.get("has_more") or data.get("last_score") is None:
        return None
    return {k:data[src] for k,src in (("lastScore","last_score"),("lastPublishTime","last_publish_time"),
                                      ("startPage","start_page")) if data.get(src) is not None}


def parse_feed(feed, code, stamp, observed):
    found = {}
    for item in feed:
        info = item.get("info") or {}
        if str(info.get("community_biz_type")) != "1" or not info.get("id"):
            continue
        abstract = (item.get("abstract") or {}).get("content") or ""
        text = " ".join(filter(None, [plain(item.get("title")), plain(abstract)]))
        if not text or not info.get("ctime"):
            continue
        tags = set(re.findall(r'data-code=["\'](\d{6})', abstract))
        ambiguous = bool(tags - {code}) or any(name in text for c,(name,_) in STOCKS.items() if c != code)
        score, topics = label(text, ambiguous)
        epoch = float(info["ctime"])
        published = dt.datetime.fromtimestamp(epoch / 1000 if epoch > 1e11 else epoch, TZ)
        if published > stamp:
            continue
        url = info.get("jump_url") or ""
        parsed = urllib.parse.urlsplit(url)
        if parsed.scheme != "https" or not (parsed.hostname or "").endswith(".10jqka.com.cn"):
            url = ""
        author_id = (item.get("author") or {}).get("id")
        found[str(info["id"])] = dict(published=published.isoformat(timespec="seconds"),
            seen=observed.isoformat(timespec="seconds"), text=text[:380], url=url, score=score,
            topics=topics, ambiguous=ambiguous,stockName=next((plain(n) for c,n in re.findall(r'data-code="(\d{6})"[^>]*?data-name="([^"]+)"',abstract) if c==code),""),kind="主题帖",commentCount=int((item.get("stat") or {}).get("comment_num") or 0),
            author=hashlib.sha256(str(author_id).encode()).hexdigest() if author_id else "")
    return found


def collect(code, stamp, pages):
    base = feed_params(code)
    cursor = {}
    cursors = set()
    found = {}
    for _ in range(pages):
        data = read_feed({**base, **cursor})
        found.update(parse_feed(data["feed"], code, stamp, clock()))
        cursor = next_cursor(data)
        if not cursor or tuple(cursor.items()) in cursors:
            break
        cursors.add(tuple(cursor.items()))
        time.sleep(.3)
    return found


def quotes(code, day):
    # Sohu's daily percentage change uses its reference close (accounts for ex-rights).
    raw = get(QUOTES, {"code":"cn_"+code, "start":(day-dt.timedelta(days=400)).strftime("%Y%m%d"),
                        "end":day.strftime("%Y%m%d"), "stat":0, "order":"A", "period":"d", "rt":"json"})
    if not raw or not isinstance(raw,list) or raw[0].get("status") != 0 or not raw[0].get("hq"):
        raise ValueError("日线接口返回异常")
    result = {}
    for row in raw[0]["hq"]:
        date = dt.date.fromisoformat(row[0])
        change = float(row[4].rstrip("%")) / 100
        if date <= day and math.isfinite(change) and change > -1:
            result[date.isoformat()] = change
    if not result:
        raise ValueError("没有有效的日线")
    return result


def atomic(path, data):
    with tempfile.NamedTemporaryFile("w", encoding="utf-8", dir=path.parent, delete=False) as tmp:
        tmp.write(data)
        tmp.flush()
        os.fsync(tmp.fileno())
    os.replace(tmp.name, path)


def rank(values):
    positions = collections.defaultdict(list)
    for i,x in enumerate(sorted(values)):
        positions[x].append(i+1)
    return [statistics.mean(positions[x]) for x in values]


def correlation(pairs):
    if len(pairs)<10:
        return None
    x,y=zip(*pairs)
    if len(set(x))<2 or len(set(y))<2:
        return None
    return round(statistics.correlation(rank(x),rank(y)),3)


def associations(rows, prices, field, horizon, asof, signal_kind, successful_days, benchmark=None, closed=None):
    days = sorted(d for d in prices if d <= asof)
    grouped = collections.defaultdict(list)
    if not days:
        return {"forward":[0,None], "prior":[0,None], "relative":[0,None], "pairs":[]}
    last = dt.date.fromisoformat(days[-1])
    last_known = last
    while last_known.isoformat() < asof:
        tomorrow = last_known + dt.timedelta(days=1)
        is_closed = tomorrow.isoformat() in closed if closed is not None else tomorrow.weekday() >= 5
        if not is_closed:
            break
        last_known = tomorrow
    for r in rows:
        day = r[field][:10]
        # Daily aggregate is formed after close. Weekends join the next trading session once known.
        j = bisect.bisect_right(days,day)-1
        if j >= 0 and day <= min(asof,last_known.isoformat()):
            grouped[j].append(r)
    if field=="seen" and signal_kind=="attention":
        for day in successful_days:
            j=bisect.bisect_right(days,day)-1
            if j>=0 and day <= min(asof,last_known.isoformat()):
                grouped[j]  # A verified zero-new-post day is an observation.
    ahead, past, evidence, excess = [], [], [], []
    for j, group in sorted(grouped.items()):
        scored = [r["score"] for r in group if r["score"]]
        if signal_kind=="authors":
            latest={}
            for r in sorted(group,key=lambda x:(x["published"],x.get("seen",""))):
                if r.get("author") and r["score"]:
                    latest[r["author"]]=r["score"]
            scored=list(latest.values())
        if not scored and signal_kind in ("stance","authors"):
            continue
        signal = statistics.mean(scored) if signal_kind in ("stance","authors") else len(group)
        if j+horizon < len(days):
            ret = math.prod(1+prices[d] for d in days[j+1:j+1+horizon])-1
            ahead.append([signal,round(ret*100,5)])
            window=days[j+1:j+1+horizon]
            relative=None
            if benchmark and all(d in benchmark for d in window):
                sector=math.prod(1+benchmark[d] for d in window)-1
                relative=round((ret-sector)*100,3)
                excess.append([signal,relative])
            evidence.append([days[j],days[j+horizon],round(signal,4),round(ret*100,3),relative])
        if j+1>=horizon:
            ret = math.prod(1+prices[d] for d in days[j+1-horizon:j+1])-1
            past.append([signal,round(ret*100,5)])
    return {"forward":[len(ahead),correlation(ahead)], "prior":[len(past),correlation(past)], "relative":[len(excess),correlation(excess)], "pairs":list(reversed(evidence))}


def normalized_records(state,catalog):
    records={}
    from pools import INDUSTRY
    for code,info in list(catalog.items()):
        if code in INDUSTRY:
            catalog[code]=[info[0],INDUSTRY[code][1]]
        if info[0]==code:
            pattern=re.compile(r"\$([^$()]{1,16})\("+code+r"\)\$")
            names=collections.Counter(match.strip() for x in state["posts"].get(code,{}).values()
                                      for match in pattern.findall(x["text"]))
            if names:
                catalog[code]=[names.most_common(1)[0][0],info[1]]
        name=catalog[code][0]
        entries={}
        for key,item in state["posts"].get(code,{}).items():
            kind=item.get("kind","主题帖")
            text=item["text"]
            root=state["posts"][code].get(item.get("thread"),{})
            target_text=text+" "+root.get("text","")
            unclear=item.get("ambiguous",False) or (code not in target_text and name not in target_text)
            score,topics=label(text,unclear)
            entries[key]={**item,"kind":kind,"score":score,"topics":topics}
        records[code]=entries
    return records


def render(state):
    from pools import WATCH,INDUSTRY
    from cohorts import profiles,cohort_stats,turn_outcomes
    catalog={c:list(v) for c,v in {**STOCKS,**state.get("catalog",{})}.items()}
    active=state.get("active",list(catalog))
    for c,n in WATCH.items():
        catalog.setdefault(c,[n,"未归类"])
    end=dt.date.fromisoformat(state["updated"][:10])
    from trading_calendar import closures
    closed = closures(state,end-dt.timedelta(days=135),end)
    records=normalized_records(state,catalog)
    import emotion
    emotion.annotate(records,catalog,INDUSTRY)
    groups,members=profiles(records,catalog,state.get("prices",{}),state["updated"])
    public=dict(updated=state["updated"],closedDays=sorted(closed),backfill=state.get("backfill",{}),emotionDays={},stocks=catalog,status=state["status"],views={},items={},
        groups=groups,watch=list(WATCH),active=active,rankDate=state.get("rankDate"),poolBook=state.get("poolBook",{}),
        rankStatus=state.get("rankStatus","待更新"),members={a[:16]:g for a,g in members.items()})
    rank_day=state.get("rankDate","")
    sessions=sorted({d for series in state.get("industryReturns",{}).values() for d in series if d<=rank_day}
                    | set(public["poolBook"]))[-6:]
    public["tracking"]={}
    for age,day in reversed(list(enumerate(reversed(sessions)))):
        snap=public["poolBook"].get(day)
        if not snap:
            continue
        reasons=collections.defaultdict(list)
        for pos,(c,_) in enumerate(snap["market"],1):
            reasons[c].append(f"个股第 {pos} 名")
        for group in snap["sectors"]:
            for pos,(c,_) in enumerate(group["leaders"],1):
                reasons[c].append(f"{group['name']}第 {pos} 名")
        for c,tags in reasons.items():
            public["tracking"][c]=dict(day=day,age=age,reasons=tags)
    for code in catalog:
        posts=list(records[code].values())
        public_start=(end-dt.timedelta(days=119)).isoformat()
        public["items"][code]={k:dict(text=r["text"],score=r["score"],url=r["url"],published=r["published"][:19],
            author=r["author"][:16],emotion=r["emotion"],onTarget=r["onTarget"],kind=r["kind"],context=r.get("context",""),seen=r["seen"][:19],parent=r.get("parent",""))
            for k,r in records[code].items() if r["published"][:10]>=public_start}
        bars=state["prices"].get(code,{})
        bench=state.get("industryReturns",{}).get(catalog[code][1],{})
        mood = {field:emotion.daily_emotions(posts,field,state["updated"]) for field in ("published","seen")}
        public["emotionDays"][code] = {field:{d:v for d,v in daily.items() if d>=public_start}
                                      for field,daily in mood.items()}
        views = {}
        for length in [7,14,30,90]:
            start = (end-dt.timedelta(days=length-1)).isoformat()
            rows = [p for p in posts if start<=p["published"][:10]<=str(end)]
            grouped = collections.defaultdict(list)
            for p in rows:
                grouped[p["published"][:10]].append(p)
            days = [(end-dt.timedelta(days=i)).isoformat() for i in reversed(range(length))]
            daily = []
            for d in days:
                day = grouped[d]
                daily.append([d,len(day),sum(p["score"]==1 for p in day),sum(p["score"]==-1 for p in day),bars.get(d),
                              sum(p["kind"]=="主题帖" for p in day),sum(p["kind"]=="评论" for p in day),sum(p["kind"]=="回复" for p in day),bool(day) or d in state.get("captures",{}).get(code,[])])
            associations_by_time = {}
            for field in ["published","seen"]:
                source = [p for p in posts if start<=p[field][:10]<=str(end)]
                ok = [d for d in state.get("captures",{}).get(code,[]) if start<=d<=str(end)]
                associations_by_time[field]={}
                associations_by_time[field]["emotion"] = {
                    str(h):emotion.market_pairs(mood[field],bars,bench,start,str(end),h,correlation) for h in (1,5)}
                for kind in ["stance","authors","attention"]:
                    associations_by_time[field][kind]={str(h):associations(source,bars,field,h,str(end),kind,ok,bench,closed)
                                                       for h in [1,5]}
            topics = {t:sum(t in p["topics"] for p in rows) for t in TOPICS}
            recent=sorted((k for k,r in records[code].items() if start<=r["published"][:10]<=str(end)),
                          key=lambda k:records[code][k]["published"],reverse=True)
            users={p["author"] for p in rows if p["author"]}
            first={}
            for p in posts:
                a=p["author"]
                if a:
                    first[a]=min(first.get(a,p["seen"]),p["seen"])
            new_users=sum(first[a][:10]>=start for a in users)
            views[str(length)] = dict(daily=daily, topics=topics, profiles=cohort_stats(posts,members,groups,start,str(end)),
                assoc=associations_by_time,users=len(users),classified=len(users & members.keys()),
                newUsers=new_users,sample=recent)
        public["views"][code]=views
        public.setdefault("turns",{})[code]=turn_outcomes(state.get("turnLog",{}),code,bars,bench)
    payload=json.dumps(public,ensure_ascii=False,separators=(",",":")).replace("<","\\u003c")
    atomic(ROOT/"index.html",(ROOT/"dashboard.html.in").read_text().replace("/*__DATA__*/",payload))


def load_history():
    from backfill import BUNDLE, apply_bundle
    source = STATE if STATE.exists() else PUBLIC_SEED
    state = json.loads(source.read_text()) if source.exists() else {"posts":{}, "prices":{}, "status":{}}
    if BUNDLE.exists():
        apply_bundle(state,BUNDLE)
    return state


def update(pages):
    DATA.mkdir(exist_ok=True)
    with (DATA/".lock").open("w") as lock:
        fcntl.flock(lock,fcntl.LOCK_EX)
        state=load_history()
        stamp=clock()
        from concurrent.futures import ThreadPoolExecutor, as_completed
        from pools import refresh, WATCH, INDUSTRY
        from discussions import sample
        catalog=state.setdefault("catalog",dict(STOCKS))
        for c,n in WATCH.items():
            catalog[c]=[n,INDUSTRY.get(c,[n,"未归类"])[1]]
        try:
            refresh(state,stamp.isoformat(timespec="seconds"))
            state["rankStatus"]="成功"
        except (OSError,ValueError,KeyError) as exc:
            state["rankStatus"]="更新失败，保留上次榜单"
            print("排行",exc,flush=True)
        active=state.get("active") or list(WATCH)
        def collect_stock(c):
            return sample(c,stamp,max(pages,12 if c in WATCH else 8),
                          state["posts"].get(c,{}),24 if c in WATCH else 14)
        with ThreadPoolExecutor(max_workers=4) as executor:
            jobs={executor.submit(collect_stock,c):c for c in active}
            for future in as_completed(jobs):
                c=jobs[future]
                status=state["status"].setdefault(c,{})
                posts=state["posts"].setdefault(c,{})
                status["lastBar"]=max(state["prices"].get(c,{}),default=None)
                status["market"]="行情归档 "+(status["lastBar"] or "暂无行情")
                try:
                    batch,coverage=future.result()
                    added=0
                    for key,value in batch.items():
                        if key not in posts:
                            posts[key]=value
                            added+=1
                    if catalog.get(c,[c])[0]==c:
                        names=collections.Counter(r["stockName"] for r in batch.values() if r.get("stockName"))
                        if names:
                            catalog[c][0]=names.most_common(1)[0][0]
                    status.update(feed="部分成功" if coverage["errors"] else "成功",new=added,
                                  lastFeed=clock().isoformat(timespec="seconds"),**coverage)
                    captures=state.setdefault("captures",{}).setdefault(c,[])
                    if not coverage["errors"] and str(stamp.date()) not in captures:
                        captures.append(str(stamp.date()))
                except (OSError,ValueError,TypeError,KeyError) as e:
                    status.update(feed="采集失败",new=None)
                    print(c,"采集",e,flush=True)
                print(c,status["feed"],status["new"],flush=True)
        state["updated"]=clock().isoformat(timespec="seconds")
        state["lastDailyUpdate"]=state["updated"]
        from cohorts import frozen_turns
        state.setdefault("turnLog",{})[state["updated"][:10]]=frozen_turns(
            normalized_records(state,catalog),catalog,state["prices"],state["updated"])
        atomic(STATE,json.dumps(state,ensure_ascii=False,separators=(",",":")))
        render(state)
        return state


if __name__=="__main__":
    parser=argparse.ArgumentParser()
    parser.add_argument("--pages",type=int,default=5,choices=range(1,21))
    parser.add_argument("--render",action="store_true")
    args=parser.parse_args()
    if args.render:
        render(load_history())
    else:
        update(args.pages)
