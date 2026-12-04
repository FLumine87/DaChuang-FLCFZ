"""检索质量的定性体检：模拟评委现场输入，看 top-k 命中的是不是同类。

队长要求：「输入数据至少能准确匹配对应类别的结果，不能说输入开心却匹配难过的结果」。

本脚本做两件事：
  1) 定性：若干条典型输入，打印 top-5 每条的主题标签，肉眼判断对不对
  2) 定量：对 queries 表里的全部查询算 P@1/P@3/P@5/P@10
     （P@k = 前 k 条里主题与查询主题有交集的比例）

用法：
    python scripts/retrieval_quality_probe.py
"""
from __future__ import annotations

import asyncio
import json
import os
import sqlite3
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from app.engines import get_hashing_engine  # noqa: E402

CORPUS = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                      "data", "hashing", "real_corpus.db")

# 评委/用户可能输入的话 → 期望落在哪些主题上
CASES = [
    ("我今天特别开心，和朋友一起去看了电影，玩得很尽兴", {"情绪-高兴", "情绪-积极", "情绪-调皮"}),
    ("最近心情很糟糕，晚上总是睡不着，总想哭", {"情绪-悲伤", "情绪-消极", "SDS-筛查阳性", "睡眠障碍"}),
    ("压力好大，快扛不住了，天天都很焦虑", {"情绪-悲伤", "SDS-筛查阳性", "焦虑", "学业压力", "情绪-消极"}),
    ("我有点害怕，不敢一个人待在房间里", {"情绪-恐惧", "焦虑"}),
    ("挺放松的，今天睡了个好觉，什么都不想干", {"情绪-中性", "情绪-积极", "精力良好", "情绪-高兴"}),
    ("我生气了，他们太过分了", {"情绪-愤怒"}),
    ("好惊讶！没想到会是这样的结果", {"情绪-惊讶"}),
]


def themes_of(hit) -> list:
    """hit 里的主题字段是 tags（索引内部存 themes，命中时映射为 tags）。"""
    t = hit.get("tags") or hit.get("themes") or []
    if isinstance(t, str):
        try:
            t = json.loads(t)
        except Exception:
            t = [t]
    return list(t or [])


def text_of(hit) -> str:
    return str(hit.get("summary") or hit.get("content") or "")


async def main():
    engine = get_hashing_engine()
    engine._do_initialize()
    print(f"索引：{len(engine.units)} 单元 / "
          f"{len({m.get('record_id') for m in engine.units.values()})} 记录\n")

    # ---------------- 定性 ----------------
    print("=" * 78)
    print("定性：典型输入的 top-5 命中主题")
    print("=" * 78)
    top1_ok = 0
    for q, expect in CASES:
        hits = await engine.search(q, modality="text", top_k=5)
        print(f"\n▶ {q}")
        print(f"  期望主题: {sorted(expect)}")
        got_top1 = False
        for i, h in enumerate(hits, 1):
            th = themes_of(h)
            hit_ok = bool(set(th) & expect)
            if i == 1 and hit_ok:
                got_top1 = True
            mark = "✓" if hit_ok else "✗"
            sim = h.get("similarity")
            sim_s = f"{sim:.3f}" if isinstance(sim, (int, float)) else "-"
            print(f"   {i}. [{mark}] sim={sim_s}  {th}  «{text_of(h)[:38]}»")
        top1_ok += 1 if got_top1 else 0
        if not hits:
            print("   （无结果）")
    print(f"\n  top-1 命中期望主题：{top1_ok}/{len(CASES)}")

    # ---------------- 定量 ----------------
    print("\n" + "=" * 78)
    print("定量：queries 表全部查询的 P@k")
    print("=" * 78)
    conn = sqlite3.connect(CORPUS)
    conn.row_factory = sqlite3.Row
    rows = [dict(r) for r in conn.execute(
        "select query_id, record_id, text, themes, modality from queries")]
    conn.close()

    acc = {1: 0, 3: 0, 5: 0, 10: 0}
    n = 0
    per_mod = {}
    for r in rows:
        q = r.get("text") or ""
        mod = r.get("modality") or "text"
        qt = set(json.loads(r.get("themes") or "[]"))
        if not q or not qt:
            continue
        hits = await engine.search(q, modality=mod, top_k=10)
        if not hits:
            continue
        n += 1
        flags = []
        for k in (1, 3, 5, 10):
            ok = any(set(themes_of(h)) & qt for h in hits[:k])
            acc[k] += 1 if ok else 0
            flags.append(ok)
        d = per_mod.setdefault(mod, [0, 0, 0, 0, 0])
        d[0] += 1
        for i, k in enumerate((1, 3, 5, 10), 1):
            d[i] += 1 if flags[i - 1] else 0
    print(f"\n  有效查询 {n} 条")
    print(f"  P@1  = {acc[1] / n:.3f}")
    print(f"  P@3  = {acc[3] / n:.3f}")
    print(f"  P@5  = {acc[5] / n:.3f}")
    print(f"  P@10 = {acc[10] / n:.3f}")
    print("\n  分模态：")
    for mod, d in per_mod.items():
        print(f"    {mod:<6} n={d[0]:<4} P@1={d[1] / d[0]:.3f} "
              f"P@3={d[2] / d[0]:.3f} P@5={d[3] / d[0]:.3f} P@10={d[4] / d[0]:.3f}")


if __name__ == "__main__":
    asyncio.run(main())
