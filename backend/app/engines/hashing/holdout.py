"""训练留出集（holdout）：按 record_id 确定性地划出一部分记录不参与训练。

为什么需要
----------
评测用「语料记录当查询」。训练抽样上限调大之后，查询记录本身会进入训练集 ——
图像特征有 1280 维，而每个时间窗只有约 981 条记录，岭回归可以直接把训练样本
拟合到各自的目标码上，此时再拿这些样本当查询，指标会被高估。

做法
----
HASHING_HOLDOUT_RATIO = 0.2 时，按 record_id 的稳定哈希划出约 20% 的记录：
它们照常入库、可被检索，只是不进入任何训练（全局模型与各时间窗模型都不用）。
评测时只在这些留出记录上抽样，得到的就是严格的样本外指标。

划分只依赖 record_id，与抽样顺序、随机种子无关，所以不同配置之间可以配对比较。
"""
from __future__ import annotations

import hashlib
from typing import Iterable, List


def holdout_ratio() -> float:
    try:
        from app.config import settings
        return float(getattr(settings, "HASHING_HOLDOUT_RATIO", 0.0) or 0.0)
    except Exception:
        return 0.0


def is_holdout(record_id: str, ratio: float | None = None) -> bool:
    """该记录是否属于留出集。ratio<=0 时恒为 False。"""
    r = holdout_ratio() if ratio is None else float(ratio or 0.0)
    if r <= 0 or not record_id:
        return False
    r = min(1.0, r)
    h = int(hashlib.md5(str(record_id).encode("utf-8")).hexdigest()[:8], 16) % 1000
    return h < int(round(r * 1000))


def training_pool(record_ids: Iterable[str], ratio: float | None = None) -> List[str]:
    """从全部记录 id 里去掉留出记录，得到可用于训练的记录。"""
    return [rid for rid in record_ids if not is_holdout(rid, ratio)]
