"""Rank observed A shares on actual market sessions using a verified Qlib archive."""
import datetime as dt
import hashlib
import json
import math
import re
import statistics
import struct
import tarfile
import tempfile
import urllib.request
from collections import defaultdict
from pathlib import Path

RELEASE = "https://github.com/chenditc/investment_data/releases/"
CLASSIFICATION = "https://github.com/chaizhuoyuan/sw-classify/tree/4f04529a1baca2d0a23d448fc3f69a905d4e2088"
INDUSTRY = json.loads((Path(__file__).parent/"data/industries.json").read_text())
WATCH = {"000530":"冰山冷热","002144":"宏达高科","002122":"汇洲智能","002086":"东方海洋"}


def select_pool(returns, industries):
    sectors = defaultdict(list)
    for c,r in returns.items():
        if c in industries:
            sectors[industries[c][1]].append((c,r))
    ordered = sorted(returns, key=lambda c:(-returns[c],c))
    leaders = sorted(sectors,key=lambda s:(-statistics.mean(v for _,v in sectors[s]),s))[:3]
    groups = []
    for s in leaders:
        vals = sorted(sectors[s],key=lambda pair:(-pair[1],pair[0]))
        groups.append(dict(name=s,change=statistics.mean(v for _,v in vals),members=len(vals),leaders=vals[:3]))
    return dict(market=[[c,returns[c]] for c in ordered[:10]],sectors=groups,
                eligible=len(returns), classified=sum(map(len,sectors.values())))


def selected(snapshot):
    return {c for c,_ in snapshot['market']} | {c for s in snapshot['sectors'] for c,_ in s['leaders']}


def tracked_codes(book,sessions):
    active=set(WATCH)
    for day in sessions[-6:]:
        if day in book:
            active.update(selected(book[day]))
    return list(WATCH)+sorted(active-set(WATCH))


def archive_stream(manifest):
    tag=dt.date.fromisoformat(manifest["release_tag"]).isoformat()
    size=manifest["archive_size_bytes"]
    if not 0<size<=2_000_000_000:
        raise ValueError("行情归档大小异常")
    tmp=tempfile.TemporaryFile()
    try:
        digest=hashlib.sha256()
        with urllib.request.urlopen(RELEASE+"download/"+tag+"/qlib_bin.tar.gz",timeout=90) as response:
            while block:=response.read(2**20):
                tmp.write(block)
                digest.update(block)
                if tmp.tell()>size:
                    raise ValueError("归档大小异常")
        if tmp.tell()!=size or "sha256:"+digest.hexdigest()!=manifest["archive_sha256"]:
            raise ValueError("行情归档校验失败")
        tmp.seek(0)
        return tmp
    except BaseException:
        tmp.close()
        raise


def refresh(state, observed):
    with urllib.request.urlopen(RELEASE+"latest/download/qlib_bin.manifest.json",timeout=25) as response:
        manifest=json.load(response)
    day=dt.date.fromisoformat(manifest["target_trade_date"]).isoformat()
    if day>observed[:10]:
        raise ValueError("行情日期在未来")
    book=state.setdefault("poolBook",{})
    if day in book and state.get("active"):
        return
    changes,volumes={},{}
    dates=[]
    pattern=re.compile(r"(?:^|/)features/(sh6\d{5}|sz[03]\d{5}|bj\d{6})/(change|volume)\.day\.bin$")
    with archive_stream(manifest) as tmp, tarfile.open(fileobj=tmp,mode="r|gz") as archive:
        for entry in archive:
            if entry.name.endswith("/calendars/day.txt"):
                dates=archive.extractfile(entry).read().decode().splitlines()
            match=pattern.search(entry.name)
            if match:
                symbol,field=match.groups()
                raw=archive.extractfile(entry).read()
                start=int(struct.unpack_from("<f",raw)[0])
                count=len(raw)//4-1
                keep=min(count,320)
                store=changes if field=="change" else volumes
                store[symbol[2:]]=(start+count-keep,struct.unpack("<"+"f"*keep,raw[-4*keep:])) if keep else (0,())
    j=dates.index(day)
    state["marketSessions"]=dates[max(0,j-399):j+1]
    def at(series,c,i):
        if c in series:
            start,arr=series[c]
            if 0<=i-start<len(arr):
                v=arr[i-start]
                if math.isfinite(v):
                    return v
        return None
    def trading_returns(i):
        out={}
        for c in changes:
            if (at(volumes,c,i) or 0)>0:
                r=at(changes,c,i)
                if r is not None and r>-1:
                    out[c]=r
        return out
    snapshot=select_pool(trading_returns(j),INDUSTRY)
    if snapshot["eligible"]<1000 or len(snapshot['sectors'])<3:
        raise ValueError("可用行情覆盖不足")
    snapshot.update(observed=observed,release=manifest['release_tag'])
    book[day]=snapshot
    state["active"]=tracked_codes(book,dates[:j+1])
    active=set(state["active"])
    state['rankDate']=day
    catalogs=state.setdefault("catalog",{})
    for c in active:
        name,industry=INDUSTRY.get(c,[c,"未归类"])
        catalogs[c]=[WATCH.get(c,name),industry]
    # Save only needed series, plus industry means for relative return comparisons.
    benchmarks=state.setdefault("industryReturns",{})
    for i in range(max(0,j-135),j+1):
        data=trading_returns(i)
        buckets=defaultdict(list)
        for c,r in data.items():
            if c in INDUSTRY:
                buckets[INDUSTRY[c][1]].append(r)
            if c in catalogs:
                state.setdefault("prices",{}).setdefault(c,{})[dates[i]]=round(r,8)
        for s,vals in buckets.items():
            benchmarks.setdefault(s,{})[dates[i]]=round(statistics.mean(vals),8)
