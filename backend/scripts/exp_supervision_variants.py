"""监督信号方案对比实验（小样本，三条路同条件）。

背景
----
检索精度的瓶颈在「监督信号怎么构造」，而不是模型本身。当前实现是
**相似度驱动**：主题 Jaccard → n×n 的 S 矩阵 → G = ΣGram + λS → 特征分解。

文献给出两条替代路线（见 docs 里的论文精读笔记）：
  路 A（ROHLSE, Pattern Recognition 2024）
      标签语义相关矩阵 Z ∈ R^{c×c}，把标签向量扩展成 ZM 再算相似度，
      解决「同义主题（情绪-高兴 / 情绪-积极）互相看不见」的问题。
  路 B（OLCH, Pattern Recognition 2024）
      干脆不用相似度矩阵，改成**多标签分类损失**（BCE）直接学哈希码，
      标签之间的语义关系由分类器自己学出来。

本脚本在**同一份小样本、同一查询集、同 seed** 下对比三条路：
  路 0  基线    Jaccard 相似度 + 特征分解（现有实现，原样调用）
  路 A  Z 增强   标签语义矩阵 Z（自动学 / 手工先验两种来源）+ 余弦 + 特征分解
  路 B  分类损失  多标签 BCE + 量化 + 平衡 + 跨模态一致，Adam 梯度下降

评估用**留出法**：80% 训练、20% 检索评估，避免自检索高估。

用法：
    python scripts/exp_supervision_variants.py --n 2000 --seed 42
"""
from __future__ import annotations

import argparse
import json
import os
import random
import sqlite3
import sys
import time

import numpy as np

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from app.engines.hashing import linalg  # noqa: E402
from app.engines.hashing.cmfh import OnlineSupervisedCMFH  # noqa: E402
from app.engines.hashing.pairing import build_supervision  # noqa: E402

CORPUS = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                      "data", "hashing", "real_corpus.db")

# 主题语义先验（手工版，对照用）：同义组内的主题互为强相关。
# 这来自展示期建的查询侧情绪词表；本实验里只用来和「自动学」对比，
# 说明「人工先验」相对「从数据里学」到底值多少。
SYNONYM_GROUPS = [
    {"情绪-高兴", "情绪-积极", "精力良好", "积极活动", "社交活跃"},
    {"情绪-悲伤", "情绪-消极", "SDS-筛查阳性", "抑郁", "睡眠障碍"},
    {"情绪-愤怒"},
    {"情绪-恐惧"},
    {"情绪-惊讶"},
    {"情绪-中性", "情绪稳定", "睡眠充足", "精力良好"},
    {"情绪-调皮"},
    {"焦虑"},
    {"应激创伤", "创伤"},
    {"学业压力"},
    {"社交回避", "人际"},
    {"家庭冲突"},
    {"网络成瘾"},
    {"进食困扰"},
    {"自我认同"},
    {"情感"},
    {"适应"},
]


# ────────────────────────────── 数据准备 ──────────────────────────────
def load_corpus():
    conn = sqlite3.connect(CORPUS)
    conn.row_factory = sqlite3.Row
    records = []
    # dataset 字段在 units 表上，不在 records 表上
    ds_of = {}
    for rid, ds in conn.execute("select record_id, dataset from units"):
        ds_of.setdefault(rid, ds)
    for r in conn.execute(
            "select record_id, themes, pairing_type, label from records"):
        records.append({
            "record_id": r["record_id"],
            "themes": json.loads(r["themes"] or "[]"),
            "pairing_type": r["pairing_type"],
            "dataset": ds_of.get(r["record_id"], "?"),
            "label": r["label"],
        })
    units = {}
    texts = {}
    for r in conn.execute(
            "select record_id, modality, feature, media_path, content from units"):
        units.setdefault(r["record_id"], {})[r["modality"]] = {
            "feature": json.loads(r["feature"]) if r["feature"] else None,
            "media_path": r["media_path"],
        }
        if r["modality"] == "text":
            texts[r["record_id"]] = r["content"] or ""
    conn.close()
    # 语料里文本单元的 feature 为空（设计如此：文本特征由引擎现场算），
    # 但本实验要离线跑，必须在这里补算 bge 句向量（531 维）。
    from app.engines.hashing import features as F
    n_calc = 0
    for rid, u in units.items():
        if u.get("text") and u["text"]["feature"] is None:
            txt = texts.get(rid, "")
            if txt:
                u["text"]["feature"] = F.semantic_feature(txt)
                n_calc += 1
    print(f"  现算文本特征 {n_calc} 条（bge 531 维）")
    return records, units


def subsample(records, units, n, rng):
    """分层子采样：按数据集配额，保证各数据集都在。"""
    by_ds = {}
    for r in records:
        by_ds.setdefault(r["dataset"], []).append(r)
    total = len(records)
    picked = []
    for ds, group in sorted(by_ds.items()):
        k = max(1, int(round(n * len(group) / total)))
        picked.extend(rng.sample(group, min(k, len(group))))
    picked.sort(key=lambda r: r["record_id"])
    # 只保留三个模态里至少有一个有特征的记录
    out = []
    for r in picked:
        u = units.get(r["record_id"]) or {}
        if any((v.get("feature") for v in u.values())):
            out.append(r)
    return out


def build_features(records, units):
    """按「模态@维度」分通道收集特征，缺失视图置 None。

    ★ 必须按维度分通道：audio 有 64 维（MFCC）和 2048 维（AVDD acoustic）两种，
      混在一个通道里维度不齐，gram_masked 会直接报错。
      这与引擎的通道化设计一致（text@531 / audio@64 / audio@2048 / image@1280）。
    """
    # 先探测每个模态会出现哪些维度
    dims = {}
    for r in records:
        u = units.get(r["record_id"]) or {}
        for m, v in u.items():
            f = v.get("feature")
            if f:
                dims.setdefault(m, set()).add(len(f))
    chans = []
    for m in sorted(dims):
        for d in sorted(dims[m]):
            chans.append((m, d))
    feats = {f"{m}@{d}": [] for m, d in chans}
    for r in records:
        u = units.get(r["record_id"]) or {}
        for m, d in chans:
            v = u.get(m)
            f = v.get("feature") if v else None
            feats[f"{m}@{d}"].append(f if (f and len(f) == d) else None)
    return feats


# ────────────────────────────── 路 A：Z 矩阵 ──────────────────────────────
def learn_theme_matrix(records, mode="auto", min_count=3):
    """构造标签语义相关矩阵 Z（c×c）。

    auto  ：按标签共现的 PMI 学（PMI(p,q) = log P(p,q)/(P(p)P(q))），
            再按行归一化到 [0,1]。共现越"超出预期"越相关。
    manual：按 SYNONYM_GROUPS 的同义先验。
    """
    themes = sorted({t for r in records for t in r["themes"]})
    c = len(themes)
    ti = {t: i for i, t in enumerate(themes)}
    if mode == "manual":
        Z = np.eye(c)
        for g in SYNONYM_GROUPS:
            idx = [ti[t] for t in g if t in ti]
            for a in idx:
                for b in idx:
                    if a != b:
                        Z[a][b] = 0.85
        return themes, Z
    # auto：共现 → PMI
    cnt = np.zeros((c, c))
    for r in records:
        ts = [ti[t] for t in r["themes"] if t in ti]
        for a in ts:
            for b in ts:
                cnt[a][b] += 1
    # ★ PMI(p,q) = log( P(p,q) / (P(p)·P(q)) )
    #   之前写成 log(p·P(p)·P(q)) —— 符号反了，log 的参数恒 < 1 → 全负 → 归一化后全 0。
    total = max(1.0, cnt.sum())
    p = cnt / total
    pa = p.sum(axis=1, keepdims=True)
    pb = p.sum(axis=0, keepdims=True)
    with np.errstate(divide="ignore", invalid="ignore"):
        ratio = p / (pa * pb)
        pmi = np.log(np.where(ratio > 0, ratio, 1.0))
    pmi = np.where(np.isfinite(pmi), pmi, 0.0)
    np.fill_diagonal(pmi, 0.0)
    # 只保留共现次数足够的对（稀疏共现不可信）
    enough = cnt >= min_count
    pmi = np.where(enough, pmi, 0.0)
    # 行归一化到 [0,1]
    mx = pmi.max(axis=1, keepdims=True)
    mx = np.where(mx > 0, mx, 1.0)
    Z = np.clip(pmi / mx, 0.0, 1.0)
    np.fill_diagonal(Z, 1.0)
    return themes, Z


def semantic_similarity(tags_list, themes, Z, lambda_weak):
    """Z 扩展 + 余弦相似度（DLCH Eq.3 形式）。返回 n×n。"""
    ti = {t: i for i, t in enumerate(themes)}
    n = len(tags_list)
    T = np.zeros((n, len(themes)))
    for i, ts in enumerate(tags_list):
        for t in ts:
            if t in ti:
                T[i, ti[t]] = 1.0
    L = T @ Z                      # 语义扩展：Z 把同义主题点亮
    inter = L @ L.T
    norm = (L ** 2).sum(axis=1)
    denom = norm[:, None] + norm[None, :]
    with np.errstate(divide="ignore", invalid="ignore"):
        S = np.where(denom > 0, 2.0 * inter / np.where(denom > 0, denom, 1.0), 0.0)
    np.fill_diagonal(S, 1.0)
    return S * lambda_weak


# ────────────────────────────── 路 B：分类损失 ──────────────────────────────
def fit_classification(features, themes_of, code_length=64, epochs=60,
                       lr=3e-3, lam_q=0.2, lam_b=0.05, lam_c=0.3,
                       seed=42, verbose=False):
    """多标签分类损失驱动（OLCH 风格），Adam 优化。

    每模态一个投影 W_m；共享一个标签分类器 U（c×r）。
    损失 = Σ_m [ BCE(B_m Uᵀ, Y) + λ_q·量化 + λ_b·平衡 ] + λ_c·跨模态码一致
    """
    rng = np.random.default_rng(seed)
    mods = [m for m in features if any(v is not None for v in features[m])]
    n = len(features[mods[0]])
    c = len(themes_of)
    # 标签矩阵 Y（n×c）
    Y = np.zeros((n, c))
    for i, ts in enumerate(themes_of):
        for t in ts:
            ti = themes_of.index(t) if isinstance(t, str) else int(t)
            Y[i, ti] = 1.0
    # 特征矩阵（缺失置零，另用 mask 标记）
    Xs, masks = {}, {}
    for m in mods:
        rows = features[m]
        dim = next(len(r) for r in rows if r is not None)
        X = np.zeros((n, dim))
        mk = np.zeros(n)
        for i, r in enumerate(rows):
            if r is not None:
                X[i] = r
                mk[i] = 1.0
        Xs[m] = X
        masks[m] = mk
    # 正样本权重
    pos = Y.sum(axis=0)
    neg = n - pos
    pos_weight = np.sqrt(np.clip(neg / np.maximum(pos, 1.0), 1.0, 50.0))
    W = {m: rng.normal(0, 0.05, (Xs[m].shape[1], code_length)) for m in mods}
    U = rng.normal(0, 0.05, (c, code_length))
    params = {**{f"W_{m}": W[m] for m in mods}, "U": U}
    mom = {k: np.zeros_like(v) for k, v in params.items()}
    vel = {k: np.zeros_like(v) for k, v in params.items()}
    b1, b2, eps = 0.9, 0.999, 1e-8
    step = 0
    for ep in range(epochs):
        step += 1
        grads = {k: np.zeros_like(v) for k, v in params.items()}
        codes = {}
        for m in mods:
            M = Xs[m] @ W[m]
            B = np.sign(M)
            B[B == 0] = 1.0
            codes[m] = (M, B)
            logits = B @ U.T
            p = 1.0 / (1.0 + np.exp(-np.clip(logits, -30, 30)))
            # BCE，只在有该视图的样本上算。
            # ★ 类别不平衡：38 个主题里每条记录只有 1~3 个正样本（正样本率 ~3%），
            #   不加权的话全预测 0 就能拿到很低的 loss → 训练退化。
            #   用 pos_weight = (负样本数/正样本数)^0.5 平衡（平方根是折中，
            #   完全线性加权容易过拟合到少数正类）。
            w = masks[m][:, None]
            pw = pos_weight[None, :]
            bce = -(Y * pw * np.log(p + 1e-9)
                    + (1 - Y) * np.log(1 - p + 1e-9))
            gB = (p - Y) * pw / n                # d BCE / d logits
            grads["U"] += gB.T @ B * w
            # 量化：M 拉向 ±1
            gq = 2.0 * lam_q * (M - B) * w
            # 平衡：每行和接近 0
            gb = 2.0 * lam_b * (M.sum(axis=1, keepdims=True) @ np.ones((1, code_length))) * w
            grads[f"W_{m}"] += Xs[m].T @ (gB @ U + gq + gb)
        # 跨模态码一致
        for i in range(len(mods)):
            for j in range(i + 1, len(mods)):
                mi, mi_ = mods[i], mods[j]
                both = masks[mi] * masks[mi_]
                d = codes[mi][1] - codes[mi_][1]
                grads[f"W_{mi}"] += (2.0 * lam_c / n) * (Xs[mi] * both[:, None]).T @ d
                grads[f"W_{mi_}"] += (2.0 * lam_c / n) * (Xs[mi_] * both[:, None]).T @ (-d)
        # Adam
        for k in params:
            g = grads[k]
            mom[k] = b1 * mom[k] + (1 - b1) * g
            vel[k] = b2 * vel[k] + (1 - b2) * g * g
            mh = mom[k] / (1 - b1 ** step)
            vh = vel[k] / (1 - b2 ** step)
            upd = lr * mh / (np.sqrt(vh) + eps)
            # 梯度裁剪：BCE + 平衡损失的梯度量级差异大，不裁会一步跳飞
            gn = float(np.linalg.norm(upd))
            if gn > 5.0:
                upd = upd * (5.0 / gn)
            params[k] -= upd
        W = {m: params[f"W_{m}"] for m in mods}
        U = params["U"]
        if verbose and (ep + 1) % 20 == 0:
            print(f"      ep{ep+1} loss~{float(np.abs(g).mean()):.4f}")
    return W, mods


# ────────────────────────────── 评估 ──────────────────────────────
def encode_query(model, W, feat):
    """用投影矩阵编码 → 二值码。

    ★ ridge_fit 返回的是 W_c = (XᵀX+εI)⁻¹XᵀB，形状是 **K×d**（码长×特征维），
      所以编码是 W.T @ x，不是 x @ W。方向搞反会报维度不匹配。
    """
    v = np.asarray(linalg.normalize_row(feat))
    W = np.asarray(W)
    if W.shape[0] != v.shape[0]:          # K×d → 转成 d×K 再左乘
        W = W.T
    return [1 if x >= 0 else -1 for x in (v @ W)]


def evaluate(codes_by_chan, records, train_idx, eval_idx, topk=10):
    """在训练集里检索评估集：P@1 / P@5 / mAP@10（主题匹配）。

    codes_by_chan 是「通道名 → {记录原始下标: 码}」；按模态归并后评估。
    同一记录在同一模态下可能有多个通道（如 audio@64 / audio@2048），
    查询与候选都取第一个存在的通道。
    """
    out = {}
    by_mod = {}
    for ch, d in codes_by_chan.items():
        by_mod.setdefault(ch.split("@")[0], []).append((ch, d))
    for qm, chans in by_mod.items():
        # 候选：按 train_idx 的位置排列（检索时按位置取，不能用原始下标）
        tr_tags = [records[i]["themes"] for i in train_idx]
        train_codes, train_pos = [], []
        for pos, gi in enumerate(train_idx):
            code = None
            for ch, d in chans:
                if gi in d:
                    code = d[gi]
                    break
            if code is not None:
                train_codes.append(code)
                train_pos.append(pos)
        if not train_codes:
            continue
        p1 = p5 = 0
        aps = []
        cnt = 0
        for qi in eval_idx:
            qc = None
            for ch, d in chans:
                if qi in d:
                    qc = d[qi]
                    break
            if qc is None:
                continue
            qt = set(records[qi]["themes"])
            if not qt:
                continue
            cnt += 1
            dists = [sum(1 for a, b in zip(qc, tc) if a != b)
                     for tc in train_codes]
            order = np.argsort(dists)[:topk]
            hits = [bool(set(tr_tags[train_pos[j]]) & qt) for j in order]
            p1 += 1 if hits[0] else 0
            p5 += 1 if any(hits[:5]) else 0
            num, tot = 0.0, 0
            for i, h in enumerate(hits, 1):
                if h:
                    num += 1.0 / i
                    tot += 1
            aps.append(num / tot if tot else 0.0)
        if cnt:
            out[qm] = {"P@1": p1 / cnt, "P@5": p5 / cnt,
                       "mAP@10": float(np.mean(aps)), "n": cnt}
    return out

# ────────────────────────────── 主流程 ──────────────────────────────
def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--n", type=int, default=2000)
    ap.add_argument("--seed", type=int, default=42)
    ap.add_argument("--epochs", type=int, default=60)
    ap.add_argument("--code-length", type=int, default=64)
    ap.add_argument("--out", default="")
    args = ap.parse_args()

    rng = random.Random(args.seed)
    np.random.seed(args.seed)

    print(f"读取语料…")
    records, units = load_corpus()
    print(f"  全量 {len(records)} 条记录")
    sub = subsample(records, units, args.n, rng)
    print(f"  分层子采样 → {len(sub)} 条")
    feats = build_features(sub, units)
    tags_list = [r["themes"] for r in sub]
    print("    通道：")
    for m in feats:
        have = sum(1 for v in feats[m] if v is not None)
        print(f"      {m:<14} 有特征 {have}/{len(sub)}")
    # 评估时按模态聚合所有同模态通道
    chan_mod = {c: c.split("@")[0] for c in feats}

    # 留出：80% 训练 / 20% 评估
    idx = list(range(len(sub)))
    rng.shuffle(idx)
    n_tr = int(len(idx) * 0.8)
    train_idx, eval_idx = sorted(idx[:n_tr]), sorted(idx[n_tr:])
    print(f"  训练 {len(train_idx)} / 评估 {len(eval_idx)}")

    tr_recs = [sub[i] for i in train_idx]
    tr_feats = {m: [feats[m][i] for i in train_idx] for m in feats}
    tr_tags = [tags_list[i] for i in train_idx]

    results = {}

    # ── 路 0：基线 ──
    print("\n[路0] 基线：Jaccard + 特征分解")
    t0 = time.time()
    from app.engines.hashing.pairing import PairingRegistry
    reg = PairingRegistry()
    tr_units = []
    for r in tr_recs:
        for m in ("text", "audio", "image"):
            if (units.get(r["record_id"]) or {}).get(m):
                tr_units.append({"record_id": r["record_id"], "modality": m})
    for r in tr_recs:
        pt = r.get("pairing_type")
        if not pt:
            continue
        for a, b in (("text", "audio"), ("audio", "image"), ("text", "image")):
            if pt == f"same_source_{a}_{b}":
                reg.declare(r["record_id"], a, b)
    S0 = np.asarray(build_supervision(tr_recs, tr_units, reg), dtype=np.float64)
    model0 = OnlineSupervisedCMFH(code_length=args.code_length)
    model0.fit(tr_feats, S0)
    t0 = time.time() - t0
    codes0 = {}
    for ch in feats:
        W = (model0.W or {}).get(ch)
        if W is None:
            continue
        codes0[ch] = {}
        # 全部记录都要编码：训练集用训练时的 W 编码，评估集也用同一个 W
        # 推理编码 —— 这才是真实使用场景（查询码与库码同源）
        for gi in range(len(sub)):
            f = feats[ch][gi]
            if f is None:
                continue
            codes0[ch][gi] = encode_query(model0, np.asarray(W), f)
    ev0 = evaluate(codes0, sub, train_idx, eval_idx)
    results["路0_基线"] = {"metrics": ev0, "train_sec": round(t0, 1)}
    print(f"  训练 {t0:.1f}s  {ev0}")

    # ── 路 A：Z 矩阵 ──
    for zmode in ("auto", "manual"):
        print(f"\n[路A-{zmode}] Z 矩阵增强 + 余弦")
        t0 = time.time()
        themes, Z = learn_theme_matrix(tr_recs, mode=zmode)
        SA = semantic_similarity(tr_tags, themes, Z, 0.3)
        # 同源对提到强约束（与基线一致）
        idx_map = {r["record_id"]: i for i, r in enumerate(tr_recs)}
        for r in tr_recs:
            pt = r.get("pairing_type")
            if not pt:
                continue
            for a, b in (("text", "audio"), ("audio", "image"), ("text", "image")):
                if pt == f"same_source_{a}_{b}":
                    i = idx_map[r["record_id"]]
                    SA[i][i] = 1.0
        modelA = OnlineSupervisedCMFH(code_length=args.code_length)
        modelA.fit(tr_feats, SA)
        t0 = time.time() - t0
        codesA = {}
        for ch in feats:
            W = (modelA.W or {}).get(ch)
            if W is None:
                continue
            codesA[ch] = {}
            for gi in range(len(sub)):
                f = feats[ch][gi]
                if f is None:
                    continue
                codesA[ch][gi] = encode_query(modelA, np.asarray(W), f)
        evA = evaluate(codesA, sub, train_idx, eval_idx)
        results[f"路A_Z_{zmode}"] = {"metrics": evA, "train_sec": round(t0, 1),
                                     "n_themes": len(themes)}
        print(f"  训练 {t0:.1f}s  {evA}")

    # ── 路 B：分类损失 ──
    print(f"\n[路B] 多标签分类损失（Adam，{args.epochs} 轮）")
    t0 = time.time()
    themes_all = sorted({t for ts in tr_tags for t in ts})
    ti = {t: i for i, t in enumerate(themes_all)}
    tr_tags_idx = [[ti[t] for t in ts if t in ti] for ts in tr_tags]
    WB, modsB = fit_classification(tr_feats, tr_tags_idx,
                                   code_length=args.code_length,
                                   epochs=args.epochs, seed=args.seed)
    t0 = time.time() - t0
    codesB = {}
    for m in modsB:
        codesB[m] = {}
        for gi in range(len(sub)):
            f = feats[m][gi]
            if f is None:
                continue
            v = np.asarray(linalg.normalize_row(f))
            Wb = np.asarray(WB[m])
            if Wb.shape[0] != v.shape[0]:
                Wb = Wb.T
            codesB[m][gi] = [1 if x >= 0 else -1 for x in (v @ Wb)]
    evB = evaluate(codesB, sub, train_idx, eval_idx)
    results["路B_分类损失"] = {"metrics": evB, "train_sec": round(t0, 1)}
    print(f"  训练 {t0:.1f}s  {evB}")

    # ── 汇总 ──
    print("\n" + "=" * 78)
    print(f"{'方案':<18}{'训练秒':>8}{'文P@1':>9}{'文P@5':>9}{'文mAP':>9}"
          f"{'音mAP':>9}{'图mAP':>9}")
    print("-" * 78)
    for k, v in results.items():
        m = v["metrics"]
        def g(mod, kk):
            return m.get(mod, {}).get(kk, float("nan"))
        print(f"{k:<18}{v['train_sec']:>8.1f}{g('text','P@1'):>9.3f}"
              f"{g('text','P@5'):>9.3f}{g('text','mAP@10'):>9.3f}"
              f"{g('audio','mAP@10'):>9.3f}{g('image','mAP@10'):>9.3f}")
    print("=" * 78)

    if args.out:
        with open(args.out, "w", encoding="utf-8") as f:
            json.dump(results, f, ensure_ascii=False, indent=2)
        print(f"→ {args.out}")


if __name__ == "__main__":
    main()
