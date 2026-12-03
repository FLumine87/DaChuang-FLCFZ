"""按当前配置刷新语料库里的**媒体特征**，不重建语料本身。

背景
----
切换图像特征后端（hand HOG 192 维 → cnn MobileNetV2 1280 维）后，
索引用的是新特征，但语料库 units.feature 里仍是旧值 —— 任何人拿这份
语料重建索引都会得到不同结果，实验就不可复现了。

build_real_corpus.py 会连同特征一起重建整个语料（十几分钟，且会连带
重算文本特征）；本脚本只刷新指定模态的特征，几分钟完成，其余列不动。

用法：
    # 刷新图像特征为 CNN 1280 维
    HASHING_IMAGE_FEATURE=cnn python scripts/refresh_corpus_media_features.py --modality image
"""
from __future__ import annotations

import argparse
import json
import os
import sqlite3
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from app.config import settings  # noqa: E402
from app.engines.hashing import real_features as RF  # noqa: E402

DB = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                  "data", "hashing", "real_corpus.db")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--db", default=DB)
    ap.add_argument("--modality", default="image",
                    choices=("image", "audio"))
    ap.add_argument("--limit", type=int, default=0, help="只处理前 N 条（调试用）")
    args = ap.parse_args()
    cnn_features = None
    if args.modality == "image" and str(settings.HASHING_IMAGE_FEATURE).lower() == "cnn":
        from app.engines.hashing.engine import DynamicCrossModalHashingEngine
        cnn_features = DynamicCrossModalHashingEngine()._cnn_image_feature

    conn = sqlite3.connect(args.db)
    cur = conn.cursor()
    rows = cur.execute(
        "select unit_id, media_path, feature from units "
        "where modality=? and media_path is not null and media_path != ''",
        (args.modality,)).fetchall()
    if args.limit:
        rows = rows[:args.limit]
    print(f"待刷新 {args.modality} 单元 {len(rows)} 个"
          f"（当前配置 HASHING_IMAGE_FEATURE={settings.HASHING_IMAGE_FEATURE}）")

    done = fail = skip = 0
    t0 = time.time()
    for unit_id, path, _feature in rows:
        if not path or not os.path.exists(path):
            skip += 1
            continue
        try:
            if args.modality == "image":
                vec = cnn_features(path) if cnn_features else RF.image_feature(path)
            else:
                vec = RF.audio_feature(path)
        except Exception as exc:
            print(f"  ! {unit_id}: {type(exc).__name__}: {exc}")
            fail += 1
            continue
        if not vec:
            skip += 1
            continue
        cur.execute("update units set feature=? where unit_id=?",
                    (json.dumps(list(vec)), unit_id))
        done += 1
        if done % 500 == 0:
            conn.commit()
            print(f"  … {done}/{len(rows)}  用时 {time.time() - t0:.0f}s", flush=True)
    conn.commit()

    dims = {}
    for (f,) in cur.execute(
            "select feature from units where modality=? and feature is not null "
            "and feature != ''", (args.modality,)):
        try:
            d = len(json.loads(f))
            dims[d] = dims.get(d, 0) + 1
        except Exception:
            pass
    print(f"完成：刷新 {done}，跳过 {skip}，失败 {fail}，用时 {time.time() - t0:.0f}s")
    print(f"  刷新后 {args.modality} 特征维度分布: {dims}")
    conn.close()


if __name__ == "__main__":
    main()
