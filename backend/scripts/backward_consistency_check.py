"""部署前 backward 一致性体检。

要解决什么
----------
Deep Lifelong CMH（TCSVT 2024）与 OLCH（PR 2024）都要求：**投影矩阵更新后，
旧数据用新投影编码的结果应该与旧码一致**（backward compatibility）。
OLCH 原文：「projections are expected to map the old data into their semantic
embedding representations as well, i.e., W₁X̃_old = Ñ_old」。

不满足会怎样：旧记录在索引里存的还是旧码，但用新投影查出来的码变了 →
索引与投影错配 → 检索结果失真，而且**没有任何报错**。

论文没写、但生产系统必须有的一步：**更新前先体检**。
约束是软的（可能没收敛到满足），数值误差也会造成漂移 —— 所以要实测。

怎么用
------
① 先量噪声基线：同一个投影下重复抽样，量出「一致率的天然波动带」
② 更新后再测：一致率低于「基线下沿 − 余量」就拒绝这次更新

    # 量基线（不改任何东西）
    python scripts/backward_consistency_check.py --baseline

    # 更新投影后检查（--compare 指向旧的 state）
    python scripts/backward_consistency_check.py --compare data/hashing/hashing_state_old.json

退出码：0 = 通过；2 = 不通过（漂移过大，应拒绝更新）
"""
from __future__ import annotations

import argparse
import json
import os
import random
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import numpy as np

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
CORPUS = os.path.join(HERE, "data", "hashing", "real_corpus.db")
INDEX = os.path.join(HERE, "data", "hashing", "index.db")
STATE = os.path.join(HERE, "data", "hashing", "hashing_state.json")

# 一致率低于「基线下沿 − 余量」即判失败
SAFETY_MARGIN = 0.02


def load_state(path=STATE):
    if not os.path.exists(path):
        return None
    with open(path, encoding="utf-8") as f:
        return json.load(f)


def load_units(sample=800, seed=42):
    """抽样返回 (unit_id, record_id, modality, 旧码)。"""
    import sqlite3
    conn = sqlite3.connect(INDEX)
    rows = conn.execute(
        "select unit_id, record_id, modality, code from units "
        "where code is not null and code != ''").fetchall()
    conn.close()
    rng = random.Random(seed)
    rng.shuffle(rows)
    return rows[:sample]


def load_features_by_unit(sample_ids):
    """按 unit_id 取语料里的预抽取特征。"""
    import sqlite3
    conn = sqlite3.connect(CORPUS)
    q = ",".join("?" * len(sample_ids))
    rows = conn.execute(
        f"select unit_id, feature from units where unit_id in ({q})",
        list(sample_ids)).fetchall()
    conn.close()
    out = {}
    for uid, f in rows:
        if f:
            try:
                out[uid] = np.asarray(json.loads(f), dtype=np.float64)
            except Exception:
                pass
    return out


def encode_with(W, feat, code_length=64):
    """用投影矩阵 W 编码特征 → 二值码。

    W 的形状有两种：cmfh.ridge_fit 给的是 (K×d)，这里统一成 d×K 再左乘。
    """
    W = np.asarray(W, dtype=np.float64)
    v = feat
    n = float(np.linalg.norm(v))
    if n > 0:
        v = v / n
    if W.shape[0] == v.shape[0]:
        Wt = W
    elif W.shape[1] == v.shape[0]:
        Wt = W.T
    else:
        return None
    c = v @ Wt
    return np.where(c >= 0, 1, -1).astype(np.int8)


def bits(code_hex):
    return np.array([int(b) for b in format(int(code_hex, 16), "064b")],
                    dtype=np.int8)


def consistency(new_state, sample=800, seed=42, baseline=None):
    """用 new_state 的 W 对旧数据重新编码，算与旧码的一致率与漂移。"""
    rows = load_units(sample=sample, seed=seed)
    if not rows:
        return None
    feats = load_features_by_unit([r[0] for r in rows])

    agree_all, drift_all = [], []
    per_chan = {}
    for uid, rid, mod, old_hex in rows:
        f = feats.get(uid)
        if f is None:
            continue
        # 通道名：先按「模态@维度」找，再退回「模态」
        dim = len(f)
        chans = [f"{mod}@{dim}", mod]
        W = None
        for c in chans:
            if c in (new_state.get("W") or {}):
                W = (new_state.get("W") or {})[c]
                break
        if W is None:
            continue
        code = encode_with(W, f)
        if code is None:
            continue
        old = bits(old_hex)
        if len(old) != len(code):
            continue
        agree = float((code == old).mean())
        drift = float((code != old).sum())
        agree_all.append(agree)
        drift_all.append(drift)
        per_chan.setdefault(f"{mod}@{dim}", []).append((agree, drift))

    if not agree_all:
        return None
    res = {
        "n": len(agree_all),
        "agree_mean": float(np.mean(agree_all)),
        "agree_min": float(np.min(agree_all)),
        "agree_p05": float(np.percentile(agree_all, 5)),
        "drift_mean": float(np.mean(drift_all)),
        "drift_max": float(np.max(drift_all)),
        "per_channel": {k: {"agree": float(np.mean([a for a, _ in v])),
                          "drift": float(np.mean([d for _, d in v])),
                          "n": len(v)}
                       for k, v in per_chan.items()},
    }
    if baseline:
        res["baseline_agree"] = baseline.get("agree_mean")
        thr = baseline.get("agree_p05", baseline.get("agree_mean", 1.0)) - SAFETY_MARGIN
        res["threshold"] = thr
        res["passed"] = bool(res["agree_mean"] >= thr)
    return res


def compare_projections(old_state, new_state, sample=800, seed=42):
    """同一批样本，用旧投影与新投影分别编码，直接比两批码的一致率。

    这才是「投影更新造成了多大漂移」的正确测法。
    """
    rows = load_units(sample=sample, seed=seed)
    if not rows:
        return None
    feats = load_features_by_unit([r[0] for r in rows])
    agree_all, drift_all = [], []
    per_chan = {}
    for uid, rid, mod, old_hex in rows:
        f = feats.get(uid)
        if f is None:
            continue
        dim = len(f)
        chans = [f"{mod}@{dim}", mod]
        c_old = c_new = None
        for c in chans:
            W = (old_state.get("W") or {}).get(c)
            if W is not None:
                c_old = encode_with(W, f)
            W2 = (new_state.get("W") or {}).get(c)
            if W2 is not None:
                c_new = encode_with(W2, f)
            if c_old is not None and c_new is not None:
                break
        if c_old is None or c_new is None or len(c_old) != len(c_new):
            continue
        agree = float((c_old == c_new).mean())
        drift = float((c_old != c_new).sum())
        agree_all.append(agree)
        drift_all.append(drift)
        per_chan.setdefault(f"{mod}@{dim}", []).append((agree, drift))
    if not agree_all:
        return None
    return {
        "n": len(agree_all),
        "agree_mean": float(np.mean(agree_all)),
        "agree_min": float(np.min(agree_all)),
        "agree_p05": float(np.percentile(agree_all, 5)),
        "drift_mean": float(np.mean(drift_all)),
        "drift_max": float(np.max(drift_all)),
        "per_channel": {k: {"agree": float(np.mean([a for a, _ in v])),
                          "drift": float(np.mean([d for _, d in v])),
                          "n": len(v)}
                       for k, v in per_chan.items()},
    }


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--state", default=STATE, help="要检查的 state（默认当前）")
    ap.add_argument("--compare", default="", help="旧的 state（做更新前后对比时用）")
    ap.add_argument("--sample", type=int, default=800)
    ap.add_argument("--seed", type=int, default=42)
    ap.add_argument("--threshold", type=float, default=0.95,
                    help="compare 模式的通过阈值（一致率下限，默认 0.95）")
    ap.add_argument("--baseline", action="store_true",
                    help="量噪声基线：同一个投影重复抽样的一致率波动带")
    ap.add_argument("--out", default="")
    args = ap.parse_args()

    base_path = os.path.join(HERE, "data", "hashing",
                             "backward_baseline.json")
    baseline = None
    if os.path.exists(base_path):
        with open(base_path, encoding="utf-8") as f:
            baseline = json.load(f)

    st = load_state(args.state)
    if st is None:
        print(f"  ✗ 读不到 state: {args.state}")
        return 1

    if args.baseline:
        # 噪声基线：换不同的抽样种子，量一致率的天然波动
        vals = []
        for s in (args.seed, args.seed + 1, args.seed + 2):
            r = consistency(st, sample=args.sample, seed=s)
            if r:
                vals.append(r["agree_mean"])
        if not vals:
            print("  ✗ 没能算出基线")
            return 1
        base = {"agree_mean": float(np.mean(vals)),
                "agree_p05": float(np.percentile(vals, 5)),
                "agree_min": float(np.min(vals)),
                "runs": vals, "sample": args.sample}
        with open(base_path, "w", encoding="utf-8") as f:
            json.dump(base, f, ensure_ascii=False, indent=2)
        print(f"  ✓ 参考值（{len(vals)} 次抽样）: 一致率均值 {base['agree_mean']:.4f}"
              f"  最小 {base['agree_min']:.4f}")
        print("    ⚠️ 这个数不是漂移阈值 —— 它衡量的是「岭回归投影 vs 索引里"
              "特征分解码」的固有差异")
        print("    （索引码是 sign(U)，W 是岭回归拟合的，两者本来就不完全一致）。")
        print("    真正的漂移要用 --compare 直接比旧投影与新投影。")
        print(f"    → {base_path}")
        print(f"    判定阈值 = min − {SAFETY_MARGIN} = "
              f"{base['agree_min'] - SAFETY_MARGIN:.4f}")
        return 0

    if args.compare:
        old = load_state(args.compare)
        if old is None:
            print(f"  ✗ 读不到旧 state: {args.compare}")
            return 1
        # ★ 关键：必须**直接比「旧投影编码结果」与「新投影编码结果」**。
        #   索引里存的码是特征分解直接产出的 sign(U)，而 W 是岭回归拟合的，
        #   两者本来就不一致（实测一致率仅 0.25）—— 拿它们当基准会测错东西。
        cmp = compare_projections(old, st, sample=args.sample, seed=args.seed)
        if cmp is None:
            print("  ✗ 没取到可比的单元")
            return 1
        print(f"  样本 {cmp['n']} 个")
        print(f"  旧投影 vs 新投影 的一致率: 均值 {cmp['agree_mean']:.4f}"
              f"   最小 {cmp['agree_min']:.4f}   5分位 {cmp['agree_p05']:.4f}")
        print(f"  码漂移: 均值 {cmp['drift_mean']:.2f} 位   最大 {cmp['drift_max']:.0f} 位")
        print("  分通道：")
        for k, v in cmp["per_channel"].items():
            print(f"    {k:<14} 一致率 {v['agree']:.4f}   漂移 {v['drift']:.2f} 位"
                  f"   (n={v['n']})")
        thr = args.threshold
        # ★ 判定用**最差通道**，不是全局均值：
        #   实测各通道对投影扰动的敏感度差 18 倍（audio@64 一致率 0.9137，
        #   image@1280 却有 0.9953）→ 取均值会把最脆弱的通道的问题掩盖掉。
        worst_ch, worst_agree = None, 2.0
        for k, v in cmp["per_channel"].items():
            if v["agree"] < worst_agree:
                worst_ch, worst_agree = k, v["agree"]
        cmp["worst_channel"] = worst_ch
        cmp["worst_channel_agree"] = worst_agree
        ok = worst_agree >= thr
        cmp["threshold"] = thr
        cmp["passed"] = ok
        print(f"  最差通道: {worst_ch} 一致率 {worst_agree:.4f}"
              f"   全局均值 {cmp['agree_mean']:.4f}")
        print(f"  阈值 {thr:.4f} → {'通过 ✓' if ok else '不通过 ✗（应拒绝本次更新）'}")
        if args.out:
            with open(args.out, "w", encoding="utf-8") as f:
                json.dump(cmp, f, ensure_ascii=False, indent=2)
        return 0 if ok else 2

    r = consistency(st, sample=args.sample, seed=args.seed, baseline=baseline)
    if r is None:
        print("  ✗ 没取到可比对的单元")
        return 1
    print(f"  样本 {r['n']} 个")
    print(f"  一致率  均值 {r['agree_mean']:.4f}   最小 {r['agree_min']:.4f}"
          f"   5分位 {r['agree_p05']:.4f}")
    print(f"  漂移    均值 {r['drift_mean']:.2f} 位   最大 {r['drift_max']:.0f} 位")
    print("  分通道：")
    for k, v in r["per_channel"].items():
        print(f"    {k:<14} 一致率 {v['agree']:.4f}   漂移 {v['drift']:.2f} 位"
              f"   (n={v['n']})")
    if baseline:
        thr = baseline.get("agree_min", 1.0) - SAFETY_MARGIN
        print(f"  基线最小一致率 {baseline.get('agree_min', float('nan')):.4f}"
              f"   阈值 {thr:.4f}")
        ok = r["agree_mean"] >= thr
        r["passed"] = ok
        print(f"  → {'通过 ✓' if ok else '不通过 ✗（应拒绝本次更新）'}")
        if args.out:
            with open(args.out, "w", encoding="utf-8") as f:
                json.dump(r, f, ensure_ascii=False, indent=2)
        return 0 if ok else 2
    if args.out:
        with open(args.out, "w", encoding="utf-8") as f:
            json.dump(r, f, ensure_ascii=False, indent=2)
    return 0


if __name__ == "__main__":
    sys.exit(main())
