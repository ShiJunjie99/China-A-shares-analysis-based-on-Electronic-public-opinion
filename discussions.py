"""Bounded, public THS thread reads. Keep comment context without storing nicknames."""
import datetime as dt
import hashlib
import re
import time
import urllib.parse

BASE="https://c.10jqka.com.cn/lgt/content/open/api/comment/v3/"


def author_key(uid):
    return hashlib.sha256(str(uid).encode()).hexdigest() if uid and str(uid)!="0" else ""


def comments(post_id, post, code, get, plain, now, label, max_pages=2):
    found={}
    cid=urllib.parse.parse_qs(urllib.parse.urlsplit(post["url"]).query).get("contentId",[""])[0]
    if not cid:
        return found,0
    params=dict(resource_id=post_id,biz_type=1,original_id=cid,limit=30)
    prefix="c:"+post_id+":"
    errors=0
    def save(row,root=None):
        identifier=str(row.get("id") or "")
        text=plain(row.get("content"))
        if not identifier or not text or not row.get("ctime"):
            return
        now_time=now()
        epoch=float(row["ctime"])
        pub=dt.datetime.fromtimestamp(epoch/1000 if epoch>1e11 else epoch,now_time.tzinfo)
        if pub>now_time:
            return
        # Only connect to a referenced comment if its ID is actually known.
        parent_id=str(row.get("target_id") or row.get("pid") or "")
        parent=prefix+parent_id if root and prefix+parent_id in found else (prefix+root if root else post_id)
        context=found.get(parent,post)
        ambiguous=post.get("ambiguous",False) or bool(set(re.findall(r'\((\d{6})\)',text))-{code})
        score,topics=label(text,ambiguous)
        found[prefix+identifier]=dict(kind="回复" if root else "评论",parent=parent,thread=post_id,
            published=pub.isoformat(timespec="seconds"),seen=now_time.isoformat(timespec="seconds"),
            text=text[:380],url=post["url"],score=score,topics=topics,ambiguous=ambiguous,
            context=context["text"][:160],author=author_key(row.get("uid") or (row.get("from_user") or {}).get("uid")))
    def page(path,query):
        obj=get(BASE+path,dict(params,**query))
        if obj.get("status_code")!=0 or not isinstance(obj.get("data",{}).get("comments"),list):
            raise ValueError("评论端点返回异常")
        return obj["data"]
    cursor="0"
    expanded=0
    seen_roots=set()
    for p in range(1,max_pages+1):
        try:
            result=page("list",dict(page=p,query_type=1,cid=cursor))
            rows=result["comments"]
        except (OSError,ValueError,TypeError):
            errors+=1
            break
        new_ids={str(row.get("id")) for row in rows} - seen_roots
        if not new_ids:
            break
        seen_roots.update(new_ids)
        for row in rows:
            save(row)
            root=str(row.get("id"))
            children=row.get("child_comments") or []
            for child in children:
                save(child,root)
            if expanded<2 and int(row.get("reply_num") or 0)>len(children):
                expanded+=1
                try:
                    replies=page("child_list",dict(page=1,cid=0,root_id=root))
                    for reply in replies["comments"]:
                        save(reply,root)
                except (OSError,ValueError,TypeError):
                    errors+=1
        total=result.get("comment_count")
        exhausted=len(seen_roots)>=int(total) if str(total).isdigit() else len(rows)<min(20,params["limit"])
        if exhausted or str(rows[-1]["id"])==cursor:
            break
        cursor=str(rows[-1]["id"])
        time.sleep(.15)
    return found,errors


def sample(code, stamp, pages, known, thread_limit):
    from research import collect,get,plain,clock,label
    posts=collect(code,stamp,pages)
    # Include previously popular discussions whose comments can keep changing.
    candidates={k:r for k,r in known.items() if r.get("kind","主题帖")=="主题帖" and
                r["published"][:10]>=(stamp.date()-dt.timedelta(days=14)).isoformat()}
    candidates.update(posts)
    ordered=sorted(candidates,key=lambda k:(candidates[k].get("commentCount",0)>0,candidates[k]["published"]),reverse=True)
    # Rotate some of the older threads on each daily run.
    recent=ordered[:(thread_limit+1)//2]
    older=ordered[len(recent):]
    if older:
        offset=(stamp.date().toordinal()*7)%len(older)
        recent+=(older[offset:]+older[:offset])[:thread_limit-len(recent)]
    batch=dict(posts)
    errors=0
    for key in recent:
        rows,fail=comments(key,candidates[key],code,get,plain,clock,label)
        batch.update(rows)
        errors+=fail
        time.sleep(.12)
    return batch,dict(threads=len(recent),errors=errors)
