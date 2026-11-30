"""Backfill publicly visible THS discussions, preserving actual observation times."""
import argparse
import datetime as dt
import fcntl
import gzip
import json
import os
import tempfile
import time
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from discussions import comments
from pools import WATCH
from research import DATA, STATE, PUBLIC_SEED, TZ, atomic, clock, collect, feed_params, get, label, next_cursor, parse_feed, plain, read_feed, render

BUNDLE = DATA / "community-backfill.json.gz"


def get_retry(fn, *args):
    for attempt in range(3):
        try:
            return fn(*args)
        except (OSError, ValueError):
            if attempt == 2:
                raise
            time.sleep(1.5 * (attempt + 1))


def topic_pages(code, start, end, stamp, recent):
    """Sample by calendar day, continuing through a repeated score if time advances."""
    base = feed_params(code)
    rows = {k:r for k,r in recent.items() if r.get("kind","主题帖")=="主题帖" and start <= r["published"][:10] <= end}
    day = dt.date.fromisoformat(end)
    first = dt.date.fromisoformat(start)
    errors = pages = 0
    while day >= first:
        upper = min(stamp, dt.datetime.combine(day, dt.time.max, TZ))
        cursor = {"lastScore":-1, "lastPublishTime":int(upper.timestamp()*1000)}
        next_day = day-dt.timedelta(days=1)
        for _ in range(4 if code in WATCH else 1):
            try:
                data = get_retry(read_feed, {**base, **cursor})
            except (OSError,ValueError):
                errors += 1
                break
            observed = clock()
            pages += 1
            batch = parse_feed(data["feed"],code,stamp,observed)
            for key, row in batch.items():
                if start <= row["published"][:10] <= end:
                    rows.setdefault(key,row)
            following = next_cursor(data)
            time.sleep(.16)
            if not following or "lastPublishTime" not in following:
                break
            marker = int(following["lastPublishTime"])
            if marker <= 0 or marker >= cursor["lastPublishTime"]:
                break
            reached = dt.datetime.fromtimestamp(marker/1000, TZ).date()
            if reached < day:
                # Revisit the date of the last result with a full per-day budget.
                next_day = reached
                break
            cursor = following
        day = next_day
    return rows, pages, errors


def select_threads(roots, code, name):
    days = defaultdict(list)
    for k,r in roots.items():
        if r.get("commentCount",0)>0 and r.get("url"):
            days[r["published"][:10]].append(k)
    picked = []
    for keys in days.values():
        def priority(k):
            r = roots[k]
            return (not r.get("ambiguous",False) and (code in r["text"] or name in r["text"]), r["commentCount"], k)
        picked.extend(sorted(keys,key=priority,reverse=True)[:(6 if code in WATCH else 2)])
    return picked


def gather(state, days, cache):
    stamp = clock()
    start = (stamp.date()-dt.timedelta(days=days-1)).isoformat()
    end = stamp.date().isoformat()
    cache = cache / (start+"_"+end)
    cache.mkdir(parents=True,exist_ok=True)
    codes = list(dict.fromkeys([*WATCH, *state.get("active",[])]))
    def fetch_code(code):
        saved = cache/(code+".json")
        if saved.exists():
            part = json.loads(saved.read_text())
            if not part["errors"]:
                return code, part
        known=dict(state.get("posts",{}).get(code,{}))
        hot_errors=0
        try:
            recent=get_retry(collect,code,stamp,110 if code in WATCH else 26)
            for key,row in recent.items():
                known.setdefault(key,row)
        except (OSError,ValueError):
            hot_errors=1
        roots,pages,errors=topic_pages(code,start,end,stamp,known)
        errors+=hot_errors
        batch = dict(roots)
        threads = select_threads(roots, code, state.get("catalog",{}).get(code,[WATCH.get(code,code)])[0])
        def read_comments(url, params):
            return get_retry(get,url,params)
        for key in threads:
            records,failed=comments(key, roots[key], code, read_comments, plain, clock, label, max_pages=5 if code in WATCH else 2)
            for identifier,r in records.items():
                if start<=r["published"][:10]<=end:
                    batch.setdefault(identifier,r)
            errors+=failed
            time.sleep(.12)
        part=dict(rows=batch,pages=pages,threads=len(threads),errors=errors)
        atomic(saved,json.dumps(part,ensure_ascii=False,separators=(",",":")))
        print(code,"topics",len(roots),"threads",len(threads),"records",len(batch),"errors",errors,flush=True)
        return code,part
    with ThreadPoolExecutor(max_workers=5) as executor:
        parts = dict(executor.map(fetch_code,codes))
    return dict(start=start,end=end,observed=clock().isoformat(timespec="seconds"),stocks=parts)


def write_bundle(bundle, path):
    path.parent.mkdir(parents=True,exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=path.parent,delete=False) as temp:
        with gzip.GzipFile(fileobj=temp,mode="wb",mtime=0) as archive:
            archive.write(json.dumps(bundle,ensure_ascii=False,separators=(",",":")).encode())
    os.replace(temp.name,path)


def merge(state, bundle):
    """Keep the earliest genuine observation of a record, including overlapping daily captures."""
    if state.get("backfill",{}).get("observed","") >= bundle["observed"]:
        return False
    coverage = {}
    for code,part in bundle["stocks"].items():
        dest=state.setdefault("posts",{}).setdefault(code,{})
        old_size=len(dest)
        for key,row in part["rows"].items():
            if key not in dest or row["seen"] < dest[key]["seen"]:
                dest[key]=row
        coverage[code]=dict(added=len(dest)-old_size,pages=part["pages"],threads=part["threads"],errors=part["errors"])
    state["backfill"]=dict(start=bundle["start"],end=bundle["end"],observed=bundle["observed"],coverage=coverage)
    state.setdefault("lastDailyUpdate",state.get("updated"))
    state["updated"]=max(state.get("updated",""),bundle["observed"])
    return True


def apply_bundle(state, path=BUNDLE):
    with gzip.open(path,"rt",encoding="utf-8") as archive:
        return merge(state,json.load(archive))


if __name__=="__main__":
    parser=argparse.ArgumentParser()
    action=parser.add_mutually_exclusive_group(required=True)
    action.add_argument("--collect",action="store_true")
    action.add_argument("--apply",action="store_true")
    parser.add_argument("--days",type=int,choices=range(1,91),default=30)
    parser.add_argument("--bundle",type=Path,default=BUNDLE)
    parser.add_argument("--cache",type=Path,default=DATA/".backfill-cache")
    args=parser.parse_args()
    source=STATE if STATE.exists() else PUBLIC_SEED
    if args.collect:
        write_bundle(gather(json.loads(source.read_text()),args.days,args.cache),args.bundle)
    with (DATA/".lock").open("w") as lock:
        fcntl.flock(lock,fcntl.LOCK_EX)
        state=json.loads((STATE if STATE.exists() else PUBLIC_SEED).read_text())
        changed=apply_bundle(state,args.bundle)
        if changed:
            atomic(STATE,json.dumps(state,ensure_ascii=False,separators=(",",":")))
        if args.collect:
            render(state)
