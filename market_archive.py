"""Read the six daily-return series from a checksummed investment_data release."""
import datetime as dt
import hashlib
import json
import math
import struct
import tarfile
import tempfile
import urllib.request

RELEASE = "https://github.com/chenditc/investment_data/releases/latest/download/"


def latest_returns(stocks, cached_date):
    with urllib.request.urlopen(RELEASE+"qlib_bin.manifest.json", timeout=20) as response:
        manifest = json.load(response)
    target = dt.date.fromisoformat(manifest["target_trade_date"]).isoformat()
    if target <= cached_date:
        return target, {}
    tag = dt.date.fromisoformat(manifest["release_tag"]).isoformat()
    url = RELEASE.split("latest/download")[0] + "download/" + tag + "/qlib_bin.tar.gz"
    required = {("sh" if c.startswith("6") else "sz")+c for c in stocks}
    with tempfile.TemporaryFile() as tmp:
        digest = hashlib.sha256()
        size = manifest["archive_size_bytes"]
        if not 0 < size <= 2_000_000_000:
            raise ValueError("归档大小异常")
        with urllib.request.urlopen(url, timeout=60) as response:
            while block := response.read(1024*1024):
                tmp.write(block)
                digest.update(block)
                if tmp.tell() > size:
                    raise ValueError("归档长度超出清单")
        if tmp.tell()!=size or "sha256:"+digest.hexdigest()!=manifest["archive_sha256"]:
            raise ValueError("行情归档校验失败")
        tmp.seek(0)
        series = {}
        calendar = []
        with tarfile.open(fileobj=tmp,mode="r|gz") as archive:
            for entry in archive:
                parts=entry.name.split("/")
                if parts[-2:]==["calendars","day.txt"]:
                    calendar=archive.extractfile(entry).read().decode().splitlines()
                if len(parts)>=2 and parts[-2] in required and parts[-1]=="change.day.bin":
                    raw=archive.extractfile(entry).read()
                    series[parts[-2][2:]]=struct.unpack("<"+"f"*(len(raw)//4),raw)
    if target not in calendar or set(series)!=set(stocks):
        raise ValueError("归档缺少日期或标的")
    result={}
    cutoff=(dt.date.fromisoformat(target)-dt.timedelta(days=400)).isoformat()
    for code,values in series.items():
        start=int(values[0])
        result[code]={calendar[start+i]:round(v,8) for i,v in enumerate(values[1:])
                      if cutoff<=calendar[start+i]<=target and math.isfinite(v) and v > -1}
    return target,result
