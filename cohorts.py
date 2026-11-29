"""Descriptive clustering of sampled authors, with traceable utterances."""
import bisect
import collections
import datetime as dt
import math
import statistics

THEMES=("基本面","技术走势","行业政策","仓位配置")


def clusters(vectors, k):
    """Deterministic farthest-point initialization followed by Lloyd iterations."""
    if not vectors:
        return []
    def distance(a,b):
        return sum((x-y)**2 for x,y in zip(a,b))
    centers=[max(vectors,key=lambda v:sum(x*x for x in v))]
    while len(centers)<k:
        nxt=max(vectors,key=lambda v:min(distance(v,c) for c in centers))
        if nxt in centers:
            break
        centers.append(nxt)
    assignment=[]
    for _ in range(35):
        labels=[min(range(len(centers)),key=lambda i:distance(v,centers[i])) for v in vectors]
        if labels==assignment:
            break
        assignment=labels
        for i in range(len(centers)):
            group=[v for v,l in zip(vectors,labels) if l==i]
            if group:
                centers[i]=[statistics.mean(dim) for dim in zip(*group)]
    return assignment


def profiles(records,catalog,prices,asof):
    """Today’s descriptive cohort labels; only include history visible at asof."""
    lower=(dt.date.fromisoformat(asof[:10])-dt.timedelta(days=29)).isoformat()
    by_author=collections.defaultdict(dict)
    sectors=sorted({v[1] for v in catalog.values()})
    bar_days={c:sorted(vals) for c,vals in prices.items()}
    for code,rows in sorted(records.items()):
        for key,r in rows.items():
            if r["author"] and lower<=r["published"][:10]<=asof[:10] and r["seen"]<=asof:
                # Cross-listed posts count once; prefer an explicitly mentioned stock.
                items=by_author[r["author"]]
                if key not in items or (code in r["text"] and items[key][0] not in r["text"]):
                    items[key]=(code,r)
    ids=[]; vectors=[]; attrs={}
    for author,items in sorted(by_author.items()):
        rows=list(items.values())
        days={r["published"][:10] for _,r in rows}
        if len(rows)<2 or len(days)<2:
            continue
        n=len(rows)
        freq=collections.Counter(catalog[c][1] for c,_ in rows)
        topics=[sum(t in r["topics"] for _,r in rows)/n for t in THEMES]
        up=[]
        for c,r in rows:
            available=bar_days.get(c,[])
            j=bisect.bisect_left(available,r["published"][:10])-1
            if j>=0:
                up.append(prices[c][available[j]]>=.03)
        rise=sum(up)/len(up) if up else 0
        vectors.append([*topics,min(1,math.log2(len(days))/4),rise,*[freq[s]/n for s in sectors]])
        ids.append(author)
        attrs[author]=(freq,topics,len(days),rise)
    k=min(5,max(1,len(ids)//6))
    labels=clusters(vectors,k)
    groups={}; membership={}
    for label in sorted(set(labels)):
        members=[a for a,l in zip(ids,labels) if l==label]
        frequency=collections.Counter()
        for a in members:
            f=attrs[a][0];frequency.update({s:n/sum(f.values()) for s,n in f.items()})
        sec,frac=frequency.most_common(1)[0]
        avg=[statistics.mean(attrs[a][1][i] for a in members) for i in range(len(THEMES))]
        top=avg.index(max(avg))
        focus=THEMES[top] if avg[top]>.12 else "日常交流"
        sector=sec if frac/len(members)>=.50 else "跨行业"
        key=str(label)
        groups[key]=dict(key=key,name=sector+" · "+focus,
                         days=round(statistics.mean(attrs[a][2] for a in members),1),
                         rally=round(statistics.mean(attrs[a][3] for a in members)*100),
                         share=round(frac/len(members)*100),sector=sec,total=len(members))
        for a in members:membership[a]=key
    duplicate_names=collections.Counter(g["name"] for g in groups.values())
    for g in groups.values():
        if duplicate_names[g["name"]]>1:
            g["name"]+="（涨后发言 "+str(g["rally"])+"%）"
    return groups,membership


def cohort_stats(rows, memberships,groups, start,end):
    timeline=collections.defaultdict(dict)
    present=set()
    for r in sorted(rows,key=lambda x:x["published"]):
        author=r["author"]
        if not author:
            continue
        day=r["published"][:10]
        if start<=day<=end:
            present.add(author)
        if day<=end and r["score"]:
            timeline[author][day]=r["score"]
    out={}
    for a in present:
        k=memberships.get(a)
        if k is None:
            continue
        entry=out.setdefault(k,dict(**groups[k],authors=0,bull=0,bear=0,up=0,down=0,paired=0))
        entry["authors"]+=1
        scores=sorted(timeline[a].items())
        if not scores or scores[-1][0]<start:
            continue
        score=scores[-1][1]
        entry["bull" if score>0 else "bear"]+=1
        if len(scores)>1:
            entry["paired"]+=1
            if score!=scores[-2][1]:
                entry["up" if score>0 else "down"]+=1
    return sorted(out.values(),key=lambda g:-g["authors"])


def frozen_turns(records, catalog, prices, asof):
    """Fix a cohort with evidence from before today, then count newly observed switches."""
    day=asof[:10]
    yesterday=(dt.date.fromisoformat(day)-dt.timedelta(days=1)).isoformat()
    groups,members=profiles(records,catalog,prices,yesterday+"T23:59:59+08:00")
    results={}
    for c,rows in records.items():
        authors=collections.defaultdict(list)
        for r in rows.values():
            if r["score"] and r["author"] in members and r["seen"]<=asof:
                authors[r["author"]].append(r)
        changes=collections.defaultdict(lambda:[0,0])
        for a,items in authors.items():
            current=[r for r in items if r["published"][:10]==day and r["seen"][:10]==day]
            prior=[r for r in items if r["seen"][:10]<day and r["published"][:10]<day]
            if current and prior:
                get_latest=lambda seq:max(seq,key=lambda r:r["published"])["score"]
                previous,latest=get_latest(prior),get_latest(current)
                if previous!=latest:
                    changes[members[a]][0 if latest>0 else 1]+=1
        if changes:
            results[c]=[[groups[g]["name"],n[0],n[1]] for g,n in sorted(changes.items())]
    return results


def turn_outcomes(log,code,prices,benchmark):
    calendar=sorted(prices)
    outcome=[]
    for day,stocks in sorted(log.items(),reverse=True):
        if code not in stocks:
            continue
        base=bisect.bisect_right(calendar,day)-1
        future={}
        for h in [1,5]:
            if base>=0 and base+h<len(calendar):
                days=calendar[base+1:base+1+h]
                stock=math.prod(1+prices[d] for d in days)-1
                excess=(stock+1-math.prod(1+benchmark[d] for d in days)) if all(d in benchmark for d in days) else None
                future[str(h)]=[round(stock*100,3),None if excess is None else round(excess*100,3)]
        for group,up,down in stocks[code]:
            outcome.append([day,group,up,down,future])
    return outcome
