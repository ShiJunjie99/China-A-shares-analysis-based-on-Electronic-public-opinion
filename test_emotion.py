import unittest

from emotion import annotate, daily_emotions, emotion_vote, market_pairs
from research import correlation


class EmotionTests(unittest.TestCase):
    def test_conversational_emotions(self):
        for text, vote in [
            ("他还有救吗？", -1), ("我对冰山很有信心", 1), ("我不担心", 1),
            ("我不看好", -1), ("我先观望", 0), ("今天跌停了", None),
            ("周末快乐", None), ("你觉得还能看多吗？", None),
            ("我很乐观，但也担心", None), ("不要恐慌", None), ("资金都是看涨态度", None),
        ]:
            with self.subTest(text=text):
                self.assertEqual(emotion_vote(text),vote)

    def test_target_context_and_separate_opinions(self):
        stamp = "2026-11-28T18:00:00+08:00"
        catalog = {"000530":["冰山冷热","机械"],"002086":["东方海洋","医药"]}
        def post(text):
            return dict(text=text,kind="主题帖",seen=stamp)
        def reply(text,root):
            return dict(text=text,kind="评论",seen=stamp,parent=root,thread=root)
        rows = {"multi":post("$冰山冷热(000530)$ $东方海洋(002086)$ 我很担心"),
                "split":post("$冰山冷热(000530)$ 我很有信心 $东方海洋(002086)$ 我很担心"),
                "root":post("冰山冷热今天跌停了"), "q":reply("他还有救吗？","root"),
                "praise":reply("老师太厉害了","root"),"wrong":reply("我只关心我的海洋能不能突破前高","root"),
                "ambiguous":reply("我很有信心","multi")}
        records = {code:{k:r.copy() for k,r in rows.items()} for code in catalog}
        annotate(records,catalog,{})
        ice,sea = records["000530"],records["002086"]
        self.assertEqual((ice["split"]["emotion"],sea["split"]["emotion"]),(1,-1))
        self.assertFalse(ice['multi']['onTarget'])
        self.assertFalse(ice['ambiguous']['onTarget'])
        self.assertEqual(ice['q']['emotion'],-1)
        self.assertIsNone(ice['praise']['emotion'])
        self.assertFalse(ice['wrong']['onTarget'])
        self.assertTrue(sea['wrong']['onTarget'])
        self.assertFalse(sea['q']['onTarget'])

    def test_votes_coverage_and_information_cutoff(self):
        def vote(author, day, time, value, seen=None):
            return dict(author=author,published=day+"T"+time,seen=seen or day+"T18:00:00",
                        emotion=value,onTarget=True,text="")
        day="2026-11-23"
        rows=[vote("a",day,"09:00",1),vote("a",day,"10:00",-1),vote("a",day,"11:00",None),
              vote("b",day,"09:00",1),vote("c",day,"09:00",0),
              vote("d",day,"09:00",None),vote("",day,"09:00",1),
              vote("e",day,"10:00",1,"2026-11-24T18:00:00"),
              vote("a","2026-11-24","10:00",1),vote("f",day,"12:00",-1,"2026-12-01T18:00:00")]
        live=daily_emotions(rows,"seen","2026-11-24T18:00:00")
        self.assertEqual((live[day]["index"],live[day]["authors"],live[day]["calm"]),(0,4,1))
        self.assertIsNone(live["2026-11-24"]["index"])
        self.assertEqual(live["2026-11-24"]["shifts"],[1,1,0])
        self.assertEqual(daily_emotions(rows,"published","2026-11-24T18:00:00")[day]["index"],20)

    def test_latest_weekend_signal_pairs_once(self):
        signals={d:{"index":v} for d,v in [("2026-11-27",10),("2026-11-28",-10),("2026-11-29",-25),("2026-11-30",5)]}
        bars={"2026-11-27":.02,"2026-11-30":-.03,"2026-12-01":.05}
        r=market_pairs(signals,bars,{"2026-11-30":-.01},"2026-11-27","2026-11-30",1,correlation)
        self.assertEqual(r["forward"],[1,None])
        self.assertEqual(r["pairs"],[["2026-11-27","2026-11-30",-25,-3,-2,"2026-11-29"]])
        self.assertEqual(market_pairs(signals,bars,{},"2026-11-27","2026-11-30",5,correlation)["pairs"],[])
