# -*- coding: utf-8 -*-
"""烘一张「卫星世界底图」：sat-world.webp（4096×4096，Web 墨卡托整幅世界）。

为什么用 z6 而不是 z3
--------------------
Esri World Imagery 的 z0~z5 是一套很旧的低清全球底图（发蓝、发灰、有云），
和 z6 以上的高清影像色调差得离谱（实测中东 z3 均值 [114,127,110] vs
z8 [226,202,163]，东南亚 z3 [62,94,78] vs z8 [17,49,63]）。以前世界底图用
z3 拼 2048²，任何"区域高倍瓦片只盖住一部分"的时刻都会露出发蓝的老底图，
整屏像打补丁（条带 + 色差）。

现在世界底图直接用 z6 整幅拼图（64×64=4096 块 256px 瓦片），每块缩到
64px 拼成 4096×4096（2 的幂，可开 mipmap）：和 z6 以上区域瓦片是同一级
影像数据，色调一致。运行时只发一个 OBS 请求（约 1~2MB），不受 Esri 单域名
6 连接 × 每张 ~0.9s 的限制；区域高倍瓦片从 z6 起步，低清占位/粗档也全部
来自 z6 及以上的同一套影像，整颗球从世界视角一路放大到最大都不再出现
两套数据拼在一起的色块。

用法：
    python scripts/build_sat_world.py            # 复用缓存瓦片
    python scripts/build_sat_world.py --force    # 重新下载全部瓦片

数据来源：Esri World Imagery
（https://server.arcgisonline.com/ArcGIS/rest/services/World_Imagery/MapServer）
"""
from __future__ import annotations

import argparse
import os
import sys
import urllib.request
from concurrent.futures import ThreadPoolExecutor

from PIL import Image

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
OUT = os.path.join(ROOT, "assets", "tex", "sat-world.webp")
CACHE = os.path.join(ROOT, ".cache", "sat-z6")
Z = 6
N = 1 << Z
CELL = 64                 # 每块 z6 瓦片缩到 64px → 总图 64×64=4096
TS = 256
URL = "https://server.arcgisonline.com/ArcGIS/rest/services/World_Imagery/MapServer/tile/%d/%d/%d"


def fetch(x: int, y: int, force: bool) -> str:
    os.makedirs(CACHE, exist_ok=True)
    p = os.path.join(CACHE, f"{Z}_{x}_{y}.jpg")
    if os.path.isfile(p) and os.path.getsize(p) > 500 and not force:
        return p
    url = URL % (Z, y, x)
    last = None
    for _ in range(4):
        try:
            req = urllib.request.Request(url, headers={"User-Agent": "atlas-mundi/1.0"})
            with urllib.request.urlopen(req, timeout=30) as r:
                data = r.read()
            if len(data) < 500:
                raise RuntimeError("short tile %d" % len(data))
            tmp = p + ".tmp"
            with open(tmp, "wb") as f:
                f.write(data)
            os.replace(tmp, p)
            return p
        except Exception as e:  # noqa: BLE001
            last = e
    raise RuntimeError("tile %d/%d/%d failed: %s" % (Z, x, y, last))


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--force", action="store_true")
    args = ap.parse_args()

    jobs = [(x, y) for y in range(N) for x in range(N)]
    done = [0]

    def work(xy):
        p = fetch(xy[0], xy[1], args.force)
        done[0] += 1
        if done[0] % 256 == 0:
            print("fetched %d/%d" % (done[0], len(jobs)), flush=True)
        return p

    print("downloading z%d world: %d tiles..." % (Z, len(jobs)), flush=True)
    with ThreadPoolExecutor(max_workers=20) as ex:
        paths = list(ex.map(work, jobs))
    print("tiles:", len(paths), flush=True)

    size = N * CELL
    im = Image.new("RGB", (size, size))
    for idx, (x, y) in enumerate(jobs):
        t = Image.open(paths[idx]).convert("RGB")
        if t.size != (TS, TS):
            t = t.resize((TS, TS), Image.LANCZOS)
        t = t.resize((CELL, CELL), Image.LANCZOS)
        im.paste(t, (x * CELL, y * CELL))
    os.makedirs(os.path.dirname(OUT), exist_ok=True)
    im.save(OUT, quality=80, method=6)
    print("wrote", OUT, im.size, os.path.getsize(OUT), "bytes")


if __name__ == "__main__":
    sys.exit(main())
