#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""从 Natural Earth 10m populated places 生成「城市名」图层数据 geo/cities.json。

数据源：nvkelso/natural-earth-vector  geojson/ne_10m_populated_places.geojson
（公开领域，Natural Earth 1:10m 城镇点，含 NAME_ZH 中文名）
    https://github.com/nvkelso/natural-earth-vector

字段映射：
    NAME_ZH（繁体 → opencc 转简体，缺字回退 NAME）  → n
    LONGITUDE / LATITUDE                            → lon / lat
    POP_MAX                                         → p
    MIN_ZOOM（NE 制图建议最小级别）                  → mz
    ADM0CAP                                         → c（1=首都）

筛选：人口 ≥ 6 万，或首都/重要行政中心（保证小国首都也在）→ 约 3500 条。
显示门槛 z 不直接存，前端用 `cityZoomNow()` 与 `mz` 换算。

用法：
    python scripts/build_cities.py [源 geojson 路径]
"""
from __future__ import annotations

import json
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SRC = sys.argv[1] if len(sys.argv) > 1 else os.path.join(os.path.dirname(ROOT), "kg", "ne_10m_places.geojson")
OUT = os.path.join(ROOT, "geo", "cities.json")

try:
    from opencc import OpenCC
    _cc = OpenCC("t2s")
    def t2s(s):
        try:
            return _cc.convert(s)
        except Exception:
            return s
except Exception:
    t2s = lambda s: s

POP_MIN = 60000
NAME_FIX = {"Changping": "昌平"}


def main() -> int:
    d = json.load(open(SRC, encoding="utf-8"))
    feats = d["features"]
    print("原始要素", len(feats))
    out = []
    seen = set()
    for f in feats:
        p = f["properties"]
        pop = p.get("POP_MAX") or 0
        cap = p.get("ADM0CAP") or 0
        feat = p.get("FEATURECLA") or ""
        if pop < POP_MIN and not cap:
            continue
        name = (p.get("NAME_ZH") or p.get("NAME_EN") or p.get("NAME") or "").strip()
        if not name:
            continue
        name = t2s(name)
        # NE 个别 NAME_ZH 译错（北京昌平被译成广东的"常平镇"），按源名纠正
        name = NAME_FIX.get((p.get("NAME") or "").strip(), name)
        # 坐标优先 geometry，没有就用 LATITUDE/LONGITUDE 字段
        lon = p.get("LONGITUDE")
        lat = p.get("LATITUDE")
        if lon is None or lat is None:
            g = f.get("geometry") or {}
            if g.get("type") == "Point":
                lon, lat = g["coordinates"][:2]
        if lon is None or lat is None:
            continue
        # 同名同坐标去重（NE 有时有重复点）
        key = (name, round(float(lon), 2), round(float(lat), 2))
        if key in seen:
            continue
        seen.add(key)
        out.append({
            "n": name,
            "lon": round(float(lon), 3),
            "lat": round(float(lat), 3),
            "p": int(pop),
            "mz": float(p.get("MIN_ZOOM") or 6),
            "cap": 1 if cap else 0,
            "adm": 1 if "Admin-1" in feat else 0,
        })
    # 按人口降序，保证碰撞时大城市优先（前端按数组顺序抢位）
    out.sort(key=lambda c: (-c["p"], c["n"]))
    os.makedirs(os.path.dirname(OUT), exist_ok=True)
    with open(OUT, "w", encoding="utf-8") as f:
        json.dump(out, f, ensure_ascii=False, separators=(",", ":"))
    kb = os.path.getsize(OUT) / 1024
    print("写出 %s  %d 条  %.0f KB" % (OUT, len(out), kb))
    # 抽查
    for nm in ("北京", "上海", "广州", "成都", "拉萨", "乌鲁木齐", "东京", "巴黎"):
        hit = [c for c in out if c["n"] == nm]
        if hit:
            c = hit[0]
            print("  %-6s lon=%.2f lat=%.2f pop=%d mz=%.1f" % (c["n"], c["lon"], c["lat"], c["p"], c["mz"]))
    return 0


if __name__ == "__main__":
    sys.exit(main())
