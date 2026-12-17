#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""把每日更新的两张数据（今日云图 + 实时气温）传到华为云 OBS。

谁会调用它：
    * 本地 `python scripts/fetch_cloud.py && python scripts/fetch_live_temp.py && python scripts/upload_daily.py`
    * GitHub Actions `.github/workflows/update-daily.yml`（每天 4 次），
      凭据放在仓库 Secrets：HUAWEI_AK / HUAWEI_SK（与本地 .env 同名）。

缓存策略按「没传新文件时多久算旧」来定：
    * cloud-meta.json / temp-live.json  → no-cache，时间是页面显示的依据，必须最新
    * temp-live-data.bin                → max-age=600（URL 还带 ?t=时间戳，双保险）
    * cloud-today*.webp                 → max-age=86400（URL 带 ?v=日期）
"""
from __future__ import annotations

import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "scripts"))
os.chdir(ROOT)

try:
    from envfile import load as load_env
    load_env()                      # 已存在的环境变量优先，CI 里用 Secrets 注入
except Exception:
    pass

BUCKET = "atlas-mundi-1419"
ENDPOINT = "https://obs.cn-east-3.myhuaweicloud.com"

# 相对路径, Content-Type, Cache-Control
FILES = [
    ("assets/tex/cloud-today.webp",    "image/webp",                 "public, max-age=86400"),
    ("assets/tex/cloud-today-8k.webp", "image/webp",                 "public, max-age=86400"),
    ("assets/tex/cloud-meta.json",     "application/json; charset=utf-8", "no-cache, must-revalidate"),
    ("assets/tex/temp-live-data.bin",  "application/octet-stream",   "public, max-age=600"),
    ("assets/tex/temp-live.json",      "application/json; charset=utf-8", "no-cache, must-revalidate"),
]


def main() -> int:
    ak = (os.environ.get("HUAWEI_AK") or "").strip()
    sk = (os.environ.get("HUAWEI_SK") or "").strip()
    if not ak or not sk:
        print("缺少 HUAWEI_AK / HUAWEI_SK（本地写进 .env，CI 配 Secrets）")
        return 2

    from obs import ObsClient, PutObjectHeader
    cli = ObsClient(access_key_id=ak, secret_access_key=sk, server=ENDPOINT)
    ok = fail = 0
    try:
        for rel, ctype, cache in FILES:
            if not os.path.isfile(rel):
                print("  跳过（不存在）%s" % rel)
                continue
            with open(rel, "rb") as f:
                data = f.read()
            resp = cli.putContent(
                BUCKET, rel, data,
                headers=PutObjectHeader(contentType=ctype),
                extensionHeaders={"Cache-Control": cache},
            )
            if resp.status < 300:
                ok += 1
                print("  ok   %-36s %7.2f MB  %s" % (rel, len(data) / 1048576, cache))
            else:
                fail += 1
                print("  FAIL %-36s HTTP %s %s" % (rel, resp.status, resp.errorMessage))
    finally:
        cli.close()
    print("done ok=%d fail=%d" % (ok, fail))
    return 0 if fail == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
