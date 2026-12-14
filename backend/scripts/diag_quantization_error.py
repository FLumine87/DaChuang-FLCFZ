"""实测 ITQ 的量化误差收益（用**真正的** U，不是岭回归的连续值）。

背景
----
12-14 早先那版诊断用「岭回归 W 编码的连续值」代替特征分解的 U 来估计量化误差，
**测法不严谨**（量化的对象其实是特征分解出来的 U，不是 W 的输出）。
本脚本改成直接拿 cmfh.fit 内部真正的连续码来算。

ITQ 的目标（原文）：min_R E‖u − sign(uR)‖²
- **绝对**误差，不是相对误差（相对误差会因 u 的量级小而虚高）
- 前提：u 是**白化后的 PCA 系数**（每行方差为 1）
  → 我们的 U 是「样本在 G 的特征向量上的坐标」，行范数不等 → **前提不完全成立**
  → 所以本脚本同时报告「按行归一化后」的 ITQ 效果（更接近 ITQ 的前提）

用法：
    python scripts/diag_quantization_error.py
"""
from __future__ import annotations

import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import numpy as np

from app.engines.hashing.cmfh import _itq_rotation

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def abs_err(U, R=None):
    """E‖u − sign(uR)‖²（绝对误差，与 ITQ 原文的目标一致）"""
    Y = U @ R if R is not None else U
    return float(((Y - np.sign(Y)) ** 2).mean())


def _fit_and_get_U():
    """自己训一次，拿 cmfh.fit 内部的连续码 U。

    走引擎初始化拿不到 —— 引擎会复用已有的 index.db / state，不会重新 fit，
    于是 model.continuous 是 None。诊断必须自己触发一次 fit。
    """
    import sqlite3
    from app.engines.hashing.cmfh import OnlineSupervisedCMFH
    from app.engines.hashing.pairing import PairingRegistry, build_supervision

    conn = sqlite3.connect(os.path.join(HERE, "data", "hashing", "real_corpus.db"))
    conn.row_factory = sqlite3.Row
    themes, pairing = {}, {}
    for r in conn.execute("select record_id, themes, pairing_type from records"):
        themes[r["record_id"]] = json.loads(r["themes"] or "[]")
        pairing[r["record_id"]] = r["pairing_type"]
    units = {}
    for r in conn.execute("select record_id, modality, feature from units"):
        if r["feature"]:
            try:
                units.setdefault(r["record_id"], {})[r["modality"]] = json.loads(r["feature"])
            except Exception:
                pass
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
    S = build_supervision(recs, ulist, reg)

    # 按「模态@维度」分通道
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

    model = OnlineSupervisedCMFH(code_length=64)
    model.fit(feats, S)
    return model


def main():
    model = _fit_and_get_U()

    U = getattr(model, "continuous", None)
    if not U:
        print("  ✗ 训练后仍拿不到连续码")
        return 1
    U = np.asarray(U, dtype=np.float64)
    n, K = U.shape
    print(f"  连续码 U: {U.shape}   行范数 均值 {np.linalg.norm(U, axis=1).mean():.4f}"
          f"  标准差 {np.linalg.norm(U, axis=1).std():.4f}")

    print("\n  === 量化误差（绝对：E‖u − sign(uR)‖²）===")
    print(f"  {'情形':<26}{'量化误差':>12}{'相对':>9}")
    print("  " + "-" * 48)

    rows = {}

    e0 = abs_err(U)
    rows["hard_sign"] = e0
    print(f"  {'原始 sign(U)':<26}{e0:>12.5f}{e0 / (U ** 2).mean():>9.3f}")

    norms = np.linalg.norm(U, axis=1, keepdims=True)
    Un = U / np.maximum(norms, 1e-12)
    e1 = abs_err(Un)
    rows["rownorm_sign"] = e1
    print(f"  {'按行归一化后 sign':<26}{e1:>12.5f}{e1 / (Un ** 2).mean():>9.3f}")

    try:
        R = _itq_rotation(U, iters=50)
        e2 = abs_err(U, R)
        rows["itq_raw"] = e2
        print(f"  {'ITQ(原始 U)':<26}{e2:>12.5f}{e2 / (U ** 2).mean():>9.3f}"
              f"   降 {(e0 - e2) / e0 * 100:.1f}%")
    except Exception as exc:
        print(f"  ✗ ITQ(原始 U) 失败: {exc}")

    try:
        Rn = _itq_rotation(Un, iters=50)
        e3 = abs_err(Un, Rn)
        rows["itq_rownorm"] = e3
        print(f"  {'ITQ(行归一化 U)':<26}{e3:>12.5f}{e3 / (Un ** 2).mean():>9.3f}"
              f"   降 {(e1 - e3) / e1 * 100:.1f}%")
    except Exception as exc:
        print(f"  ✗ ITQ(行归一化) 失败: {exc}")

    print("\n  说明：ITQ 原文的前提是 u 为白化后的 PCA 系数（每行方差为 1）。")
    print("        我们的 U 是『样本在 G 的特征向量上的坐标』，行范数不等 → 前提不完全成立，")
    print("        所以 ITQ 的收益可能有限。**最终以九格 A/B 为准**。")

    out = os.path.join(HERE, "data", "hashing", "quant_error.json")
    with open(out, "w", encoding="utf-8") as f:
        json.dump(rows, f, ensure_ascii=False, indent=2)
    print(f"\n  → {out}")


if __name__ == "__main__":
    main()
