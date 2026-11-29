import datetime as dt
import unittest

from cohorts import clusters, profiles, cohort_stats, frozen_turns, turn_outcomes
from discussions import comments
from pools import select_pool, tracked_codes, WATCH
from research import TZ, associations, label, plain


class CommunityTests(unittest.TestCase):
    def test_pool_selection_and_expiry(self):
        rates={str(n):n/100 for n in range(15)}
        industries={c:[c,str(int(c)//3)] for c in rates}
        day=select_pool(rates,industries)
        self.assertEqual([len(day["market"]),len(day["sectors"])],[10,3])
        self.assertEqual(day["sectors"][0]["leaders"][0][0],"14")
        sessions=[f"2026-11-{n:02}" for n in [19,20,23,24,25,26,27]]
        book={sessions[0]:day}
        self.assertIn("14",tracked_codes(book,sessions[:-1]))
        self.assertEqual(tracked_codes(book,sessions),list(WATCH))

    def test_comment_dates_identity_and_context(self):
        now=dt.datetime(2026,11,29,14,tzinfo=TZ)
        child=dict(id=3,uid=8,ctime=now.timestamp()-20,content="我看多")
        row=dict(id=2,uid=7,ctime=now.timestamp()-60,content="看好",child_comments=[child])
        post=dict(url="https://c.10jqka.com.cn/m/post/discussDetail/?contentId=q",text="原帖",ambiguous=False)
        got,errors=comments("1",post,"000530",lambda *args:{"status_code":0,"data":{"comments":[row,row]}},
                           plain,lambda:now,label)
        self.assertEqual(errors,0)
        self.assertEqual(len(got),2)
        self.assertEqual(got["c:1:3"]["parent"],"c:1:2")
        self.assertEqual(got["c:1:3"]["context"],"看好")
        self.assertEqual(got["c:1:2"]["published"][:10],"2026-11-29")

    def test_profiles_point_in_time_and_switches(self):
        cat={"1":["测试","行业"]}
        def row(day,seen,score):
            return dict(author="a",published=day+"T09:00:00+08:00",seen=seen+"T18:00:00+08:00",
                        topics=["基本面"],text="测试",score=score)
        rows={"1":{"x":row("2026-11-24","2026-11-24",-1),"y":row("2026-11-25","2026-11-25",-1),
                   "z":row("2026-11-26","2026-11-26",1)}}
        asof="2026-11-26T18:01:00+08:00"
        self.assertEqual(frozen_turns(rows,cat,{},asof)["1"][0][1:],[1,0])
        rows["1"]["y"]["seen"]="2026-11-26T18:00:00+08:00"
        self.assertEqual(frozen_turns(rows,cat,{},asof),{})
        groups,members=profiles(rows,cat,{},asof)
        stats=cohort_stats(rows["1"].values(),members,groups,"2026-11-24","2026-11-26")
        self.assertEqual(stats[0]["up"],1)
        self.assertEqual(clusters([[0,1],[0,1]],4),[0,0])

    def test_author_vote_and_matched_industry(self):
        a={"published":"2026-11-28","seen":"2026-11-28","author":"a","score":1}
        b=dict(a,author="b",score=-1,published="2026-11-29")
        bars={"2026-11-27":0.01,"2026-11-30":.05}
        paired=associations([a,a,b],bars,"published",1,"2026-11-30","authors",[],{"2026-11-30":.01})
        self.assertEqual(paired["pairs"][0][2:],[0,5,4])
        obs={"2026-11-29":{"1":[["基本面",2,1]]}}
        self.assertEqual(turn_outcomes(obs,"1",bars,{"2026-11-30":.01})[0][-1]["1"],[5,4])
        self.assertNotIn("5",turn_outcomes(obs,"1",bars,{})[0][-1])
