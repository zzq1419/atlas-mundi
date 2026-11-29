# -*- coding: utf-8 -*-
"""把 2025 广东 / 陕西中考的 3 道「选项本身是图」的题并入 real.json。

广东第 1 题（校园平面图）、第 28 题（天气符号）、陕西第 7 题（气温降水图）：
原卷四图裁出后拼成一张题图、图上标 A/B/C/D，下方选项仍写 A/B/C/D。
题目与拼图都由 _real/zk/build_gd.py、build_sx.py 生成（可重跑），
本脚本只做「按 id 前缀整组替换」，避免重复入库。

用法：py scripts/add_figopt_zk.py
"""
import json
import os

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
REAL = os.path.join(ROOT, 'assets', 'bank', 'real.json')
SRC = [
    ('gd2025zk-', os.path.join(ROOT, '_real', 'zk', 'gd_items.json')),
    ('sx2025zk-', os.path.join(ROOT, '_real', 'zk', 'sx_items.json')),
]


def main():
    bank = json.load(open(REAL, encoding='utf-8'))
    old = list(bank['items'])
    for prefix, path in SRC:
        new = json.load(open(path, encoding='utf-8'))
        ids = [i['id'] for i in new]
        assert len(ids) == len(set(ids)), prefix + ' 有新重复 id'
        # 找到该卷在题库里的原位置，整组替换，保持卷内题号顺序
        pos = next((i for i, it in enumerate(old) if it['id'].startswith(prefix)), len(old))
        old = [it for it in old if not it['id'].startswith(prefix)]
        old[pos:pos] = new
        print('%s: 替换 %d 条 → %d 条' % (prefix, len([i for i in bank['items'] if i['id'].startswith(prefix)]), len(new)))
    bank['items'] = old
    bank['ver'] = '2026-11-29-real-24'
    json.dump(bank, open(REAL, 'w', encoding='utf-8'), ensure_ascii=False, indent=1)
    print('题库共 %d 条' % len(old))


if __name__ == '__main__':
    main()
