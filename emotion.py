"""Measure the balance of expressed emotions in stock-specific community samples."""
import bisect
import datetime as dt
import math
import re
import statistics
from collections import defaultdict
from functools import lru_cache

MIN_READABLE = 3
# A price move or a trade alone does not express a feeling.
OPTIMISM = re.compile(
    r"有信心|信心十足|信心满满|信心大增|有信仰|看好(?!多|几|像|戏|玩)|看涨|看多|乐观|放心(持有|拿|了)|"
    r"不(?:再)?(?:慌|怕|担心|害怕|悲观|看空)|别慌|慌什么|怕什么|信得过|值得期待|"
    r"满怀期待|我(很|也)?期待|有底气|心里踏实|有盼头|有希望|我(?:是真|真心|很)?希望.{0,8}(?:反弹|走强|转强|回升|突破)|期待下周|充满期待|信心更足|美滋滋|太爽了|吃肉真香|开心了|兴奋了|未来可期|稳了|稳稳的|起飞了|坐等起飞|躺赢|吃肉了|太开心|太激动|喜出望外|信心回来了")
WORRY = re.compile(
    r"没(?:有)?信心|不看多|信心不足|失去信心|不敢乐观|不太乐观|不太看好|不乐观|不看好|看空|看跌|担心|担忧|焦虑|心慌|"
    r"害怕|心里.{0,2}没底|慌了|发慌|吓人|吓跑|恐慌|绝望|失望|心累|崩溃|难受|瑟瑟发抖|"
    r"悲观|心凉|心都凉|心塞|心态崩|心态炸|心惊胆战|忐忑|亏麻了|跌麻了|哭死|吓死|快扛不住|欲哭无泪|心痛|凉凉|完犊子|要完了|没救了|还有救|还能出来吗|"
    r"跑得掉吗|出得去[么吗]|能出去[么吗]|被套牢|套死|心如死灰|太折磨|救救我|最怕的|我好怕|亏得心疼|后悔|不甘心")
POLARITY = re.compile(f"(?P<worry>{WORRY.pattern})|(?P<optimism>{OPTIMISM.pattern})")
CALM = re.compile(r"先观望|继续观望|暂时观望|静观其变|心态平稳|平常心|心态平和|保持冷静|我很平静|我反而躺平了")
# Do not turn a quote, advice, negated feeling or a hypothetical into the author's vote.
AMBIGUOUS = re.compile(
    r"如果|假如|要是|假设|反话|才怪|不是.{0,3}(?:看好|看空|乐观|悲观)|并非|不一定|未必|"
    r"(?:别|不要|不用|不必)(?:再)?(?:担心|害怕|慌张|恐慌|怕)|不会失望|不失望|不恐慌|你.{0,4}发慌|不[给让]你恐慌|"
    r"(?:你|大家|他们|有人|很多人|散户都|别人|都在|一致|资金都|资金都是|大部分人).{0,5}(?:担心|恐慌|乐观|看好|看涨|看空|悲观|怕)|"
    r"以前|之前|昨天还|当时|曾经")
OFF_TOPIC = re.compile(r"9\.9元|暗盘净流入|感谢分享|期待.{0,4}(?:更新|输出|老师|文章)|大盘|整个市场|我的账户")
# Recognize explicit numerical stock references without treating unmarked money amounts as tickers.
TICKER = re.compile(r"(?:[（(]|stockCode[:：]\s*|(?<!\w)(?:sh|sz|bj))([036489]\d{5})(?!\d)", re.I)


def clause_vote(text):
    if OFF_TOPIC.search(text) or AMBIGUOUS.search(text):
        return None
    tones = {m.lastgroup for m in POLARITY.finditer(text)}
    positive, negative = "optimism" in tones, "worry" in tones
    if positive and not negative and not re.search(r"[?？]|看好.{0,4}[吗么]", text):
        return 1
    if negative and not positive and (not re.search(r"[?？]|看[空跌].{0,4}[吗么]", text)
                                     or re.search(r"还有救|能出去|出得去|跑得掉|还能出来|我.{0,4}(?:担心|害怕)",text)):
        return -1
    if CALM.search(text) and not (positive or negative):
        return 0
    return None


def emotion_vote(text):
    if re.search(r"暗盘净流[入出]|9\.9元", text):
        return None
    # Separate independent sentences but keep conditional clauses and their outcomes together.
    clauses = re.findall(r"[^。；;！!？?\n]+[？?]?", text)
    tones = {clause_vote(clause) for clause in clauses}
    if re.match(r"(?:我(?:仍然|依然)?|个人)?坚定看好[，,。]",text):
        tones.add(1)
    tones.discard(None)
    if 1 in tones and -1 in tones:
        return None
    return 1 if 1 in tones else -1 if -1 in tones else 0 if 0 in tones else None


def annotate(records, catalog, industries):
    names = {name: code for code, (name, _) in industries.items() if len(name) >= 3}
    names.update({name: code for code, (name, _) in catalog.items() if name != code})
    names.update({"冰山":"000530", "汇洲":"002122", "东海洋":"002086", "九阳":"002242", "龙江":"601188",
                  "华胜":"600410", "克来":"603960"})
    known_codes = industries.keys() | catalog.keys()
    # Group by first character to avoid searching thousands of full names at every position.
    prefixes = defaultdict(list)
    for name in names:
        prefixes[name[0]].append(re.escape(name[1:]))
    name_pattern = re.compile("|".join(re.escape(k)+"(?:"+"|".join(sorted(v,key=len,reverse=True))+")"
                                       for k,v in prefixes.items()))

    @lru_cache(maxsize=25000)
    def targets(text):
        codes = set(TICKER.findall(text))
        codes.update(names[m[0]] for m in name_pattern.finditer(text))
        codes.update(code for code in re.findall(r"(?<![0-9])([036489]\d{5})(?![0-9])",text) if code in known_codes)
        if re.search(r"(?:我的海洋|海洋能不能|海洋下周)(?!王)", text):
            codes.add("002086")
        return codes

    tagged_stock = re.compile(r"\$[^$\n]{1,24}?[（(](\d{6})[)）]\$")
    def stock_section(text, code):
        # Some authors put an opinion after each ticker. A list of tags followed
        # by a common paragraph gives no defensible per-stock assignment.
        tags = list(tagged_stock.finditer(text))
        if len({m[1] for m in tags}) < 2:
            return ""
        sections = []
        for i, tag in enumerate(tags):
            end = tags[i+1].start() if i+1 < len(tags) else len(text)
            segment = text[tag.end():end].strip(" 、,，。；;")
            if len(segment) < 3:
                return ""
            if tag[1] == code:
                if targets(segment) - {code}:
                    return ""
                sections.append(segment)
        return " ".join(sections)

    for code, rows in records.items():
        for row in rows.values():
            text = row["text"]
            explicit = targets(text)
            attributed = explicit == {code}
            if row["kind"] == "主题帖" and (row.get("ambiguous") or len(explicit)>1):
                text = stock_section(text, code)
                attributed = bool(text)
            elif not explicit and row["kind"] != "主题帖":
                parent = rows.get(row.get("parent"), {})
                # An excerpt saved with the reply was already available at collection time.
                context = row.get("context","")
                if parent.get("seen","~") <= row["seen"]:
                    context = parent["text"]
                references = targets(context)
                if not references and not row.get("ambiguous"):
                    root = rows.get(row.get("thread"),{})
                    if root.get("seen","~") <= row["seen"]:
                        references = targets(root["text"])
                attributed = references == {code} and not (row.get("ambiguous") and parent.get("kind")=="主题帖")
            if "该内容已被作者删除" in text or re.search(r"暗盘净流[入出]|9\.9元", text):
                attributed = False
            row["onTarget"] = attributed
            row["emotion"] = emotion_vote(text) if attributed else None


def daily_emotions(rows, basis, asof):
    """Use only speech already observed that day for a live, end-of-day signal."""
    votes = defaultdict(dict)
    for row in sorted(rows, key=lambda r:(r["published"],r["seen"],r["text"])):
        day = row["published"][:10]
        if not row["author"] or not row["onTarget"] or row["seen"] > asof:
            continue
        if basis == "seen" and row["seen"][:10] != day:
            continue
        authors = votes[day]
        authors.setdefault(row["author"],None)
        if row["emotion"] is not None:
            authors[row["author"]] = row["emotion"]

    result, previous = {}, {}
    for day, authors in sorted(votes.items()):
        earliest = (dt.date.fromisoformat(day)-dt.timedelta(days=30)).isoformat()
        optimistic = sum(v == 1 for v in authors.values())
        worried = sum(v == -1 for v in authors.values())
        calm = sum(v == 0 for v in authors.values())
        readable = optimistic + worried + calm
        index = round(100*(optimistic-worried)/len(authors),1) if readable >= MIN_READABLE else None
        shifts = [0,0,0]
        for person, vote in authors.items():
            if vote is None:
                continue
            if person in previous and previous[person][0] >= earliest:
                old = previous[person][1]
                shifts[0] += 1
                shifts[1] += vote > old
                shifts[2] += vote < old
            previous[person] = (day,vote)
        history = [v["index"] for k,v in result.items() if k >= earliest and v["index"] is not None]
        delta = round(index-statistics.median(history),1) if index is not None and len(history)>=5 else None
        result[day] = dict(index=index,authors=len(authors),up=optimistic,down=worried,calm=calm,
                           shifts=shifts,delta=delta)
    return result


def market_pairs(signals, prices, benchmark, start, end, horizon, correlation):
    """One close-to-close outcome per baseline; weekends use the latest eligible daily signal."""
    sessions = sorted(day for day in prices if day <= end)
    grouped = {}
    for day, reading in sorted(signals.items()):
        if start <= day <= end and reading["index"] is not None:
            j = bisect.bisect_right(sessions,day)-1
            if j >= 0:
                grouped[j] = (day,reading["index"])
    ahead, past, excess, evidence = [], [], [], []
    for j,(day,value) in sorted(grouped.items()):
        if j+1 >= horizon:
            prior = math.prod(1+prices[s] for s in sessions[j+1-horizon:j+1])-1
            past.append((value,prior))
        window = sessions[j+1:j+1+horizon]
        if len(window) != horizon:
            continue
        change = 100*(math.prod(1+prices[s] for s in window)-1)
        relative = None
        if all(s in benchmark for s in window):
            relative = round(change-100*(math.prod(1+benchmark[s] for s in window)-1),3)
            excess.append((value,relative))
        ahead.append((value,change))
        evidence.append([sessions[j],window[-1],value,round(change,3),relative,day])
    return dict(prior=[len(past),correlation(past)],forward=[len(ahead),correlation(ahead)],
                relative=[len(excess),correlation(excess)],pairs=evidence[::-1])
