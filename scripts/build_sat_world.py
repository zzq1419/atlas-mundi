# -*- coding: utf-8 -*-
"""烘一张「卫星世界底图」：sat-world.webp（2048×2048，Web 墨卡托整幅世界）。

为什么需要它
-----------
原来世界视角用 8K 底图（earth-day-8k.webp），放缩到 camZ<2.35 才切成 Esri
卫星瓦片。两套图的色调完全不一样，每次换视角都从瓦片跳回 8K、再跳回瓦片，
中间还夹着 5~6 秒的等待。现在「卫星」是一个独立图层：

    · 卫星图层开 → 整颗球都用 Esri World Imagery：世界视角直接铺这张 z3
      世界底图（与区域瓦片同源、同色调），放大后再叠区域高倍瓦片；
    · 卫星图层关 → 回到仓库里的 8K 底图。

为什么是 2048 / z3
------------------
z3 整幅世界是 8×8=64 块 256px 瓦片，拼起来正好 2048×2048（2 的幂，可开
mipmap），全球视角清晰度够用；64 张瓦片一次烘好存成一张 webp（约 350KB），
运行时只发一个 OBS 请求，不再受 Esri 单域名 6 连接 × 每张 ~0.9s 的限制。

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
CACHE = os.path.join(ROOT, ".cache", "sat-z3")
Z = 3
N = 1 << Z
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
            with open(p, "wb") as f:
                f.write(data)
            return p
        except Exception as e:  # noqa: BLE001
            last = e
    raise RuntimeError("tile %d/%d/%d failed: %s" % (Z, x, y, last))


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--force", action="store_true")
    args = ap.parse_args()

    jobs = [(x, y) for y in range(N) for x in range(N)]
    with ThreadPoolExecutor(max_workers=12) as ex:
        paths = list(ex.map(lambda xy: fetch(xy[0], xy[1], args.force), jobs))
    print("tiles:", len(paths))

    im = Image.new("RGB", (N * TS, N * TS))
    for idx, (x, y) in enumerate(jobs):
        im.paste(Image.open(paths[idx]).convert("RGB"), (x * TS, y * TS))
    os.makedirs(os.path.dirname(OUT), exist_ok=True)
    im.save(OUT, quality=84, method=6)
    print("wrote", OUT, im.size, os.path.getsize(OUT), "bytes")


if __name__ == "__main__":
    sys.exit(main())
