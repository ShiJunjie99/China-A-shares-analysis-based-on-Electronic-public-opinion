import datetime as dt
import unittest
from unittest.mock import patch

from research import TZ, associations, collect, correlation, label


class ResearchTests(unittest.TestCase):
    def test_rules(self):
        self.assertEqual(label("我不看好该股",False)[0],-1)
        self.assertEqual(label("这个位置不是加仓的好位置",False)[0],0)
        self.assertEqual(label("还能看多吗？",False)[0],0)
        self.assertEqual(label("我看好",True)[0],0)

    def test_weekend_and_point_in_time(self):
        bars={"2026-11-20":.03,"2026-11-23":.04,"2026-11-24":.01}
        rows=[{"published":"2026-11-21","seen":"2026-11-24","score":1},
              {"published":"2026-11-22","seen":"2026-11-24","score":-1}]
        out=associations(rows,bars,"published",1,"2026-11-24","stance",[])
        self.assertEqual(out["forward"],[1,None])
        self.assertEqual(associations(rows,bars,"seen",1,"2026-11-24","stance",[])["forward"],[0,None])
        self.assertEqual(associations([],bars,"seen",1,"2026-11-24","attention",["2026-11-21"])["forward"],[1,None])
        self.assertEqual(associations(rows,bars,"published",5,"2026-11-24","attention",[])["forward"],[0,None])

    def test_rank_and_support(self):
        self.assertIsNone(correlation([(1,2)]*12))
        self.assertIsNone(correlation([(i,i) for i in range(9)]))
        self.assertEqual(correlation([(i//2,-i//2) for i in range(0,24,2)]),-1)
        self.assertEqual(correlation([(i//2,2*(i//2)) for i in range(12)]),1)

    def test_duplicate_and_article_filter(self):
        stamp=dt.datetime(2026,11,28,18,tzinfo=TZ)
        info=dict(id="p",ctime=stamp.timestamp(),community_biz_type=1)
        post={"info":info,"abstract":{"content":"看多招商银行"},"author":{"id":"example"}}
        data={"status_code":0,"data":{"feed":[post,post,{**post,"info":{**info,"id":"x","community_biz_type":2}}]}}
        with patch("research.get",return_value=data):
            rows=collect("600036",stamp,1)
        self.assertEqual(list(rows),["p"])
        self.assertNotEqual(rows["p"]["author"],"example")
        self.assertEqual(rows["p"]["score"],1)


if __name__=="__main__":
    unittest.main()
