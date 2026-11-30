import datetime as dt
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from backfill import gather, merge, topic_pages
from discussions import comments
from research import TZ, collect
from trading_calendar import closures


class HistoryTests(unittest.TestCase):
    def test_extend_archive_reuses_covered_days_and_keeps_later_replies(self):
        stamp = dt.datetime(2026, 11, 30, 18, tzinfo=TZ)
        old = {"published": "2026-11-14", "seen": "2026-11-14"}
        previous = dict(start="2026-11-01", end="2026-11-30",
                        stocks={"A": dict(rows={"old": old}, pages=9, threads=2, errors=0)})

        def topics(code, first, last, stamp, known):
            row = dict(published=first, seen="2026-11-30", commentCount=1, url="sample", text=code)
            return {first: row}, 1, 0

        def replies(key, *args, **kwargs):
            return {"old": dict(old, seen="2026-11-30"),
                    f"reply-{key}": dict(published="2026-11-23", seen="2026-11-30")}, 0

        with tempfile.TemporaryDirectory() as cache, patch("backfill.clock", return_value=stamp), \
             patch("backfill.WATCH", {"A": "A"}), patch("backfill.collect") as hot, \
             patch("backfill.topic_pages", side_effect=topics) as fetch, \
             patch("backfill.comments", side_effect=replies), patch("backfill.time.sleep"):
            archive = gather({}, 90, Path(cache), previous)
        hot.assert_not_called()
        sampled = []
        for call in fetch.call_args_list:
            first, last = map(dt.date.fromisoformat, call.args[1:3])
            sampled.extend(first + dt.timedelta(days=n) for n in range((last-first).days + 1))
        expected = [dt.date(2026, 9, 2) + dt.timedelta(days=n) for n in range(60)]
        self.assertEqual(sorted(sampled), expected)
        self.assertEqual((archive["start"], archive["end"]), ("2026-09-02", "2026-11-30"))
        part = archive["stocks"]["A"]
        self.assertEqual((part["pages"], part["threads"], part["errors"]), (15, 8, 0))
        self.assertEqual(part["rows"]["old"], old)
        self.assertEqual(part["rows"]["reply-2026-09-02"]["published"], "2026-11-23")

    def test_calendar_holidays_and_missing_prices(self):
        first,last=dt.date(2026,9,24),dt.date(2026,10,10)
        old=closures({},first,last)
        self.assertTrue(set(f"2026-10-{n:02}" for n in range(1,8))<=old)
        self.assertIn("2026-09-25",old)
        self.assertNotIn("2026-09-30",old)
        self.assertNotIn("2026-10-08",old)
        # Known exchange sessions remain open even if this particular stock has no quote.
        state={"marketSessions":["2027-06-10","2027-06-14","2027-06-15"]}
        got=closures(state,dt.date(2027,6,10),dt.date(2027,6,16))
        self.assertIn("2027-06-11",got)
        self.assertNotIn("2027-06-14",got)
        self.assertNotIn("2027-06-16",got)

    def test_feed_with_constant_score_advances_by_time(self):
        page=lambda t:dict(last_score=-1,last_publish_time=t,has_more=True,feed=[])
        with patch('research.read_feed',side_effect=[page(300),page(200),page(200)]) as read,patch('research.time.sleep'):
            collect('000530',dt.datetime(2026,11,30,18,tzinfo=TZ),10)
        self.assertEqual([c.args[0].get("lastPublishTime") for c in read.call_args_list],[None,300,200])

    def test_history_window_uses_publish_date_not_observation_date(self):
        stamp=dt.datetime(2026,11,30,12,tzinfo=TZ)
        records={'near':{'published':'2026-11-01T10:00:00'},'old':{'published':'2026-10-31T23:59:59'}}
        with patch('backfill.read_feed',return_value=dict(feed=[],has_more=False)),patch('backfill.parse_feed',return_value=records),patch('backfill.time.sleep'):
            rows,pages,errors=topic_pages('000530','2026-11-01','2026-11-30',stamp,{})
        self.assertEqual((list(rows),pages,errors),(['near'],30,0))

    def test_comments_continue_when_server_caps_page_size(self):
        now = dt.datetime(2026,11,30,12,tzinfo=TZ)
        pages = []
        def get(url, params):
            pages.append((params["page"],params["cid"]))
            ids = range(1,21) if len(pages)==1 else [21]
            rows = [dict(id=k,uid=8,ctime=now.timestamp()-1,content="讨论") for k in ids]
            return dict(status_code=0,data=dict(comments=rows,comment_count=21))
        post=dict(url="https://c.10jqka.com.cn/m/post/discussDetail/?contentId=q",text="原文")
        with patch("discussions.time.sleep"):
            got,errors=comments("root",post,"000530",get,str,lambda:now,lambda *_:(0,[]))
        self.assertEqual((len(got),errors),(21,0))
        self.assertEqual(pages,[(1,"0"),(2,"20")])

    def test_merge_preserves_observation_times_and_daily_sampling(self):
        state={"posts":{"A":{"x":{"seen":"2026-11-01"}}},"updated":"2026-11-29","captures":{"A":["2026-11-29"]}}
        bundle=dict(start="2026-11-01",end="2026-11-30",observed="2026-11-30",
                    stocks={"A":dict(rows={"x":{"seen":"2026-11-30"},"y":{"published":"2026-11-02","seen":"2026-11-30"}},pages=2,threads=3,errors=0)})
        self.assertTrue(merge(state,bundle))
        self.assertEqual(state["posts"]["A"]["x"]["seen"],"2026-11-01")
        self.assertEqual(state["posts"]["A"]["y"]["seen"],"2026-11-30")
        self.assertEqual(state["lastDailyUpdate"],"2026-11-29")
        self.assertEqual(state["captures"],{"A":["2026-11-29"]})
        self.assertFalse(merge(state,bundle))
