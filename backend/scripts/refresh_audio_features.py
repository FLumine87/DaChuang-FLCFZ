"""刷新语料库里的音频特征（多进程）。

背景
----
语音通道此前是 64 维手工 MFCC 统计量。图像通道换成 MobileNetV2-FER 1280 维后，
图搜图 mAP 从 0.1455 → 0.4521（3.1 倍），语音要拿到同量级收益就得用深度特征。

实测（CSEMOTIONS 七类，同类 vs 异类平均余弦之差 = 判别间隔）：
    64 维 MFCC        间隔 0.0316   ← 几乎无判别力
    768 维 emotion2vec 间隔 0.1937   ← 6.1 倍

本脚本把语料库里 audio 单元的 feature 换成所选后端抽取的特征。
维度变了，通道名也跟着变（audio@64 → audio@768），引擎的通道化会按维度
自动分流，**不需要重建索引的通道结构**，但需要重建索引以重新编码。

用法：
    python scripts/refresh_audio_features.py --backend emotion2vec --workers 8
    python scripts/refresh_audio_features.py --backend mfcc
"""
from __future__ import annotations

import argparse
import json
import os
import sqlite3
import sys
import time
from multiprocessing import Pool

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

DB = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                  "data", "hashing", "real_corpus.db")

_ENC = None
_BACKEND = "mfcc"


def _init_worker(backend: str):
    """每个进程各自建一份编码器（ONNX session 不能跨进程共享）。"""
    global _ENC, _BACKEND
    _BACKEND = backend
    if backend == "emotion2vec":
        from app.engines.hashing.speech_encoder import get_encoder
        _ENC = get_encoder()
    else:
        from app.engines.hashing import real_features as RF
        _ENC = RF


def _extract(path: str):
    try:
        if _BACKEND == "emotion2vec":
            return _ENC.feature(path) if _ENC else None
        return _ENC.audio_feature(path)
    except Exception:
        return None


def _feat_only(item):
    """只抽特征、不管路径是否存在（算均值用）。"""
    path = item[0]
    if not os.path.exists(path):
        return None
    try:
        if _BACKEND == "emotion2vec":
            return _ENC.feature(path) if _ENC else None
        return _ENC.audio_feature(path)
    except Exception:
        return None


def _work(item):
    """模块级 worker（局部函数无法被 multiprocessing pickle）。"""
    uid, path = item
    if not os.path.exists(path):
        return uid, None
    return uid, _extract(path)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--backend", default="emotion2vec",
                    choices=("emotion2vec", "mfcc"))
    ap.add_argument("--db", default=DB)
    ap.add_argument("--workers", type=int, default=8)
    ap.add_argument("--seed", type=int, default=42)
    ap.add_argument("--limit", type=int, default=0)
    ap.add_argument("--center", action="store_true",
                    help="去共性：先算语料级均值存到 models/audio_feature_center.npy，"
                         "再刷新特征（查询时减同一均值）")
    ap.add_argument("--center-sample", type=int, default=800,
                    help="算均值时采样多少条（均值只需捕捉主方向，800 条足够；"
                         "0 = 全量，但单进程会跑数小时）")
    args = ap.parse_args()

    if args.backend == "emotion2vec":
        from app.engines.hashing.speech_encoder import get_encoder
        if get_encoder() is None:
            print("  ✗ emotion2vec 编码器不可用（模型缺失）")
            print("    先跑：python scripts/download_speech_model.py")
            return 1

    conn = sqlite3.connect(args.db)
    cur = conn.cursor()

    if args.center:
        # ── 第一遍：算语料级均值 ──
        import numpy as np
        from app.engines.hashing.speech_encoder import get_encoder
        enc = get_encoder()
        if enc is None:
            print("  ✗ 编码器不可用")
            return 1
        rows_c = cur.execute(
            "select media_path from units where modality='audio' "
            "and media_path is not null and media_path != ''").fetchall()
        paths = [r[0] for r in rows_c]
        import random as _random
        if args.center_sample and args.center_sample < len(paths):
            paths = _random.Random(args.seed).sample(paths, args.center_sample)
        print(f"  第 1 遍：算全局均值（采样 {len(paths)} / {len(rows_c)} 条，"
              f"{args.workers} 进程）…")
        acc, n_ok = None, 0
        with Pool(args.workers, initializer=_init_worker,
                  initargs=(args.backend,)) as pool:
            for vec in pool.imap(_feat_only, [(p,) for p in paths], chunksize=4):
                if vec is None:
                    continue
                a = np.asarray(vec, dtype=np.float64)
                acc = a.copy() if acc is None else acc + a
                n_ok += 1
                if n_ok % 200 == 0:
                    print(f"    {n_ok}/{len(paths)}", flush=True)
        if not n_ok:
            print("  ✗ 没能算出均值")
            return 1
        mu = (acc / n_ok).astype(np.float32)
        center_path = os.path.join(
            os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
            "models", "audio_feature_center.npy")
        np.save(center_path, mu)
        print(f"  ✓ 均值已存 {center_path}（{n_ok} 条，"
              f"模长 {float(np.linalg.norm(mu)):.4f}）")

    rows = cur.execute(
        "select unit_id, media_path from units where modality='audio' "
        "and media_path is not null and media_path != ''").fetchall()
    if args.limit:
        rows = rows[:args.limit]
    print(f"待刷新音频单元 {len(rows)} 个  后端={args.backend}  进程={args.workers}")
    t0 = time.time()

    done = fail = 0
    dims = {}

    with Pool(args.workers, initializer=_init_worker,
              initargs=(args.backend,)) as pool:
        for uid, vec in pool.imap_unordered(_work, rows, chunksize=8):
            if vec is None:
                fail += 1
                continue
            d = len(vec)
            dims[d] = dims.get(d, 0) + 1
            cur.execute("update units set feature=? where unit_id=?",
                        (json.dumps([float(v) for v in vec]), uid))
            done += 1
            if done % 300 == 0:
                conn.commit()
                el = time.time() - t0
                print(f"  {done}/{len(rows)}  {el:.0f}s  "
                      f"剩余约 {(len(rows) - done) * el / max(1, done) / 60:.1f} 分钟",
                      flush=True)
    conn.commit()
    el = time.time() - t0
    print(f"✓ 刷新 {done} 个，失败 {fail} 个，用时 {el / 60:.1f} 分钟")
    print(f"  特征维度分布: {dims}")

    # 通道名会随之改变
    if dims:
        d = max(dims, key=dims.get)
        print(f"  → 新的语音通道名：audio@{d}")
        print("  ★ 维度变了，需要重建索引（删 index.db 与 hashing_state.json 后启动）")
    conn.close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
