"""语音特征增强实验：64 维手工 MFCC 统计量  vs  带回频谱包络的增强版。

背景
----
图像通道已经证明过一次：HOG 192 维 → MobileNetV2-FER 1280 维，
图搜图 0.1455 → 0.4521（3.1 倍）。语音通道还是 64 维手工统计量，
是现在最弱的一环（音搜文/音搜音远低于文搜文）。

先做**零下载**的版本：现有 64 维只保留 MFCC 的时域均值/标准差，
而 MFCC 本身只留 20 个倒谱系数 —— **原始频谱包络被整个丢掉了**，
而情绪的"音色"信息主要在频谱包络里（12-01 用 MMPsy 的 mel 160 维
做过真同源约束，汉明距离降了 2.2 位，方向是对的）。

增强版 v2（纯 numpy，复用 real_features 的 STFT/mel 实现）：
    ① MFCC c1..c20 帧均值            (20)   ← 原有
    ② MFCC c1..c20 帧标准差          (20)   ← 原有
    ③ MFCC c1..c16 Δ 帧均值          (16)   ← 原有
    ④ 韵律 8 维                       (8)   ← 原有
    ⑤ ★ mel 频谱 80 bin 帧均值       (80)   ← 新增：频谱包络的静态音色
    ⑥ ★ mel 频谱 80 bin 帧标准差     (80)   ← 新增：音色随时间的起伏
    ⑦ ★ 谱形状 4 维（质心/平坦度/滚降/熵） (4)  ← 新增
    ⑧ ★ MFCC 19×19 协方差上三角     (190)  ← 新增：帧间相关性，语音识别的标准做法
    合计 418

用法：
    python scripts/exp_audio_feature_variants.py --n 2000 --seed 42
"""
from __future__ import annotations

import argparse
import json
import os
import random
import sys
import time

import numpy as np

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from app.engines.hashing import real_features as RF  # noqa: E402
from app.engines.hashing.cmfh import OnlineSupervisedCMFH  # noqa: E402
from app.engines.hashing.pairing import PairingRegistry, build_supervision  # noqa: E402

CORPUS = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                      "data", "hashing", "real_corpus.db")

_N_MELS_V2 = 80


def audio_feature_v2(path):
    """增强版语音特征（418 维）。失败返回 None。"""
    try:
        x, sr = RF._read_wav(path)
        if x is None or len(x) < 256:
            return None
        xe = np.append(x[:1], x[1:] - RF._PREEMPH * x[:-1])
        power = RF._stft_power(xe)
        # ①~③ MFCC 部分（与现有一致）
        mel26 = RF._mel_filterbank(sr, RF._N_FFT, RF._N_MELS) @ power.T
        mfcc = RF._dct2(np.log(mel26 + 1e-8), RF._N_MFCC + 1)
        mean = mfcc[1:].mean(axis=1) / 10.0
        std = mfcc[1:].std(axis=1) / 10.0
        delta = np.diff(mfcc[1:], axis=1)
        dmean = (delta.mean(axis=1) if delta.size else np.zeros(RF._N_MFCC))[:16] / 10.0
        # ④ 韵律（与现有实现一致）
        ps = power.sum(axis=0).astype(np.float64) + 1e-9
        freqs = np.linspace(0.0, sr / 2.0, power.shape[1])
        centroid = float((freqs * ps).sum() / ps.sum() / max(1.0, sr / 2.0))
        flatness = float(np.exp(np.mean(np.log(ps))) / (ps.mean() + 1e-12))
        frame_e = np.sqrt(power.mean(axis=1) + 1e-12)
        f0_mean, f0_std, voiced = RF._pitch_stats(x, sr)
        pros = np.array([
            float(np.log(frame_e.mean() + 1e-6)) / 5.0,
            float(np.log(frame_e.std() + 1e-6)) / 5.0,
            centroid, min(1.0, flatness),
            f0_mean / 200.0, f0_std / 200.0, voiced,
            float(np.mean(np.abs(np.diff(np.sign(x))) > 0)),
        ], dtype=np.float64)
        # ⑤⑥ mel 频谱包络统计（80 bin）
        mel80 = RF._mel_filterbank(sr, RF._N_FFT, _N_MELS_V2) @ power.T
        mel_mean = mel80.mean(axis=1)
        mel_std = mel80.std(axis=1)
        # ⑦ 谱形状
        p = power + 1e-12
        pn = p / p.sum(axis=0, keepdims=True)
        psd = (pn * np.log(np.clip(pn, 1e-12, None))).sum(axis=0)      # 谱熵
        roll = np.cumsum(p, axis=0)
        tot = roll[-1] + 1e-12
        roll85 = np.argmax(roll >= 0.85 * tot, axis=0) / max(1, power.shape[0])
        shape = np.array([centroid, min(1.0, flatness),
                          float(roll85.mean()), float(psd.mean() * 10.0)])
        # ⑧ MFCC 19×19 协方差上三角（不含对角）
        m19 = mfcc[1:19]
        if m19.shape[0] >= 19 and m19.shape[1] >= 2:
            cov = np.cov(m19)
            iu = np.triu_indices(19, k=1)
            covvec = cov[iu] / 100.0
        else:
            covvec = np.zeros(19 * 18 // 2)
        vec = np.concatenate([mean, std, dmean, pros,
                              mel_mean, mel_std, shape, covvec])
        n = float(np.linalg.norm(vec))
        if n > 0:
            vec = vec / n
        return [float(v) for v in vec]
    except Exception:
        return None


def audio_feature_emotion2vec(path):
    """768 维 emotion2vec+ 帧级均值池化特征（深度语音情绪表征）。"""
    from app.engines.hashing.speech_encoder import get_encoder
    enc = get_encoder()
    if enc is None:
        return None
    return enc.feature(path)


# ──────────────────────────── 数据 ────────────────────────────
def load_corpus():
    import sqlite3
    conn = sqlite3.connect(CORPUS)
    conn.row_factory = sqlite3.Row
    ds_of = {}
    for rid, ds in conn.execute("select record_id, dataset from units"):
        ds_of.setdefault(rid, ds)
    records = []
    for r in conn.execute("select record_id, themes, pairing_type from records"):
        records.append({"record_id": r["record_id"],
                        "themes": json.loads(r["themes"] or "[]"),
                        "pairing_type": r["pairing_type"],
                        "dataset": ds_of.get(r["record_id"], "?")})
    units = {}
    for r in conn.execute("select record_id, modality, feature, media_path, content"
                           " from units"):
        units.setdefault(r["record_id"], {})[r["modality"]] = {
            "feature": json.loads(r["feature"]) if r["feature"] else None,
            "media_path": r["media_path"],
            "content": r["content"] or "",
        }
    conn.close()
    from app.engines.hashing import features as F
    for rid, u in units.items():
        if u.get("text") and u["text"]["feature"] is None and u["text"]["content"]:
            u["text"]["feature"] = F.semantic_feature(u["text"]["content"])
    return records, units


def subsample(records, units, n, rng):
    by_ds = {}
    for r in records:
        by_ds.setdefault(r["dataset"], []).append(r)
    total = len(records)
    picked = []
    for ds, g in sorted(by_ds.items()):
        k = max(1, int(round(n * len(g) / total)))
        picked.extend(rng.sample(g, min(k, len(g))))
    picked.sort(key=lambda r: r["record_id"])
    return [r for r in picked
            if any((v.get("feature") for v in (units.get(r["record_id"]) or {}).values()))]


def build_channels(records, units, audio_feat_fn):
    """通道名 → 特征列表（缺失置 None），**每条记录在每个通道里占一行**。

    ★ 必须先确定通道的维度集合，再逐记录填（缺失填 None）。
      若只在「有特征时」append，通道的行就会与记录错位 → 训练与检索全乱。
    """
    n = len(records)
    # ① 先扫出每个模态会出现哪些维度
    dims = {"text": set(), "image": set()}
    for r in records:
        u = units.get(r["record_id"]) or {}
        for m in ("text", "image"):
            v = (u.get(m) or {}).get("feature")
            if v:
                dims[m].add(len(v))
    # 音频维度要等实际提取完才知道 → 先算出来
    audio_feats = []
    for r in records:
        au = (units.get(r["record_id"]) or {}).get("audio")
        v = None
        if au and au.get("media_path"):
            v = audio_feat_fn(au["media_path"])
        if v is None and au:
            v = au.get("feature")
        audio_feats.append(v)
    adims = {len(v) for v in audio_feats if v}
    dims["audio"] = adims

    chans = [f"{m}@{d}" for m in ("text", "audio", "image") for d in sorted(dims[m])]
    out = {ch: [] for ch in chans}
    for i, r in enumerate(records):
        u = units.get(r["record_id"]) or {}
        for m in ("text", "image"):
            v = (u.get(m) or {}).get("feature")
            for ch in out:
                if ch.startswith(f"{m}@"):
                    out[ch].append(v if (v and len(v) == int(ch.split("@")[1])) else None)
        av = audio_feats[i]
        for ch in out:
            if ch.startswith("audio@"):
                out[ch].append(av if (av and len(av) == int(ch.split("@")[1])) else None)
    return out


def evaluate(codes_by_chan, records, train_idx, eval_idx, topk=10):
    out = {}
    by_mod = {}
    for ch, d in codes_by_chan.items():
        by_mod.setdefault(ch.split("@")[0], []).append((ch, d))
    for qm, chans in by_mod.items():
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
            dists = [sum(1 for a, b in zip(qc, tc) if a != b) for tc in train_codes]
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


def run_variant(name, sub, units, audio_fn, seed, code_length):
    feats = build_channels(sub, units, audio_fn)
    n = len(sub)
    idx = list(range(n))
    random.Random(seed).shuffle(idx)
    n_tr = int(len(idx) * 0.8)
    train_idx, eval_idx = sorted(idx[:n_tr]), sorted(idx[n_tr:])
    tr_recs = [sub[i] for i in train_idx]
    tr_units = []
    for i in train_idx:
        for m in ("text", "audio", "image"):
            if (units.get(sub[i]["record_id"]) or {}).get(m):
                tr_units.append({"record_id": sub[i]["record_id"], "modality": m})
    reg = PairingRegistry()
    for r in tr_recs:
        pt = r.get("pairing_type")
        if not pt:
            continue
        for a, b in (("text", "audio"), ("audio", "image"), ("text", "image")):
            if pt == f"same_source_{a}_{b}":
                reg.declare(r["record_id"], a, b)
    tr_feats = {ch: [feats[ch][i] for i in train_idx] for ch in feats}
    S = np.asarray(build_supervision(tr_recs, tr_units, reg), dtype=np.float64)
    model = OnlineSupervisedCMFH(code_length=code_length)
    t0 = time.time()
    model.fit(tr_feats, S)
    train_sec = time.time() - t0
    codes = {}
    for ch in feats:
        W = (model.W or {}).get(ch)
        if W is None:
            continue
        W = np.asarray(W)
        codes[ch] = {}
        for gi in range(n):
            f = feats[ch][gi]
            if f is None:
                continue
            v = np.asarray(RF.linalg.normalize_row(f) if hasattr(RF, "linalg")
                           else np.asarray(f) / (np.linalg.norm(f) or 1.0))
            if W.shape[0] != v.shape[0]:
                Wt = W.T
                c = v @ Wt
            else:
                c = v @ W
            codes[ch][gi] = [1 if x >= 0 else -1 for x in c]
    ev = evaluate(codes, sub, train_idx, eval_idx)
    chans = {c: sum(1 for v in feats[c] if v is not None) for c in feats}
    return {"metrics": ev, "train_sec": round(train_sec, 1), "channels": chans}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--n", type=int, default=2000)
    ap.add_argument("--seed", type=int, default=42)
    ap.add_argument("--code-length", type=int, default=64)
    ap.add_argument("--out", default="")
    args = ap.parse_args()

    print("读取语料…")
    records, units = load_corpus()
    sub = subsample(records, units, args.n, random.Random(args.seed))
    print(f"  子采样 {len(sub)} 条")

    results = {}

    print("\n[基线] 64 维手工 MFCC 统计量（现状，特征取自语料）")
    t0 = time.time()
    r = run_variant("base64", sub, units, lambda p: None, args.seed, args.code_length)
    results["基线_64维"] = r
    print(f"  提取+训练 {time.time()-t0:.1f}s  {r['metrics']}")

    print("\n[增强] v2：加回频谱包络 + 协方差（418 维）")
    t0 = time.time()
    r2 = run_variant("v2", sub, units, audio_feature_v2, args.seed, args.code_length)
    results["增强_v2_418维"] = r2
    print(f"  提取+训练 {time.time()-t0:.1f}s  {r2['metrics']}")

    print("\n[深度] emotion2vec+ 768 维（帧级均值池化）")
    t0 = time.time()
    r3 = run_variant("e2v", sub, units, audio_feature_emotion2vec,
                     args.seed, args.code_length)
    results["emotion2vec_768维"] = r3
    print(f"  提取+训练 {time.time()-t0:.1f}s  {r3['metrics']}")

    print("\n" + "=" * 78)
    print(f"{'方案':<18}{'文mAP':>9}{'文P@1':>9}{'音mAP':>9}{'音P@1':>9}{'图mAP':>9}")
    print("-" * 78)
    for k, v in results.items():
        m = v["metrics"]
        def g(mod, kk):
            return m.get(mod, {}).get(kk, float("nan"))
        print(f"{k:<18}{g('text','mAP@10'):>9.3f}{g('text','P@1'):>9.3f}"
              f"{g('audio','mAP@10'):>9.3f}{g('audio','P@1'):>9.3f}"
              f"{g('image','mAP@10'):>9.3f}")
    print("=" * 78)

    if args.out:
        with open(args.out, "w", encoding="utf-8") as f:
            json.dump(results, f, ensure_ascii=False, indent=2)
        print(f"→ {args.out}")


if __name__ == "__main__":
    main()
