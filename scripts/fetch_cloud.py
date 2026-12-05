#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""抓取当天的全球真彩色云图，输出等距圆柱 WebP，供"今日云图"图层使用。

数据源：NASA GIBS（Global Imagery Browse Services）
    VIIRS NOAA-20 每日真彩色合成，EPSG:4326 等距圆柱，免费、无需密钥。

为什么不用 Himawari / GOES：
    地球静止卫星是圆盘投影（正交），贴到球面上要先重投影；
    而且单颗只覆盖约三分之一的地球。教学要的是"一整颗球上的云"，
    极轨卫星的每日全球合成更合适。

为什么要回溯日期：
    VIIRS 的当日合成通常滞后 1 天，遇到处理延迟会滞后 2~3 天。
    这里从 T-1 往前试，直到拿到一张有内容的图（全白图只有 12KB）。

极地处理：
    真彩色依赖可见光，极夜区是纯黑。直接贴到球上是一顶黑帽，
    和 earth-day.webp 的深蓝极地不协调，所以用同色渐变补上。

用法：
    python scripts/fetch_cloud.py                     # 自动找最近可用日期
    python scripts/fetch_cloud.py --date 2026-12-04   # 指定日期
    python scripts/fetch_cloud.py --size 4096         # 更高分辨率
"""
from __future__ import annotations

import argparse
import datetime as dt
import io
import json
import os
import sys
import urllib.request

import numpy as np
from PIL import Image

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
OUT_DIR = os.path.join(ROOT, "assets", "tex")
LAYER = "VIIRS_NOAA20_CorrectedReflectance_TrueColor"
WMS = "https://gibs.earthdata.nasa.gov/wms/epsg4326/best/wms.cgi"
NIGHT = np.array([11, 23, 51], dtype=np.float32)   # 与 earth-day.webp 的极地同色
FEATHER = 36                                        # 接缝羽化行数


def wms_url(date: str, w: int, h: int) -> str:
    return (f"{WMS}?SERVICE=WMS&VERSION=1.1.1&REQUEST=GetMap"
            f"&LAYERS={LAYER}&FORMAT=image/jpeg"
            f"&WIDTH={w}&HEIGHT={h}&BBOX=-180,-90,180,90"
            f"&SRS=EPSG:4326&TIME={date}")


def grab(date: str, w: int, h: int, timeout: int = 90) -> bytes | None:
    req = urllib.request.Request(wms_url(date, w, h),
                                 headers={"User-Agent": "atlas-mundi/1.0"})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            data = r.read()
    except Exception as e:
        print(f"  {date} 请求失败: {str(e)[:80]}")
        return None
    # 没有数据的日期返回一张纯白小图（约 12KB）
    if len(data) < 100_000:
        print(f"  {date} 无有效数据（{len(data)/1024:.0f}KB）")
        return None
    return data


def strip_seams(img: Image.Image) -> Image.Image:
    """削掉极轨拼接的竖条纹。

    VIIRS 是逐轨扫描再拼成全球图的，相邻轨道重叠处整列偏亮（实测 4~34px 宽、
    亮度 +5~17）。原图上很淡，但贴到球面上经度被压缩，反而更显眼 ——
    看起来像"地球上有一条白线"，学生容易误当成地理现象。

    做法是按列压回基线：找出整列偏亮的段，只调这一列的亮度，
    列内的云纹原样保留（换像素会在边缘留下方块，比原条纹更难看）。

    注意：这样只能减弱、不能消除。剩下的浅竖条是轨道间隙的填充，
    属于 VIIRS 每日合成的固有特征；硬修会引入比它更明显的伪影。
    """
    a = np.asarray(img.convert("RGB")).astype(np.float32)
    h = a.shape[0]
    try:
        from scipy.ndimage import median_filter
    except ImportError:
        print("  没有 scipy，跳过去接缝")
        return img

    band = a[int(h * 0.30):int(h * 0.80)]      # 避开极地，那里本来就有大片纯色
    col = band.mean(axis=(0, 2))
    base = median_filter(col, size=101, mode="wrap")
    raw = (col - base) > 6.0

    # 只处理"窄且整列偏亮"的连续段：真实的云带通常更宽，不会误伤
    segs, start = [], None
    for i, m in enumerate(raw):
        if m and start is None:
            start = i
        if not m and start is not None:
            if 3 <= i - start <= 45:
                segs.append((start, i - 1))
            start = None
    if start is not None and 3 <= len(raw) - start <= 45:
        segs.append((start, len(raw) - 1))

    n = sum(e - s + 1 for s, e in segs)
    if n == 0:
        print("  没有检出竖条纹")
        return img
    print(f"  去竖条纹：{len(segs)} 段 / {n} 列（占 {n / a.shape[1] * 100:.1f}%）")

    # 按列压回基线：只调这一整列的亮度，列内的云纹结构原样保留。
    # 直接换像素（中值替换）会在边缘留下明显的方块，比原来的条纹更难看。
    for s, e in segs:
        g = base[s:e + 1] / np.maximum(col[s:e + 1], 1.0)
        g = np.clip(g, 0.82, 1.18)
        a[:, s:e + 1, :] *= g[None, :, None]
    return Image.fromarray(a.clip(0, 255).astype(np.uint8))


def fix_poles(img: Image.Image) -> Image.Image:
    """把极夜的黑边补成深蓝渐变，避免贴到球上是一顶黑帽。"""
    a = np.asarray(img.convert("RGB")).astype(np.float32)
    h = a.shape[0]
    rowmean = a.mean(axis=(1, 2))
    top = 0
    while top < h and rowmean[top] < 8:
        top += 1
    bot = h - 1
    while bot > 0 and rowmean[bot] < 8:
        bot -= 1

    if top > 0:
        avg = a[top].mean(axis=0)          # 用列平均色，避免逐列渐变出竖条
        a[:max(top - FEATHER, 0)] = NIGHT
        for i in range(max(top - FEATHER, 0), top):
            t = (i - (top - FEATHER)) / FEATHER
            t = t * t * (3 - 2 * t)        # smoothstep
            a[i] = NIGHT * (1 - t) + avg * t

    if bot < h - 1:
        avg = a[bot].mean(axis=0)
        a[bot + 1:] = avg

    print(f"  极地处理：顶部补 {top} 行，底部补 {h - 1 - bot} 行")
    return Image.fromarray(a.clip(0, 255).astype(np.uint8))


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--date", default="", help="YYYY-MM-DD，留空则自动回溯")
    ap.add_argument("--size", type=int, default=2048, help="宽度，高度取一半")
    ap.add_argument("--days", type=int, default=7, help="最多回溯几天")
    ap.add_argument("--out", default="", help="输出路径，默认 assets/tex/cloud-today.webp")
    a = ap.parse_args()

    w, h = a.size, a.size // 2

    if a.date:
        candidates = [a.date]
    else:
        today = dt.date.today()
        candidates = [(today - dt.timedelta(days=i)).isoformat()
                      for i in range(1, a.days + 1)]

    print(f"抓取 {LAYER}，{w}×{h}，候选日期 {len(candidates)} 个")
    data, used = None, None
    for d in candidates:
        data = grab(d, w, h)
        if data:
            used = d
            break

    if not data:
        print("没有拿到任何有效数据")
        return 1

    print(f"  使用 {used}，原始 {len(data)/1024:.0f} KB")
    img = Image.open(io.BytesIO(data))
    img = strip_seams(img)
    img = fix_poles(img)

    out = a.out or os.path.join(OUT_DIR, "cloud-today.webp")
    img.save(out, "WEBP", quality=82, method=6)
    size_kb = os.path.getsize(out) / 1024
    print(f"  写出 {out}  {size_kb:.0f} KB")

    meta = {
        "date": used,
        "layer": LAYER,
        "source": "NASA GIBS",
        "width": w,
        "height": h,
        "bytes": os.path.getsize(out),
        "fetched": dt.datetime.now().isoformat(timespec="seconds"),
    }
    mp = os.path.join(os.path.dirname(out), "cloud-meta.json")
    with open(mp, "w", encoding="utf-8") as f:
        json.dump(meta, f, ensure_ascii=False, indent=1)
    print(f"  元数据 {mp}: {used}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
