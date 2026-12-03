"""把 MMPsy(T2) 的记录与单元**追加**进已有语料库，避免全量重建。

背景
----
build_real_corpus.py 是全量重建：EATD+CSEMOTIONS+FER 的特征提取要十几分钟。
做消融实验时只需要在既有语料上加/减一个数据集，不必重算其他部分。

用法
----
    python scripts/append_dataset_to_corpus.py --dataset mmpsy_t2 \\
        --root D:/DaChuang/MMPsy --sample-max 0
"""
from __future__ import annotations

import argparse
import json
import os
import random
import sqlite3
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from scripts.datasets import mmpsy  # noqa: E402

DEFAULT_DB = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                          "data", "hashing", "real_corpus.db")

REC_COLS = ("record_id, themes, severity, alert_level, created_at, window, "
            "context, label, emotion_label, screening_label, label_source, "
            "label_validity, pairing_type, screening_usable")
UNIT_COLS = ("unit_id, record_id, modality, content, themes, alert_level, "
             "created_at, window, media_path, media_kind, feature, dataset, meta")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--dataset", default="mmpsy_t2", choices=("mmpsy", "mmpsy_t2"))
    ap.add_argument("--root", default=r"D:\DaChuang\MMPsy")
    ap.add_argument("--db", default=DEFAULT_DB)
    ap.add_argument("--sample-max", type=int, default=0)
    ap.add_argument("--seed", type=int, default=42)
    ap.add_argument("--dry-run", action="store_true")
    args = ap.parse_args()

    rng = random.Random(args.seed)
    builder = mmpsy.build_t2 if args.dataset == "mmpsy_t2" else mmpsy.build
    res = builder(args.root, rng, sample_max=args.sample_max, num_queries=0)
    recs, units = res["records"], res["units"]
    print(f"待追加：记录 {len(recs)} / 单元 {len(units)}")
    print(f"  对齐统计 {res['meta'].get('align_stats')}")
    if args.dry_run:
        return

    conn = sqlite3.connect(args.db)
    cur = conn.cursor()
    have = {r[0] for r in cur.execute("select record_id from records")}
    skip = sum(1 for r in recs if r["record_id"] in have)
    if skip:
        print(f"  跳过已存在的记录 {skip} 条")
    recs = [r for r in recs if r["record_id"] not in have]

    cur.executemany(
        f"INSERT INTO records ({REC_COLS}) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
        [(r["record_id"], json.dumps(r["themes"], ensure_ascii=False), r.get("severity"),
          r.get("alert_level"), r.get("created_at"), r.get("window"), r.get("context"),
          r.get("label"), r.get("emotion_label"), r.get("screening_label"),
          r.get("label_source"), r.get("label_validity"), r.get("pairing_type"),
          1 if r.get("screening_usable") else 0) for r in recs])
    cur.executemany(
        f"INSERT INTO units ({UNIT_COLS}) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)",
        [(u["unit_id"], u["record_id"], u["modality"], u.get("content"),
          json.dumps(u.get("themes") or [], ensure_ascii=False), u.get("alert_level"),
          u.get("created_at"), u.get("window"), u.get("media_path"), u.get("media_kind"),
          json.dumps(u["feature"]) if u.get("feature") else None,
          u.get("dataset"),
          json.dumps(u.get("meta") or {}, ensure_ascii=False)) for u in units])
    conn.commit()

    for t in ("records", "units", "queries"):
        n = conn.execute(f"select count(*) from {t}").fetchone()[0]
        print(f"  追加后 {t}: {n}")
    print("  模态分布:", dict(conn.execute(
        "select modality, count(*) from units group by modality")))
    print("  数据集分布:", dict(conn.execute(
        "select dataset, count(*) from units group by dataset")))
    conn.close()


if __name__ == "__main__":
    main()
