#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""抓取 GFS 最新一轮 2 m 气温分析场，输出「实时气温」图层的数据贴图。

数据源：NOAA NOMADS 的 GFS 0.25°（grib2 过滤下载，只取 TMP@2m，约 1.8 MB）
    https://nomads.ncep.noaa.gov/cgi-bin/filter_gfs_0p25.pl
免费、无需密钥，00/06/12/18 UTC 每天四轮（每轮之后约 3~5 小时出结果）。

输出（assets/tex/）：
    temp-live-data.bin   2048×1024，IEEE half（R16F），单位 ℃
                         行序：row0 = 南纬 90°（对应 DataTexture v=0）
                         列序：col0 = 西经 180°
    temp-live.json       { time, cycle, w, h, bytes, source, fetched }

为什么不是世界气候态那种 4096×2048：GFS 原生 0.25°（1440×720），
2048×1024 已经比源数据细，再大只是插值出来的空胖；4 MB 的体积
每 6 小时更新一次也传得动（OBS，国内直连 1 秒级）。

用法：
    python scripts/fetch_live_temp.py                # 自动找最新可用轮次
    python scripts/fetch_live_temp.py --cycle 2026121712
"""
from __future__ import annotations

import argparse
import datetime as dt
import io
import json
import os
import sys
import tempfile
import urllib.request

import numpy as np

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
OUT_DIR = os.path.join(ROOT, "assets", "tex")
FILTER = "https://nomads.ncep.noaa.gov/cgi-bin/filter_gfs_0p25.pl"
SOURCE = "NOAA GFS 0.25° 2 m 气温分析场"
W, H = 2048, 1024
SIGMA = 1.0          # 输出网格上的高斯平滑（像素），抹掉 0.25° 格点的折线感


def cycle_url(day: str, hour: int) -> str:
    return (FILTER + "?dir=%2Fgfs." + day + "%2F" + ("%02d" % hour) + "%2Fatmos"
            + "&file=gfs.t" + ("%02d" % hour) + "z.pgrb2.0p25.f000"
            + "&var_TMP=on&lev_2_m_above_ground=on"
            + "&subregion=&toplat=90&leftlon=0&rightlon=360&bottomlat=-90")


def grab(day: str, hour: int, timeout: int = 120) -> bytes | None:
    try:
        req = urllib.request.Request(cycle_url(day, hour),
                                     headers={"User-Agent": "atlas-mundi/1.0"})
        with urllib.request.urlopen(req, timeout=timeout) as r:
            if r.status != 200:
                return None
            data = r.read()
    except Exception as e:
        print("  轮次 %s %02dz 不可用：%s" % (day, hour, e))
        return None
    if len(data) < 200000 or not data[:4] == b"GRIB":
        return None
    return data


def candidates(now: dt.datetime) -> list[tuple[str, int]]:
    """从当前 UTC 时间往回枚举 00/06/12/18 轮次（最多 24 小时）。"""
    cur = now.replace(minute=0, second=0, microsecond=0)
    out, seen = [], set()
    for k in range(0, 30):
        t = cur - dt.timedelta(hours=k)
        h = (t.hour // 6) * 6
        key = (t.strftime("%Y%m%d"), h)
        if key in seen:
            continue
        seen.add(key)
        out.append(key)
    return out


def read_grib(data: bytes) -> np.ndarray:
    """grib2 → (721, 1440) 的 ℃ 数组，lat -90..90 升序，lon 0..359.75。"""
    import xarray as xr
    tmp = os.path.join(tempfile.gettempdir(), "atlas_gfs_live.grb2")
    with open(tmp, "wb") as f:
        f.write(data)
    ds = xr.open_dataset(tmp, engine="cfgrib", backend_kwargs={"indexpath": ""})
    try:
        t2m = ds["t2m"] if "t2m" in ds else ds[list(ds.data_vars)[0]]
        arr = np.asarray(t2m.values, dtype=np.float32) - 273.15
    finally:
        ds.close()
        try:
            os.remove(tmp)
        except OSError:
            pass
    if arr.shape[0] != 721 or arr.shape[1] != 1440:
        raise ValueError("GFS 网格尺寸不对：%r" % (arr.shape,))
    return arr


def build_field(arr: np.ndarray) -> np.ndarray:
    """把 GFS 0..360 经度卷到 -180..180，插值到 2048×1024（row0=南）。"""
    import cv2
    # 经度：col0 现在是 180°E，滚到 -180
    arr = np.roll(arr, arr.shape[1] // 2, axis=1)
    # 纬度：cfgrib 给的是 -90..90 升序 → row0 已是南极，正好对应 v=0
    small = cv2.resize(arr, (W, H), interpolation=cv2.INTER_CUBIC)
    if SIGMA > 0:
        small = cv2.GaussianBlur(small, (0, 0), SIGMA)
    return np.clip(small, -80.0, 60.0)


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--cycle", default="", help="YYYYMMDDHH，留空自动找最新")
    ap.add_argument("--out", default="", help="输出 bin 路径，默认 assets/tex/temp-live-data.bin")
    a = ap.parse_args()

    now = dt.datetime.utcnow()
    if a.cycle:
        cands = [(a.cycle[:8], int(a.cycle[8:10]))]
    else:
        cands = candidates(now)

    data, used = None, None
    for day, hour in cands[:8]:
        print("尝试 GFS %s %02dz …" % (day, hour))
        data = grab(day, hour)
        if data:
            used = (day, hour)
            break
    if not data:
        print("没有拿到任何可用的 GFS 轮次")
        return 1

    print("  使用 %s %02dZ，%0.2f MB" % (used[0], used[1], len(data) / 1048576))
    arr = read_grib(data)
    print("  原始场 %.1f ~ %.1f ℃  均值 %.1f" % (arr.min(), arr.max(), arr.mean()))
    field = build_field(arr)

    out = a.out or os.path.join(OUT_DIR, "temp-live-data.bin")
    q = field.astype("<f2")
    q.tofile(out)
    print("  写出 %s  %d×%d  %0.2f MB" % (out, W, H, os.path.getsize(out) / 1048576))

    t = dt.datetime.strptime(used[0] + "%02d" % used[1], "%Y%m%d%H")
    meta = {
        "time": t.strftime("%Y-%m-%dT%H:%M:00Z"),
        "cycle": used[0] + "%02d" % used[1],
        "source": SOURCE,
        "w": W,
        "h": H,
        "bytes": os.path.getsize(out),
        "tmin": round(float(field.min()), 1),
        "tmax": round(float(field.max()), 1),
        "fetched": dt.datetime.utcnow().strftime("%Y-%m-%dT%H:%M:%S"),
    }
    mp = os.path.join(os.path.dirname(out), "temp-live.json")
    with open(mp, "w", encoding="utf-8") as f:
        json.dump(meta, f, ensure_ascii=False, indent=1)
    print("  元数据 %s: %s" % (mp, meta["time"]))
    return 0


if __name__ == "__main__":
    sys.exit(main())
