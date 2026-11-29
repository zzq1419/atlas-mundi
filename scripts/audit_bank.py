# -*- coding: utf-8 -*-
"""题库体检：字段完整性、答案合法性、配图存在性、重复题、题组数与题量统计。

跑法：python scripts/audit_bank.py
"""
import collections
import json
import os
import re
import sys

BANK = 'assets/bank/real.json'
root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
os.chdir(root)

d = json.load(open(BANK, encoding='utf-8'))
items = d['items']
errs = []
warns = []

# ---------------------------------------------------------------- 1. id
ids = [q.get('id') for q in items]
dup = [k for k, v in collections.Counter(ids).items() if v > 1]
if dup:
    errs.append('重复 id: %s' % dup[:8])

# ---------------------------------------------------------------- 2. 逐题
ANS_LETTERS = 'ABCD'
for q in items:
    i = q.get('id')
    t = q.get('type')
    if t not in ('choice', 'material'):
        errs.append('[%s] 非法 type=%s' % (i, t))
    for k in ('year', 'paper', 'theme', 'q'):
        if not str(q.get(k) or '').strip():
            errs.append('[%s] 缺字段 %s' % (i, k))
    sc = q.get('score')
    if not isinstance(sc, (int, float)) or sc > 10 or sc < 0:
        errs.append('[%s] score=%s 超出 0—10（会被难度区间滤掉）' % (i, sc))
    fig = q.get('figure') or ''
    if fig:
        if not os.path.exists(fig):
            errs.append('[%s] 配图不存在 %s' % (i, fig))
        if not (q.get('figW') or 0):
            warns.append('[%s] 有图但 figW=0' % i)
    if t == 'choice':
        opts = q.get('opts') or []
        # 「选项本身是图」的题（广东 1/28、陕西 7）：四图裁好拼成一张题图、图上标 ABCD，
        # 选项数组就留四个空串占位 —— 前端只画 A/B/C/D 四个按钮。这是有意的，不算错。
        figopt = bool(opts) and all(not str(o).strip() for o in opts) and bool(fig)
        if len(opts) < 2:
            errs.append('[%s] 选项不足: %d' % (i, len(opts)))
        elif not figopt and any(not str(o).strip() for o in opts):
            errs.append('[%s] 存在空选项（且没有图片选项图）' % i)
        a = q.get('ans')
        if not isinstance(a, int) or not 0 <= a < len(opts):
            errs.append('[%s] 答案下标非法: %r (共 %d 项)' % (i, a, len(opts)))
        if not (q.get('material') or '').strip():
            warns.append('[%s] 选择题没有材料（会单独立组）' % i)
    else:
        if not (q.get('ansText') or '').strip():
            errs.append('[%s] 材料题缺答案' % i)
        if not (q.get('material') or '').strip():
            errs.append('[%s] 材料题缺材料' % i)

# ---------------------------------------------------------------- 3. 内容重复
qtxt = collections.Counter()
for q in items:
    if q['type'] == 'choice':
        qtxt[(q['paper'], str(q.get('q'))[:40])] += 1
rep = [k for k, v in qtxt.items() if v > 1]
if rep:
    warns.append('题干重复 %d 组: %s' % (len(rep), rep[:3]))

# ---------------------------------------------------------------- 4. 模拟前端的题组归并
def group(items):
    out, bykey = [], {}
    for q in items:
        mat = (q.get('material') or '').strip()
        if not mat:
            out.append({'kind': 'single', 'subs': 1, 'q': q})
            continue
        key = (q.get('year', ''), q.get('paper', ''), mat)
        if key not in bykey:
            g = {'kind': 'group', 'subs': 0, 'paper': q.get('paper'), 'year': q.get('year'),
                 'material': mat, 'figure': ''}
            bykey[key] = g
            out.append(g)
        bykey[key]['subs'] += 1
    return out


groups = group(items)

# ---------------------------------------------------------------- 5. 按卷统计
stat = {}
for q in items:
    k = (q.get('year'), q.get('paper'))
    s = stat.setdefault(k, {'choice': 0, 'mat': 0, 'fig': 0, 'grp': 0, 'subs': 0, 'figopt': 0})
    if q['type'] == 'choice':
        s['choice'] += 1
    else:
        s['mat'] += 1
    if q.get('figure'):
        s['fig'] += 1
    if q['type'] == 'choice' and q.get('figure') and all(not str(o).strip() for o in (q.get('opts') or [])):
        s['figopt'] += 1
for g in groups:
    if g['kind'] == 'group':
        k = (g['year'], g['paper'])
        stat[k]['grp'] += 1
        stat[k]['subs'] += g['subs']
    else:
        k = (g['q'].get('year'), g['q'].get('paper'))
        stat[k]['grp'] += 1

print('=' * 74)
print('题库 %s  共 %d 条 / %d 个题组' % (d.get('ver'), len(items), len(groups)))
print('=' * 74)
hdr = '%-6s %-9s %6s %6s %6s %6s %6s %5s' % ('年份', '卷别', '选择题', '材料小问', '条数', '题组', '带图', '均分')
print(hdr)
print('-' * 74)
tot = collections.Counter()
for k in sorted(stat, key=lambda x: (str(x[0]), str(x[1]))):
    s = stat[k]
    n = s['choice'] + s['mat']
    per = sum(q.get('point') or q.get('score') or 0
              for q in items if (q.get('year'), q.get('paper')) == k)
    print('%-6s %-9s %6d %6d %6d %6d %6d %5.1f'
          % (k[0], k[1], s['choice'], s['mat'], n, s['grp'], s['fig'],
             per / max(n, 1)))
    tot['choice'] += s['choice']
    tot['mat'] += s['mat']
    tot['grp'] += s['grp']
    tot['fig'] += s['fig']
print('-' * 74)
print('%-6s %-9s %6d %6d %6d %6d %6d' % ('合计', '', tot['choice'], tot['mat'],
                                         tot['choice'] + tot['mat'], tot['grp'], tot['fig']))

# ---------------------------------------------------------------- 6. 答案分布
print()
print('选择题答案分布：', dict(collections.Counter(
    ANS_LETTERS[q['ans']] for q in items if q['type'] == 'choice' and isinstance(q.get('ans'), int))))

# ---------------------------------------------------------------- 7. 报告
print()
if errs:
    print('❌ 错误 %d 条' % len(errs))
    for e in errs[:40]:
        print('   ', e)
else:
    print('✅ 没有发现硬错误（字段/答案下标/配图/分值区间全部通过）')
if warns:
    print('⚠️  提醒 %d 条' % len(warns))
    for w in warns[:20]:
        print('   ', w)
