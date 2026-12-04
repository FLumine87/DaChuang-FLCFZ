"""归并历史遗留的重复预警：同一筛查 × 同一风险主题只保留一条。

背景
----
旧版后端在每次多模态补充提交时都会单独 INSERT 一条 alerts，并把 screening_id
指向当时关联的量表筛查；已处置的补充再次提交还会再建一条。最新代码已改为
按「用户 × 风险主题」聚合（见 app/services/risk_queue.py），但库里已有的历史
数据仍会让「我的档案」的同一条筛查挂出十几个重复徽标。

本脚本按「筛查 + 主题」分组（主题会去掉“（相似度 0.79）”“补充#20”这类随提交
变化的后缀），每组保留一条：优先未处置，其次最近更新。其余连同 alert_events
一起删除；删除前会备份数据库文件，并把整批数据写入
backend/data/alert_cleanup_<时间>.json。

用法
----
    python scripts/cleanup_duplicate_alerts.py            # 只预览，不写库
    python scripts/cleanup_duplicate_alerts.py --apply    # 先备份，再执行清理
"""
import argparse
from datetime import datetime
import json
from pathlib import Path
import re
import shutil
import sqlite3
import sys

BACKEND_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(BACKEND_ROOT))

from app.config import settings  # noqa: E402

OPEN_STATUSES = {"pending", "processing"}


def resolve_db_path(raw: str | None) -> Path:
    if raw:
        path = Path(raw)
    else:
        url = str(settings.DATABASE_URL or "")
        if not url.startswith("sqlite"):
            raise SystemExit(f"只支持 SQLite，当前 DATABASE_URL={url!r}")
        path = Path(url.split("sqlite:///", 1)[-1])
    if not path.is_absolute():
        path = (BACKEND_ROOT / path).resolve()
    if not path.exists():
        raise SystemExit(f"数据库不存在：{path}")
    return path


def theme_of(trigger: str | None) -> str:
    """把“同一主题、不同提交”的 trigger 归到同一个键上。"""
    text = str(trigger or "").strip()
    text = re.sub(r"（相似度\s*[\d.]+）", "", text)
    text = re.sub(r"补充#\d+", "补充", text)
    return text or "未命名主题"


def keeper_rank(row: sqlite3.Row):
    """优先保留未处置的；同状态下保留最近更新（再按创建时间、主键兜底）。"""
    return (
        1 if row["status"] in OPEN_STATUSES else 0,
        row["updated_at"] or "",
        row["created_at"] or "",
        row["id"],
    )


def load_alerts(conn: sqlite3.Connection) -> list[sqlite3.Row]:
    return conn.execute(
        "SELECT a.*, s.screening_id AS screening_code "
        "FROM alerts a JOIN screenings s ON s.id = a.screening_id "
        "WHERE a.screening_id IN ("
        "  SELECT screening_id FROM alerts WHERE screening_id IS NOT NULL "
        "  GROUP BY screening_id HAVING COUNT(*) > 1) "
        "ORDER BY a.screening_id, a.id"
    ).fetchall()


def plan(rows: list[sqlite3.Row], conn: sqlite3.Connection):
    """返回 (保留, 删除, 因存在复核任务而跳过)。"""
    grouped: dict[tuple[int, str], list[sqlite3.Row]] = {}
    for row in rows:
        grouped.setdefault((row["screening_id"], theme_of(row["trigger"])), []).append(row)

    keep, drop, skipped = [], [], []
    for group in grouped.values():
        if len(group) == 1:
            keep.append(group[0])
            continue
        ordered = sorted(group, key=keeper_rank, reverse=True)
        keep.append(ordered[0])
        for row in ordered[1:]:
            has_task = conn.execute(
                "SELECT 1 FROM risk_review_tasks WHERE alert_id = ?", (row["alert_id"],)
            ).fetchone()
            (skipped if has_task else drop).append(row)
    return keep, drop, skipped


def main() -> int:
    parser = argparse.ArgumentParser(description="归并同一筛查下的历史重复预警")
    parser.add_argument("--db", help="SQLite 路径；默认取 DATABASE_URL")
    parser.add_argument("--apply", action="store_true", help="备份后真正删除；默认只预览")
    args = parser.parse_args()

    db_path = resolve_db_path(args.db)
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    conn = sqlite3.connect(str(db_path), timeout=15)
    conn.row_factory = sqlite3.Row
    try:
        rows = load_alerts(conn)
        if not rows:
            print(f"没有发现重复预警：{db_path}")
            return 0

        keep, drop, skipped = plan(rows, conn)
        by_screening: dict[str, list[sqlite3.Row]] = {}
        for row in rows:
            by_screening.setdefault(row["screening_code"], []).append(row)

        print(f"数据库：{db_path}")
        print(f"涉及 {len(by_screening)} 条筛查、{len(rows)} 条预警；计划保留 {len(keep)} 条、删除 {len(drop)} 条")
        for code, items in by_screening.items():
            kept = {row["id"] for row in keep}
            dropped = {row["id"] for row in drop}
            print(f"\n{code}（screening id={items[0]['screening_id']}）：{len(items)} 条")
            for row in items:
                if row["id"] in kept:
                    mark = "保留"
                elif row["id"] in dropped:
                    mark = "删除"
                else:
                    mark = "跳过"
                print(f"  [{mark}] {row['alert_id']}  {row['status']:<10}  {row['trigger']}")

        if skipped:
            print(f"\n跳过 {len(skipped)} 条：仍被 risk_review_tasks 引用，需人工确认")
            for row in skipped:
                print(f"  [跳过] {row['alert_id']}  {row['trigger']}")

        if not args.apply:
            print("\n当前为预览模式，未写库。确认无误后加 --apply 执行。")
            return 0
        if not drop:
            print("\n没有需要删除的预警。")
            return 0

        ids = [row["id"] for row in drop]
        placeholders = ",".join("?" * len(ids))
        events = [dict(row) for row in conn.execute(
            f"SELECT * FROM alert_events WHERE alert_id IN ({placeholders})", ids
        )]
        archive = {
            "generated_at": datetime.now().isoformat(timespec="seconds"),
            "database": str(db_path),
            "kept": [dict(row) for row in keep],
            "deleted": [dict(row) for row in drop],
            "alert_events": events,
        }

        backup = db_path.with_name(f"{db_path.name}.bak-{stamp}")
        shutil.copy2(db_path, backup)
        archive_path = BACKEND_ROOT / "data" / f"alert_cleanup_{stamp}.json"
        archive_path.parent.mkdir(parents=True, exist_ok=True)
        archive_path.write_text(json.dumps(archive, ensure_ascii=False, indent=2), encoding="utf-8")

        conn.execute("BEGIN IMMEDIATE")
        conn.execute(f"DELETE FROM alert_events WHERE alert_id IN ({placeholders})", ids)
        conn.execute(f"DELETE FROM alerts WHERE id IN ({placeholders})", ids)
        conn.commit()

        print(f"\n已删除 {len(ids)} 条重复预警（含 {len(events)} 条流转记录）")
        print(f"数据库备份：{backup}")
        print(f"删除明细：{archive_path}")
        return 0
    finally:
        conn.close()


if __name__ == "__main__":
    raise SystemExit(main())
