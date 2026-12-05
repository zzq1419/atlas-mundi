#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""抓取当日全球真彩色云图，叠到底图上，输出"今日云图"图层用的 WebP。

数据源：NASA GIBS（Global Imagery Browse Services）
    VIIRS NOAA-20 每日真彩色合成，EPSG:4326 等距圆柱，免费、无需密钥。

为什么不用 Himawari / GOES：
    地球静止卫星是圆盘投影（正交），贴到球面上要先重投影；
    而且单颗只覆盖约三分之一的地球。教学要的是"一整颗球上的云"，
    极轨卫星的每日全球合成更合适。

为什么是"把云叠上去"而不是"直接换底图"：
    真彩色依赖可见光，12 月的北极是极夜，整片区域没有数据；
    极轨扫描还会留下条带缺口。直接贴到球上就是一片黑，
    补纯色会留下阶梯状的硬边 —— 试过，很难看。
    所以只从真彩色里提取"云"，按透明度叠在 earth-day.webp 上：
    没有数据的地方自然露出底图的冰盖与海洋，不存在"边界"这回事。

用法：
    python scripts/fetch_cloud.py                     # 自动找最近可用日期
    python scripts/fetch_cloud.py --date 2026-12-04   # 指定日期
    python scripts/fetch_cloud.py --size 8192         # 更高的输出分辨率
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
from scipy.ndimage import distance_transform_edt, gaussian_filter, median_filter

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
OUT_DIR = os.path.join(ROOT, "assets", "tex")
BASE_TEX = os.path.join(OUT_DIR, "earth-day.webp")
FIX_TEX = os.path.join(OUT_DIR, "ocean-fix.webp")
LAYER = "VIIRS_NOAA20_CorrectedReflectance_TrueColor"
WMS = "https://gibs.earthdata.nasa.gov/wms/epsg4326/best/wms.cgi"

SRC_W = 8192          # 向 GIBS 请求的宽度（它有比 4096 更多的真实细节）
OUT_W = 4096          # 落到贴图的宽度，和 earth-day.webp 一致
QUALITY = 86


def wms_url(date: str, w: int, h: int) -> str:
    return (f"{WMS}?SERVICE=WMS&VERSION=1.1.1&REQUEST=GetMap"
            f"&LAYERS={LAYER}&FORMAT=image/jpeg"
            f"&WIDTH={w}&HEIGHT={h}&BBOX=-180,-90,180,90"
            f"&SRS=EPSG:4326&TIME={date}")


def grab(date: str, w: int, h: int, timeout: int = 120) -> bytes | None:
    req = urllib.request.Request(wms_url(date, w, h),
                                 headers={"User-Agent": "atlas-mundi/1.0"})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            data = r.read()
    except Exception as e:
        print(f"  {date} 请求失败: {str(e)[:80]}")
        return None
    # 没有数据的日期返回一张纯白小图
    if len(data) < 300_000:
        print(f"  {date} 无有效数据（{len(data)/1024:.0f}KB）")
        return None
    return data


def smoothstep(x, a, b):
    t = np.clip((x - a) / max(b - a, 1e-6), 0, 1)
    return t * t * (3 - 2 * t)


def flatten_columns(a: np.ndarray) -> np.ndarray:
    """把极轨扫描留下的竖条带拉平。

    VIIRS 逐轨扫描再拼接，相邻轨道的重叠区整列偏亮（8192 宽下 60~160px）。
    云本身看不出问题，但叠到深色海面上就是一条条竖直的白雾。

    用每列的"暗部百分位"估计海面底色（用均值会被云带偏），再逐列拉回
    同一个基准。只调增益，列内的云纹结构不变。
    """
    h, w, _ = a.shape
    band = a[int(h * 0.45):int(h * 0.85)].min(axis=2)
    prof = np.percentile(band, 20, axis=0)
    gain = np.clip(np.median(prof) / np.maximum(prof, 1e-3), 0.70, 1.40)
    gain = median_filter(gain, size=31, mode="wrap")
    print("  列底色 std %.4f → %.4f" % (prof.std(),
          np.percentile((a * gain[None, :, None]).min(axis=2)[int(h*0.45):int(h*0.85)],
                        20, axis=0).std()))
    return a * gain[None, :, None]


def extract_cloud(img: Image.Image) -> np.ndarray:
    """从真彩色影像里取出"云"的透明度图。

    判据是"三个通道都亮"：云的 R/G/B 接近且都很高；沙漠亮但偏红，
    用 R-B 压下去；海洋和植被本来就暗，天然为 0。
    """
    a = np.asarray(img.convert("RGB")).astype(np.float32) / 255.0
    mn = a.min(axis=2)
    warm = np.clip(a[..., 0] - a[..., 2], 0, 1)
    lum = a.mean(axis=2)

    cloud = smoothstep(mn, 0.30, 0.72) * (1.0 - smoothstep(warm, 0.06, 0.30))
    # 极夜 / 缺测（很暗）的地方没有云可提取
    cloud *= smoothstep(lum, 0.02, 0.10)

    valid = lum > 0.02
    # 数据边缘做渐隐：轨道条带和极夜边界都是硬台阶，直接留着会在球上
    # 显出一条锯齿。用"离最近缺测像素多远"当权重，云在边缘 14px 内淡出。
    # 不能反过来去填补缺测区 —— 试过，窄缝会被填成一条条假的白云。
    edge = distance_transform_edt(valid)
    cloud = cloud * smoothstep(edge, 0.0, 14.0)
    # 轨道重叠区会把海面抬亮一点点，这点亮度会被当成极淡的云，
    # 叠到深色海面上就是一条条竖直白雾。抬一下伽马把极淡的压掉，
    # 实云（0.7 以上）几乎不受影响。
    return cloud ** 1.6


def bake_gain(base_srgb: np.ndarray, fix_path: str) -> np.ndarray:
    """把 uOceanFix 的色差修正烘焙进底图。

    shader 里是 `s2l(dayMap) * (fix*1.6+0.4)`，乘在线性空间；这里照做一遍。
    烘焙之后运行时把 uOceanFix 换成中性值，海面亮度和正常视图一致，
    而白云不会被那张彩色增益图染成青一块紫一块。
    """
    if not os.path.exists(fix_path):
        print("  没有 ocean-fix.webp，跳过增益烘焙")
        return base_srgb
    h, w, _ = base_srgb.shape
    fix = Image.open(fix_path).convert("RGB").resize((w, h), Image.BILINEAR)
    gain = np.asarray(fix).astype(np.float32) / 255.0 * 1.60 + 0.40
    lin = np.power(np.clip(base_srgb, 0, 1), 2.2)
    out = np.power(np.clip(lin * gain, 0, None), 1.0 / 2.2)
    return np.clip(out, 0, 1)


def compose(cloud: np.ndarray, base_path: str) -> Image.Image:
    h, w = cloud.shape
    base = Image.open(base_path).convert("RGB")
    if base.size != (w, h):
        base = base.resize((w, h), Image.LANCZOS)
    b = np.asarray(base).astype(np.float32) / 255.0
    b = bake_gain(b, FIX_TEX)
    b_lum = b.mean(axis=2)

    # 底图本来就是冰盖/雪原的地方，别再糊一层白，保住它的纹理
    cloud = cloud * (1.0 - 0.55 * smoothstep(b_lum, 0.72, 0.95))
    cloud = np.clip(gaussian_filter(cloud, 0.7), 0, 1)[..., None]

    cloud_rgb = np.stack([np.full((h, w), 0.93, np.float32),
                          np.full((h, w), 0.945, np.float32),
                          np.full((h, w), 0.965, np.float32)], axis=2)
    out = b * (1 - cloud) + cloud_rgb * cloud
    return Image.fromarray((out * 255).clip(0, 255).astype(np.uint8))


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--date", default="", help="YYYY-MM-DD，留空则自动回溯")
    ap.add_argument("--size", type=int, default=OUT_W, help="输出宽度，高度取一半")
    ap.add_argument("--days", type=int, default=7, help="最多回溯几天")
    ap.add_argument("--out", default="", help="输出路径，默认 assets/tex/cloud-today.webp")
    a = ap.parse_args()

    if a.date:
        candidates = [a.date]
    else:
        today = dt.date.today()
        candidates = [(today - dt.timedelta(days=i)).isoformat()
                      for i in range(1, a.days + 1)]

    print(f"抓取 {LAYER}，源 {SRC_W}×{SRC_W//2}，候选日期 {len(candidates)} 个")
    data, used = None, None
    for d in candidates:
        data = grab(d, SRC_W, SRC_W // 2)
        if data:
            used = d
            break
    if not data:
        print("没有拿到任何有效数据")
        return 1

    print(f"  使用 {used}，原始 {len(data)/1024/1024:.1f} MB")
    src = Image.open(io.BytesIO(data))
    cloud = extract_cloud(src)
    print(f"  云覆盖率 {float((cloud > 0.35).mean()) * 100:.1f}%")

    img = compose(cloud, BASE_TEX)
    if img.width != a.size:
        img = img.resize((a.size, a.size // 2), Image.LANCZOS)

    out = a.out or os.path.join(OUT_DIR, "cloud-today.webp")
    img.save(out, "WEBP", quality=QUALITY, method=6)
    kb = os.path.getsize(out) / 1024
    print(f"  写出 {out}  {img.width}×{img.height}  {kb:.0f} KB")

    # 放大时球面会用到 8K 那档（earth-day-8k.webp），云图也得有对应的一张，
    # 否则贴近看云是糊的、底图是清楚的。只在点开云图时才下载。
    if a.size <= 4096:
        big = img.resize((SRC_W, SRC_W // 2), Image.LANCZOS)
        out8 = os.path.join(os.path.dirname(out), "cloud-today-8k.webp")
        big.save(out8, "WEBP", quality=QUALITY, method=6)
        print(f"  写出 {out8}  {big.width}×{big.height}  "
              f"{os.path.getsize(out8)/1048576:.2f} MB")

    meta = {
        "date": used,
        "layer": LAYER,
        "source": "NASA GIBS",
        "base": "earth-day.webp",
        "mode": "cloud-overlay",
        "width": img.width,
        "height": img.height,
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
