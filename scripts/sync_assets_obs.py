#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""把站点运行时读的静态资源（data/ geo/ assets/bank/ assets/tex/）全量补齐到 OBS。

背景：OBS 桶是「镜像」，之前只传过一部分（assets/tex 缺 ocean-fix 等，
data/geo/bank 大多没有）。站点对缺的对象会回退到同源 GitHub Pages ——
国内 Pages 现在只有 ~17–70KB/s，单个 ocean-fix.webp 就要 60 秒。
补传后页面改成「OBS 优先、同源兜底」，加载速度与素材位置解耦。

策略：
    * 只传「OBS 上没有 / 大小不一致」的文件 —— 已存在且大小相同就跳过；
    * 大写目录、`data/_llm` 等内部文件不传；
    * 每个文件按扩展名给 Content-Type 与 Cache-Control（json 用 no-cache）。

用法：
    python scripts/sync_assets_obs.py            # 全量补传
    python scripts/sync_assets_obs.py --dry-run  # 只看清单
"""
from __future__ import annotations

import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "scripts"))
os.chdir(ROOT)

try:
    from envfile import load as load_env
    load_env()
except Exception:
    pass

BUCKET = "atlas-mundi-1419"
ENDPOINT = "https://obs.cn-east-3.myhuaweicloud.com"

# 目录范围
ROOTS = ["assets/tex", "assets/bank", "data", "geo"]
SKIP_DIRS = {"data/_llm"}


def want(rel: str) -> bool:
    if any(rel.startswith(s + "/") for s in SKIP_DIRS):
        return False
    if "/_llm/" in rel:
        return False
    return True


def main() -> int:
    dry = "--dry-run" in sys.argv
    ak = (os.environ.get("HUAWEI_AK") or "").strip()
    sk = (os.environ.get("HUAWEI_SK") or "").strip()
    if not ak or not sk:
        print("缺少 HUAWEI_AK / HUAWEI_SK")
        return 2

    from obs import ObsClient, PutObjectHeader
    import upload_obs as U

    cli = ObsClient(access_key_id=ak, secret_access_key=sk, server=ENDPOINT)
    objs = {}
    try:
        marker = None
        while True:
            r = cli.listObjects(BUCKET, prefix="", max_keys=1000, marker=marker)
            if r.status >= 300:
                print("列举失败", r.status, r.errorMessage)
                return 1
            cs = r.body.contents or []
            for c in cs:
                objs[c.key] = c.size
            if r.body.is_truncated and cs:
                marker = cs[-1].key
            else:
                break
        print("OBS 现有对象:", len(objs))

        todo = []
        for base in ROOTS:
            for root, dirs, files in os.walk(base):
                for f in files:
                    rel = os.path.join(root, f).replace("\\", "/")
                    if not want(rel) or rel not in rel:
                        continue
                    sz = os.path.getsize(rel)
                    if objs.get(rel) == sz:
                        continue          # 已存在且大小一致，跳过
                    todo.append((rel, sz))

        total = sum(s for _, s in todo)
        print("待补传 %d 个文件，%.1f MB" % (len(todo), total / 1048576))
        # 先传小的，体感上快点把页面关键 json/svg 补齐
        todo.sort(key=lambda x: x[1])
        if dry:
            for rel, sz in todo[:40]:
                print("  %8.1f KB  %s" % (sz / 1024, rel))
            return 0

        ok = fail = 0
        done_bytes = 0
        for i, (rel, sz) in enumerate(todo):
            ext = os.path.splitext(rel)[1].lower()
            ctype = U.CTYPE.get(ext, "application/octet-stream")
            if ext == ".bin":
                ctype = "application/octet-stream"
            cache = U.CACHE.get(ext, "public, max-age=604800")
            if ext == ".json":
                cache = "no-cache, must-revalidate"
            with open(rel, "rb") as fh:
                data = fh.read()
            resp = cli.putContent(
                BUCKET, rel, data,
                headers=PutObjectHeader(contentType=ctype),
                extensionHeaders={"Cache-Control": cache},
            )
            if resp.status < 300:
                ok += 1
                done_bytes += sz
            else:
                fail += 1
                print("  FAIL %s  HTTP %s %s" % (rel, resp.status, resp.errorMessage))
            if (i + 1) % 100 == 0 or i == len(todo) - 1:
                print("  %d/%d  %.1f/%.1f MB  ok=%d fail=%d" % (
                    i + 1, len(todo), done_bytes / 1048576, total / 1048576, ok, fail))
        print("done ok=%d fail=%d" % (ok, fail))
        return 0 if fail == 0 else 1
    finally:
        cli.close()


if __name__ == "__main__":
    sys.exit(main())
