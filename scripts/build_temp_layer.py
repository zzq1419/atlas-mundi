# -*- coding: utf-8 -*-
"""生成球面用的世界气温图层（年均 / 1月 / 7月 三档）。

数据来源
  WorldClim 2.1 月均温 tavg，5 弧分（≈9 km），1970—2000 平均，
  https://geodata.ucdavis.edu/climate/worldclim/2_1/base/wc2.1_5m_tavg.zip
  12 个月份 GeoTIFF，float32，单位 °C，海洋为 nodata。
  年均 = 12 个月算术平均；1 月 = tavg_01；7 月 = tavg_07。

为什么不用 10 弧分
  10′ 只有 2160×1080，铺到 8K 贴图上是 3.8 倍插值，放大后发糊；
  5′ 的 4320×2160 与输出 4K 贴图基本 1:1，8K 也只是 1.9 倍，
  等温线不会变成"抖动的锯齿"。

清晰度怎么做
  1. 分档而不是渐变：每 4℃ 一档，硬边色阶。相邻档在 RGB 上拉开，
     这样球面放大时色块边界能直接当等温线读。
  2. 关键等温线加粗：0℃ / 10℃ / 20℃ 三条画深色细线（教材最常画的三条）。
     线宽按**梯度归一化**算：d = |v - T| / |∇v|（单位：输出像素），
     再判 d < 1.05 px。不能直接拿 |v - T| 当阈值 —— 中纬度 0.7℃/纬度，
     阈值取 0.5℃ 就是 30 多像素宽的一条带；在高纬缓变区又会整片糊成一块。
  3. 海岸线用项目自己的 geo/borders.json 光栅化（和国界线同一份几何），
     不用 5′ 数据的格子边 —— 否则海岸是一级一级的马赛克台阶。
     这段直接复用 build_koppen_layer.build_landmask。

输出（assets/tex/）
  temp-annual.webp      8192×4096 RGBA  桌面端主贴图
  temp-annual-lo.webp   4096×2048 RGBA  窄屏 / 低显存兜底
  temp-annual-tiny.webp 1024×512  RGBA  点下按钮瞬间先铺的缩略图
  （temp-jan / temp-jul 同名三件套）

  R,G,B = 档位颜色（含等温线叠加后的结果），A = 陆地覆盖率（0-255）。
  着色器里就是 col = mix(col, layerCol, layerA * uLayerMix)，和地形层同一条路。
"""
import os
import sys

import cv2
import numpy as np
from PIL import Image
from scipy import ndimage

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, HERE)

import build_koppen_layer as kp

SRC_DIR = os.path.abspath(os.path.join(ROOT, '..', 'kg', 'wc'))
OUT_DIR = os.path.join(ROOT, 'assets', 'tex')

W, H = 8192, 4096
W_LO, H_LO = 4096, 2048
W_TINY, H_TINY = 1024, 512

# 分档：-68℃ 起每 4℃ 一档，到 40℃ 共 27 档
# （实测范围：年均 -54.7~31.1，1 月 -46.0~34.1，7 月 -68.5~39.7 —— 7 月南极内陆最低）
T_MIN, T_MAX, T_STEP = -68.0, 40.0, 4.0
NB = int(round((T_MAX - T_MIN) / T_STEP))          # 27

# 色带锚点（温度 → 颜色）。深紫-蓝-青-绿-黄-橙-红，相邻档亮度/色相都拉开。
ANCHORS = [
    (-68, '#120826'),
    (-58, '#1f1048'),
    (-48, '#2c1b6b'),
    (-40, '#33297f'),
    (-32, '#2f4aa8'),
    (-24, '#2c6fc4'),
    (-16, '#2f96d8'),
    (-8,  '#4ebbd9'),
    (0,   '#7fd8cf'),
    (8,   '#b6e8a2'),
    (16,  '#f0e469'),
    (24,  '#f9b44c'),
    (32,  '#ea6f3f'),
    (40,  '#b02a3c'),
]

# 加粗的等温线
LINES = [0.0, 10.0, 20.0]
LINE_RGB = np.array([20, 32, 46], dtype=np.float32)   # 深墨蓝，浅色档上也读得出
LINE_ALPHA = 0.72
LINE_HALF_PX = 1.15                                   # 输出图上半宽（像素）
G_MIN = 0.012                                          # 出线的最小温度梯度（℃/输出像素）


def _hex(h):
    h = h.lstrip('#')
    return np.array([int(h[i:i + 2], 16) for i in (0, 2, 4)], dtype=np.float32)


def build_palette():
    """按档中心在锚点间线性插值，返回 (NB, 3) float32 0-255。"""
    xs = np.array([a[0] for a in ANCHORS], dtype=np.float32)
    cs = np.stack([_hex(a[1]) for a in ANCHORS])
    pal = np.zeros((NB, 3), dtype=np.float32)
    for k in range(NB):
        c = T_MIN + (k + 0.5) * T_STEP
        pal[k, 0] = np.interp(c, xs, cs[:, 0])
        pal[k, 1] = np.interp(c, xs, cs[:, 1])
        pal[k, 2] = np.interp(c, xs, cs[:, 2])
    return pal


def load_months():
    """读 12 个月，返回 (jan, jul, annual) 三个 2160×4320 float32（海洋为 nan）。"""
    import rasterio
    tot = None
    jan = jul = None
    for m in range(1, 13):
        p = os.path.join(SRC_DIR, 'wc2.1_5m_tavg_%02d.tif' % m)
        with rasterio.open(p) as ds:
            a = ds.read(1).astype(np.float32)
            nd = ds.nodata
        if nd is not None:
            a[a <= nd + 1.0] = np.nan          # nodata = -3.4e38
        tot = a.copy() if tot is None else tot + a
        if m == 1:
            jan = a
        if m == 7:
            jul = a
    annual = tot / 12.0
    return jan, jul, annual


def fill_nan_nearest(a):
    """把海洋 nan 用最近陆地格点填掉，避免插值时把 nan 带进海岸线。"""
    mask = np.isnan(a)
    idx = ndimage.distance_transform_edt(mask, return_distances=False,
                                         return_indices=True)
    return a[tuple(idx)]


def make_field(a):
    """源网格 → 输出网格（双三次），返回 float32 (H, W) °C。"""
    filled = fill_nan_nearest(a)
    up = cv2.resize(filled, (W, H), interpolation=cv2.INTER_CUBIC)
    return up


def render(field, land, pal):
    """温度场 → RGBA uint8 (H, W, 4)。land 是 H×W uint8 覆盖率。"""
    idx = np.floor((field - T_MIN) / T_STEP).astype(np.int32)
    np.clip(idx, 0, NB - 1, out=idx)
    rgb = pal[idx]                                  # (H, W, 3) float32

    # 关键等温线：按梯度归一化到像素距离
    # 先用 2px 高斯平滑掉 5′ 网格的锯齿，再算梯度；梯度低于 G_MIN 的地方
    # （高原面、平原上值在阈值附近来回抖）不出线，否则整片会被噪点糊成麻子。
    vs = cv2.GaussianBlur(field, (0, 0), 2.0)
    gy, gx = np.gradient(vs)
    g = np.sqrt(gx * gx + gy * gy)
    gate = np.clip((g - G_MIN) / G_MIN, 0.0, 1.0)   # 0.5*G_MIN~G_MIN 之间渐入
    g = np.maximum(g, 1e-6)
    la = np.zeros_like(field)
    for T in LINES:
        d = np.abs(vs - T) / g
        a = np.clip((LINE_HALF_PX - d) + 0.5, 0.0, 1.0) * gate
        np.maximum(la, a, out=la)
    la *= LINE_ALPHA
    rgb = rgb * (1.0 - la[..., None]) + LINE_RGB[None, None, :] * la[..., None]

    out = np.empty((H, W, 4), dtype=np.uint8)
    out[..., :3] = np.clip(rgb + 0.5, 0, 255).astype(np.uint8)
    out[..., 3] = land
    return out


def save_set(name, rgba):
    """写三件套：8K 主图 / 4K lo / 1K tiny。"""
    im = Image.fromarray(rgba, 'RGBA')
    p = os.path.join(OUT_DIR, 'temp-%s.webp' % name)
    im.save(p, 'WEBP', lossless=True, quality=100, method=6)
    print('  %-22s %4d×%-4d  %6.0f KB' % (os.path.basename(p), W, H, os.path.getsize(p) / 1024))

    lo = im.resize((W_LO, H_LO), Image.LANCZOS)
    p = os.path.join(OUT_DIR, 'temp-%s-lo.webp' % name)
    lo.save(p, 'WEBP', lossless=True, quality=100, method=6)
    print('  %-22s %4d×%-4d  %6.0f KB' % (os.path.basename(p), W_LO, H_LO, os.path.getsize(p) / 1024))

    tiny = im.resize((W_TINY, H_TINY), Image.LANCZOS)
    p = os.path.join(OUT_DIR, 'temp-%s-tiny.webp' % name)
    tiny.save(p, 'WEBP', quality=92, method=6)
    print('  %-22s %4d×%-4d  %6.0f KB' % (os.path.basename(p), W_TINY, H_TINY, os.path.getsize(p) / 1024))


def main():
    pal = build_palette()
    print('分档 %d 档，%.0f ~ %.0f℃，每档 %.0f℃' % (NB, T_MIN, T_MAX, T_STEP))
    print('构建海岸掩膜 …')
    land = kp.build_landmask(W, H).astype(np.uint8)

    print('读 WorldClim 12 个月 …')
    jan, jul, annual = load_months()

    for name, field in (('annual', annual), ('jan', jan), ('jul', jul)):
        print('渲染 %s …' % name)
        f = make_field(field)
        # 统计：陆地范围
        m = ~np.isnan(field)
        v = field[m]
        print('    源数据 陆地 min %.1f  max %.1f  均值 %.1f℃' % (v.min(), v.max(), v.mean()))
        rgba = render(f, land, pal)
        save_set(name, rgba)
        del f, rgba
    print('完成。')


if __name__ == '__main__':
    main()
