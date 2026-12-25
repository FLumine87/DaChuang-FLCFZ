"""为什么语音检索这么难？—— 码空间分离度诊断。

现象
----
    音搜音 mAP@10 = 0.4157   而   文搜文 mAP@10 = 0.5303
    同一套算法、同一套监督，只换模态，差 11 个点。

要区分三种原因（分错了就会修错地方）：
    (A) **标注粒度** —— 一条记录被切成多个音频片段，共享同一个标签，
        但片段之间语音内容/说话方式差别很大 → 检索时"自己那条"都排不进去。
    (B) **特征可分性** —— 64 维 MFCC 提取不出语义。
    (C) **码空间挤压** —— 语音的码空间被其他模态挤占。

直接测码的汉明距离分布，三个量把三者分开：
    d_self   同一条记录的**不同片段**之间      ← 直接反映 (A)
    d_theme  标签有交集但记录不同之间
    d_diff   标签无交集之间                    ← 基准
    gap      d_diff − d_self                   ← 同源可分性

判读：
    d_self ≈ d_diff        → (A) 主导，换特征没用，得改标注粒度
    d_self ≪ d_diff 但 gap 远小于文本模态 → (B) 主导
    文本模态 gap 正常、语音模态 gap 小 → 再看是不是 (C)

另外测「同记录跨模态距离」（文↔音）→ 反映跨模态对齐质量。

用法：python scripts/diag_audio_separability.py
"""
from __future__ import annotations

import json
import os
import random
import sqlite3
import sys
from collections import defaultdict

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import numpy as np

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
CORPUS = os.path.join(HERE, "data", "hashing", "real_corpus.db")
INDEX = os.path.join(HERE, "data", "hashing", "index.db")


def load_codes():
    """从 index.db 取每个单元的码；同时取语料里的主题。"""
    conn = sqlite3.connect(CORPUS)
    themes = {}
    for rid, th in conn.execute("select record_id, themes from records"):
        themes[rid] = set(json.loads(th or "[]"))
    conn.close()

    conn = sqlite3.connect(INDEX)
    rows = conn.execute(
        "select unit_id, record_id, modality, code from units "
        "where code is not null and code != ''").fetchall()
    conn.close()
    units = []
    for uid, rid, mod, code in rows:
        # 码存成 64 位十六进制字符串（如 'bcb4cf8d468ca40c'）→ 位序对距离无影响
        try:
            bits = format(int(code, 16), "064b")
        except Exception:
            continue
        units.append({"uid": uid, "rid": rid, "mod": mod,
                      "code": [int(b) for b in bits]})
    return units, themes


def dist(a, b):
    return sum(1 for x, y in zip(a, b) if x != y)


def analyze_modality(units, themes, modality, sample=500, seed=42):
    rng = random.Random(seed)
    sel = [u for u in units if u["mod"] == modality and themes.get(u["rid"])]
    if len(sel) < 30:
        return None
    rng.shuffle(sel)
    sel = sel[:sample]

    d_self, d_theme, d_diff = [], [], []
    for i in range(len(sel)):
        for j in range(i + 1, len(sel)):
            a, b = sel[i], sel[j]
            ta, tb = themes[a["rid"]], themes[b["rid"]]
            d = dist(a["code"], b["code"])
            if a["rid"] == b["rid"]:
                d_self.append(d)
            elif ta & tb:
                d_theme.append(d)
            else:
                d_diff.append(d)
    if not d_diff:
        return None
    r = {
        "n_units": len(sel),
        "d_self": float(np.mean(d_self)) if d_self else None,
        "n_self": len(d_self),
        "d_theme": float(np.mean(d_theme)) if d_theme else None,
        "n_theme": len(d_theme),
        "d_diff": float(np.mean(d_diff)), "n_diff": len(d_diff),
        "gap_self": (float(np.mean(d_diff) - np.mean(d_self))
                      if d_self else None),
    }
    if d_theme:
        r["gap_theme"] = float(np.mean(d_diff) - np.mean(d_theme))
    return r


def cross_modal_same_record(units, themes, m1, m2, sample=400, seed=42):
    """同一条记录在两个模态之间的距离（跨模态对齐质量）。"""
    rng = random.Random(seed)
    by_rec = defaultdict(dict)
    for u in units:
        if u["mod"] in (m1, m2) and themes.get(u["rid"]):
            by_rec[u["rid"]].setdefault(u["mod"], u)
    pairs = [(v[m1], v[m2]) for v in by_rec.values() if m1 in v and m2 in v]
    if not pairs:
        return None
    rng.shuffle(pairs)
    pairs = pairs[:sample]
    same = [dist(a["code"], b["code"]) for a, b in pairs]
    # 异对照：随机配对
    ctrl = []
    for _ in range(min(len(pairs), 300)):
        a = rng.choice(pairs)[0]
        b = rng.choice(pairs)[1]
        if a["rid"] != b["rid"]:
            ctrl.append(dist(a["code"], b["code"]))
    r = {"n_pairs": len(pairs), "d_same_record": float(np.mean(same))}
    if ctrl:
        r["d_control"] = float(np.mean(ctrl))
        r["gap"] = float(np.mean(ctrl) - np.mean(same))
    return r


def main():
    units, themes = load_codes()
    print(f"  取到 {len(units)} 个单元的码")
    bymod = defaultdict(int)
    for u in units:
        bymod[u["mod"]] += 1
    print(f"  各模态单元数: {dict(bymod)}")

    print("\n" + "=" * 92)
    print("  同模态内：同记录不同片段 / 同主题不同记录 / 不同主题 的平均汉明距离")
    print("=" * 92)
    print(f"  {'模态':<8}{'d_self':>9}{'d_theme':>9}{'d_diff':>9}"
          f"{'gap_self':>10}{'gap_theme':>11}{'样本':>8}")
    print("  （d_self 为空 = 每条记录每模态只有一个单元，不存在片段级差异）")
    print("  " + "-" * 88)
    results = {}
    for mod in ("text", "audio", "image"):
        r = analyze_modality(units, themes, mod)
        if not r:
            print(f"  {mod:<8} (样本不足)")
            continue
        results[mod] = r
        f = lambda v: f"{v:.2f}" if v is not None else "  —  "
        print(f"  {mod:<8}{f(r['d_self']):>9}{f(r['d_theme']):>9}{f(r['d_diff']):>9}"
              f"{f(r.get('gap_self')):>10}{f(r.get('gap_theme')):>11}{r['n_units']:>8}")
    print("  " + "-" * 88)
    print("  gap_self = d_diff − d_self  ← 同源可分性（越大越好）")
    print("  d_self 接近 d_diff → 同一记录的不同片段几乎不可分 → 标注粒度是主因")

    print("\n" + "=" * 92)
    print("  跨模态：同一条记录 文↔音 / 文↔图 的距离（跨模态对齐质量）")
    print("=" * 92)
    for m1, m2 in (("text", "audio"), ("text", "image"), ("audio", "image")):
        r = cross_modal_same_record(units, themes, m1, m2)
        if not r:
            continue
        g = r.get("gap")
        print(f"  {m1}↔{m2}: 同记录 {r['d_same_record']:.2f} 位"
              f"   随机对照 {r.get('d_control', float('nan')):.2f} 位"
              f"   gap {g:.2f}   (n={r['n_pairs']})")

    out = os.path.join(HERE, "data", "hashing", "diag_separability.json")
    with open(out, "w", encoding="utf-8") as f:
        json.dump({"by_modality": results}, f, ensure_ascii=False, indent=2)
    print(f"\n  → {out}")


if __name__ == "__main__":
    main()
