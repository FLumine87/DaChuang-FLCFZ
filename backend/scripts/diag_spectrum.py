"""诊断：G 的谱有多平坦？这决定了码空间有没有区分度。

背景
----
12-14 的 ITQ 实验意外暴露了一件事：特征分解得到的连续码 U，**行范数只有 0.092**
（5876×64 的矩阵，每行是样本在 G 的前 K 个特征向量上的坐标）。
这么小的投影意味着：

  · sign() 落在 ±0.09 附近 → 符号近乎在掷骰子（量化不稳）
  · **更根本的**：如果 G 的谱太平坦（前 K 个特征值占总谱的比例低），
    那么「取前 K 个特征向量」本身就没有拿到足够强的结构 ——
    码空间自然缺区分度。

这与 12-13 的分离度诊断对上了：
    gap_theme 只有 0.4~1.9 位（同主题只比异类近这么一点）
    → 码空间里几乎没有类别信息
**如果谱也平坦，那两件事就是同一个病根：G 的结构太弱。**

本脚本输出：
  ① G 的完整谱 + 前 K 个特征值的能量占比（谱集中度）
  ② 与随机矩阵（Marchenko-Pastur）的对比 —— 判断 G 是否只是"像随机矩阵"
  ③ 各数据集/模态组合对 G 的贡献占比（谁在主导谱）
  ④ U 的行范数分布

用法：python scripts/diag_spectrum.py
"""
from __future__ import annotations

import json
import os
import sqlite3
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import numpy as np

from app.engines.hashing import linalg
from app.engines.hashing.cmfh import OnlineSupervisedCMFH
from app.engines.hashing.pairing import PairingRegistry, build_supervision

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
K = 64


def main():
    conn = sqlite3.connect(os.path.join(HERE, "data", "hashing", "real_corpus.db"))
    conn.row_factory = sqlite3.Row
    themes, pairing, ds_of = {}, {}, {}
    for r in conn.execute("select record_id, themes, pairing_type from records"):
        themes[r["record_id"]] = json.loads(r["themes"] or "[]")
        pairing[r["record_id"]] = r["pairing_type"]
    units, ds_map = {}, {}
    for r in conn.execute("select record_id, modality, feature, dataset from units"):
        if r["feature"]:
            try:
                units.setdefault(r["record_id"], {})[r["modality"]] = json.loads(r["feature"])
            except Exception:
                pass
        ds_map.setdefault(r["record_id"], r["dataset"])
    conn.close()

    recs = [{"record_id": rid, "themes": th} for rid, th in themes.items()]
    ulist = []
    for rid, u in units.items():
        for m in u:
            ulist.append({"record_id": rid, "modality": m})
    reg = PairingRegistry()
    for rid, pt in pairing.items():
        if not pt:
            continue
        for a, b in (("text", "audio"), ("audio", "image"), ("text", "image")):
            if pt == f"same_source_{a}_{b}":
                reg.declare(rid, a, b)
    S = np.asarray(build_supervision(recs, ulist, reg), dtype=np.float64)

    dims = {}
    for u in units.values():
        for m, f in u.items():
            dims.setdefault(m, set()).add(len(f))
    feats = {f"{m}@{d}": [] for m in dims for d in sorted(dims[m])}
    for r in recs:
        u = units.get(r["record_id"]) or {}
        for ch in feats:
            m, d = ch.split("@")
            f = u.get(m)
            feats[ch].append(f if (f and len(f) == int(d)) else None)

    # 复刻 cmfh.fit 里 G 的构造
    n = len(recs)
    X = {}
    for ch, rows in feats.items():
        X[ch] = [linalg.normalize_row(r) if r is not None else None for r in rows]
    G = np.zeros((n, n))
    contrib = {}
    for ch, rows in X.items():
        if not any(r is not None for r in rows):
            continue
        Gm = linalg.gram_masked(rows)
        valid = [i for i in range(n) if rows[i] is not None]
        vi = np.asarray(valid, dtype=np.int64)
        Gv = np.asarray(Gm)[np.ix_(vi, vi)]
        gm = linalg.mean_abs(Gv) or 1.0
        G[np.ix_(vi, vi)] += Gv / gm
        contrib[ch] = float(np.abs(G[np.ix_(vi, vi)]).sum())
    g_mean = linalg.mean_abs(G) or 1.0
    s_mean = linalg.mean_abs(S) or 1.0
    G = G / g_mean * s_mean + 2.0 * S

    # 完整谱
    ev = np.linalg.eigvalsh(G)[::-1]
    tot = float(np.clip(ev, 0, None).sum()) or 1.0
    p = np.clip(ev, 0, None) / tot

    print(f"  G 的维度 {G.shape}   特征值总和 {tot:.3f}")
    print(f"\n  === 谱集中度 ===")
    for k in (1, 8, 16, 32, 64, 128, 256):
        if k <= len(p):
            print(f"    前 {k:>4} 个特征值占总能量 {p[:k].sum() * 100:>6.2f}%")
    ent = -(p[p > 0] * np.log(p[p > 0])).sum()
    print(f"    谱熵 {ent:.3f} nats   有效秩 {np.exp(ent):.1f} / {len(p)}")

    # Marchenko-Pastur 对比：随机矩阵的谱形状
    q = min(n, len(ev))
    mp = (1 + np.sqrt(q / n)) ** 2
    print(f"    Marchenko-Pastur 上界（随机矩阵特征值最大值）≈ {mp:.3f}"
          f"   实际最大特征值 {ev[0]:.4f}")
    ratio = ev[0] / mp if mp > 0 else 0
    print(f"    实际/随机 = {ratio:.4f}")
    print("    → 比值远小于 1 说明 G 的谱比随机矩阵还平（结构很弱）；"
          "接近 1 说明有正常的低秩结构")

    # 各通道对 G 的贡献
    print(f"\n  === 各通道对 G 的贡献（|G| 元素和）===")
    for ch, c in sorted(contrib.items(), key=lambda kv: -kv[1]):
        print(f"    {ch:<16}{c:>12.1f}   占比 {c / sum(contrib.values()) * 100:>5.1f}%")
    lab = float(np.abs(2.0 * S).sum())
    print(f"    {'标签项 2·S':<16}{lab:>12.1f}   占比 {lab / (sum(contrib.values()) + lab) * 100:>5.1f}%")

    # U 的行范数
    eig, vecs = linalg.symmetric_eig_largest(G, K)
    U = np.asarray([[vecs[k][i] for k in range(K)] for i in range(n)])
    rn = np.linalg.norm(U, axis=1)
    print(f"\n  === 连续码 U 的行范数 ===")
    print(f"    均值 {rn.mean():.4f}  标准差 {rn.std():.4f}  "
          f"最小 {rn.min():.4f}  最大 {rn.max():.4f}")
    print(f"    前 1% 最小的行范数 < {np.percentile(rn, 1):.4f}"
          f"  → 这些样本的 sign() 基本是噪声")

    out = os.path.join(HERE, "data", "hashing", "spectrum.json")
    with open(out, "w", encoding="utf-8") as f:
        json.dump({"eig_top": ev[:64].tolist(),
                   "energy_prefix": {str(k): float(p[:k].sum()) for k in
                                     (1, 8, 16, 32, 64, 128, 256) if k <= len(p)},
                   "contrib": contrib, "label_contrib": lab,
                   "row_norm": {"mean": float(rn.mean()), "std": float(rn.std()),
                                "p1": float(np.percentile(rn, 1))}},
                  f, ensure_ascii=False, indent=2)
    print(f"\n  → {out}")


if __name__ == "__main__":
    main()
