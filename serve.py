"""Serve only the public dashboard and refresh after 18:00 Shanghai time."""
import argparse
import datetime as dt
import json
import logging
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlsplit

from research import ROOT, STATE, clock, update


def daily(stop):
    while not stop.is_set():
        try:
            now = clock()
            state = json.loads(STATE.read_text()) if STATE.exists() else {}
            last_stamp = state.get("lastDailyUpdate") or state.get("updated")
            last = dt.datetime.fromisoformat(last_stamp) if last_stamp else None
            due = now.replace(hour=18, minute=0, second=0, microsecond=0)
            if now < due:
                due -= dt.timedelta(days=1)
            failed = state.get("rankStatus")!="成功" or any(
                state.get("status",{}).get(c,{}).get("feed")!="成功" for c in state.get("active",[]))
            if last is None or last < due or (failed and now-last >= dt.timedelta(hours=3)):
                update(5)
        except Exception:
            logging.exception("Daily refresh failed")
        stop.wait(60)


class Dashboard(BaseHTTPRequestHandler):
    def do_GET(self):
        path = urlsplit(self.path).path
        if path in ("/", "/index.html"):
            data = (ROOT/"index.html").read_bytes()
            mime = "text/html"
        elif path in ("/updated", "/updated.txt"):
            data = json.loads(STATE.read_text())["updated"].encode()
            mime = "text/plain"
        else:
            self.send_error(404)
            return
        self.send_response(200)
        self.send_header("Content-Type",mime+"; charset=utf-8")
        self.send_header("Cache-Control","no-cache")
        self.send_header("Content-Length",str(len(data)))
        self.end_headers()
        self.wfile.write(data)


if __name__=="__main__":
    p=argparse.ArgumentParser()
    p.add_argument("--port",type=int,default=3000)
    port=p.parse_args().port
    if not (ROOT/"index.html").exists() or not STATE.exists():
        update(5)
    with ThreadingHTTPServer(("0.0.0.0",port),Dashboard) as server:
        stop=threading.Event()
        threading.Thread(target=daily,args=(stop,),daemon=True).start()
        try:
            server.serve_forever()
        finally:
            stop.set()
