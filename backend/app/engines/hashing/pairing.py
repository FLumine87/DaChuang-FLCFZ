"""同源关系建模：把「哪些模态视图彼此同源」变成可计算的结构。

为什么需要它
------------
主引擎是**一个共享码空间**（文/音/图三模态一起投影）。但各数据集的
「同源程度」差别极大：

    EATD      文 ↔ 音   同源（同一受试者同一句作答）   文 ↔ 图   异源
    CSEMOTIONS 文 ↔ 音   同源                          文 ↔ 图   异源
    AVDD-TCMI 音 ↔ 图   同源（同一人的面诊）           文 ↔ 音   异源
    FER2013   图 ↔ 任何  异源（表情图与文本/语音无对应）

若把 FER2013 的表情图和 EATD 的自述音频丢进同一个码空间、用同一份
主题 Jaccard 监督，图像视图就变成「凑数的第三模态」——它没有任何真同源
伙伴，只能被主题标签牵着走。这正是图搜文在主引擎里只有 0.26 的原因。

统一的做法不是「再开一个引擎」（那就还是两个引擎），而是
**一个码空间 + 一份按同源关系分组的监督矩阵**：

    S[i][j] = λ_strong × 1                      i 与 j 同源
            = λ_weak × Jaccard(tags_i, tags_j)   否则

同源对被强行拉到一起，异源对只给弱的主题约束。这样：
  · 只有一个码空间、一个索引、一套检索接口（统一）
  · 弱配对的图像不再污染真同源的对（T1 在有同源数据的模态对间可学）
  · λ 从「一个全局标量」变成「按关系类型的两档」

对齐到队长的方案 2（两两桥接 + 单模态）：桥接是**空间级**的隔离，
这里是**监督级**的分组 —— 后者保留了单一码空间的全局可检索性，
而前者靠牺牲全局性换来了单对的精度。
"""
from __future__ import annotations

from typing import Dict, Iterable, List, Optional, Sequence, Tuple

try:
    import numpy as np
    _NP = True
except Exception:                                   # pragma: no cover
    np = None
    _NP = False

# 分块大小：Jaccard 矩阵乘法的临时矩阵是 BLOCK × n，
# BLOCK=1024 时 n=1.4 万约 57 MB，峰值内存可控。
_JACCARD_BLOCK = 1024

# 同源关系的强度档位
LAMBDA_STRONG = 1.0    # 同源：视图来自同一次采集/同一个人/同一句话
# 异源对：不要额外缩放 —— CMFH 内部已经有一个 lambda_s 乘在 S 上，
# 这里再乘一次会让监督整体弱 40%（实测文搜文 0.6145 → 0.2974）。
LAMBDA_WEAK = 1.0

# 语料 records.pairing_type → 同源模态对。
# 队长的语料 schema 已有这个字段（EATD/CSEMOTIONS = same_source_text_audio，
# FER2013 = weak_cross_dataset / image_only），直接复用，不必新增列。
PAIRING_TYPE_PAIRS = {
    "same_source_text_audio": ("text", "audio"),
    "same_source_audio_text": ("audio", "text"),
    "same_source_audio_image": ("audio", "image"),
    "same_source_image_audio": ("image", "audio"),
    "same_source_text_image": ("text", "image"),
    "same_source_image_text": ("image", "text"),
    "same_source_text_audio_image": ("text", "audio"),
}


def pairs_from_pairing_type(pairing_type: str) -> List[Tuple[str, str]]:
    """从 pairing_type 推出同源模态对；不是同源类型则返回空。"""
    if not pairing_type:
        return []
    key = str(pairing_type).strip().lower()
    pair = PAIRING_TYPE_PAIRS.get(key)
    return [pair] if pair else []


class PairingRegistry:
    """记录「哪些记录的哪些模态视图彼此同源」。

    数据集适配器在构建记录时声明自己的同源模态对，例如：

        AVDD-TCMI 适配器：
            reg.declare(record_id, "audio", "image")

        EATD 适配器：
            reg.declare(record_id, "text", "audio")

    没有声明关系的视图对一律视为异源（走弱监督）。
    """

    def __init__(self) -> None:
        # (record_id, modality_a, modality_b) -> True，同源对无序存储
        self._pairs: set = set()
        # record_id -> {modality: True}，该记录有哪些视图
        self._views: Dict[str, set] = {}

    # ------------------------------------------------------------------
    def declare(self, record_id: str, modality_a: str, modality_b: str) -> None:
        """声明某条记录的两个模态视图同源。"""
        if not record_id or modality_a == modality_b:
            return
        key = (record_id,) + tuple(sorted((modality_a, modality_b)))
        self._pairs.add(key)
        self._views.setdefault(record_id, set()).update((modality_a, modality_b))

    def add_view(self, record_id: str, modality: str) -> None:
        """登记某条记录有该模态的视图（不建立同源关系）。"""
        if record_id and modality:
            self._views.setdefault(record_id, set()).add(modality)

    # ------------------------------------------------------------------
    def is_same_source(self, record_id_a: str, modality_a: str,
                       record_id_b: str, modality_b: str) -> bool:
        """两个（记录, 模态）视图是否同源。"""
        if record_id_a != record_id_b:
            return False
        key = (record_id_a,) + tuple(sorted((modality_a, modality_b)))
        return key in self._pairs

    def source_pairs(self, record_id: str) -> List[Tuple[str, str]]:
        """某条记录的所有同源模态对。"""
        out = []
        for rec, a, b in self._pairs:
            if rec == record_id:
                out.append((a, b))
        return out

    def stats(self) -> Dict:
        """统计信息，用于诊断与报告。"""
        by_type: Dict[str, int] = {}
        for rec, a, b in self._pairs:
            key = f"{a}<->{b}"
            by_type[key] = by_type.get(key, 0) + 1
        return {
            "同源对总数": len(self._pairs),
            "按模态对": dict(sorted(by_type.items(), key=lambda x: -x[1])),
            "涉及记录数": len(self._views),
        }

    def __len__(self) -> int:
        return len(self._pairs)


# ----------------------------------------------------------------------
def _jaccard_matrix_numpy(tags: Sequence[Sequence[str]], n: int,
                          lambda_weak: float):
    """用指示矩阵乘法算全量 Jaccard 相似度矩阵（分块，控峰值内存）。

    与逐对调用 Jaccard 的定义完全等价：
        |Ti ∩ Tj| = (T·Tᵀ)[i][j]      T 为「标签→列」0/1 指示矩阵
        |Ti ∪ Tj| = |Ti| + |Tj| − |Ti ∩ Tj|

    返回 n×n 的 float64 矩阵。
    """
    vocab: Dict[str, int] = {}
    row_idx: List[int] = []
    col_idx: List[int] = []
    for i, t in enumerate(tags):
        for x in set(t or []):
            j = vocab.setdefault(x, len(vocab))
            row_idx.append(i)
            col_idx.append(j)
    width = max(1, len(vocab))
    T = np.zeros((n, width), dtype=np.float32)
    if row_idx:
        T[np.asarray(row_idx, dtype=np.int64),
          np.asarray(col_idx, dtype=np.int64)] = 1.0
    sizes = T.sum(axis=1).astype(np.float64)

    S = np.zeros((n, n), dtype=np.float64)
    for start in range(0, n, _JACCARD_BLOCK):
        stop = min(n, start + _JACCARD_BLOCK)
        inter = T[start:stop] @ T.T                      # (stop-start) × n
        union = (sizes[start:stop, None] + sizes[None, :]) - inter
        with np.errstate(divide="ignore", invalid="ignore"):
            jacc = np.where(union > 0, inter / np.where(union > 0, union, 1.0), 0.0)
        S[start:stop] = lambda_weak * jacc
    return S


def build_supervision(
    records: Sequence[Dict],
    units: Sequence[Dict],
    registry: PairingRegistry,
    lambda_strong: float = LAMBDA_STRONG,
    lambda_weak: float = LAMBDA_WEAK,
    base_similarity: Optional[callable] = None,
) -> List[List[float]]:
    """构造分组监督矩阵 S。

    records : [{record_id, themes}]，顺序即矩阵行序
    units   : [{record_id, modality}]，用于定位每个视图的行列
    registry: 同源关系登记
    base_similarity : (tags_i, tags_j) -> float，缺省用 Jaccard

    返回 n×n 的对称矩阵，行列顺序与 records 一致。
    """
    n = len(records)
    idx: Dict[str, int] = {}
    for i, r in enumerate(records):
        rid = r.get("record_id")
        if rid is not None and rid not in idx:
            idx[rid] = i

    # 每个视图 → 它在 records 里的下标
    view_at: Dict[Tuple[str, str], int] = {}
    for u in units:
        rid = u.get("record_id")
        mod = u.get("modality")
        if rid in idx and mod:
            view_at[(rid, mod)] = idx[rid]

    # 字段名兼容：训练记录里是 tags，语料记录里是 themes
    tags = [(r.get("themes") or r.get("tags") or []) for r in records]

    # ★ 默认 Jaccard 走 numpy 快路径。
    #   原实现是 n²/2 次 Python 层 base_similarity 调用（n=14063 时约 9900 万次），
    #   单次调用虽便宜但 Python 开销主导，十几分钟起步。
    #   改用「标签→列」的指示矩阵做一次矩阵乘法求交集：
    #       |Ti ∩ Tj| = (T·Tᵀ)[i][j]
    #       |Ti ∪ Tj| = |Ti| + |Tj| − |Ti ∩ Tj|
    #   Jaccard 定义完全等价；交集是整数计数（float32 在 1.4 万行下精确）。
    #   分块计算以控制峰值内存（BLOCK × n 的临时矩阵）。
    if base_similarity is None and _NP:
        S = _jaccard_matrix_numpy(tags, n, lambda_weak)
    else:
        if base_similarity is None:
            def base_similarity(tags_a, tags_b):
                a, b = set(tags_a or []), set(tags_b or [])
                union = a | b
                return len(a & b) / len(union) if union else 0.0
        S = [[0.0] * n for _ in range(n)]
        for i in range(n):
            ti = tags[i]
            row = S[i]
            for j in range(i + 1, n):
                v = lambda_weak * float(base_similarity(ti, tags[j]))
                row[j] = v
                S[j][i] = v

    # 对角线恒为 1
    if _NP and isinstance(S, np.ndarray):
        np.fill_diagonal(S, 1.0)
    else:
        for i in range(n):
            S[i][i] = 1.0

    # 2) 同源对：提升到 λ_strong
    for (rid, a, b) in registry._pairs:
        ia = view_at.get((rid, a))
        ib = view_at.get((rid, b))
        if ia is None or ib is None:
            continue
        S[ia][ib] = lambda_strong
        S[ib][ia] = lambda_strong

    return S


def pairing_report(records: Sequence[Dict], units: Sequence[Dict],
                   registry: PairingRegistry) -> Dict:
    """生成一份人可读的配对结构报告（写进评测产物，便于追溯）。"""
    stats = registry.stats()
    by_ds: Dict[str, Dict] = {}
    ds_of = {r.get("record_id"): (r.get("dataset") or "?") for r in records}
    for (rid, a, b) in registry._pairs:
        d = ds_of.get(rid, "?")
        slot = by_ds.setdefault(d, {"同源对": 0, "模态对": {}})
        slot["同源对"] += 1
        k = f"{a}<->{b}"
        slot["模态对"][k] = slot["模态对"].get(k, 0) + 1
    return {
        "总体": stats,
        "按数据集": {k: {"同源对": v["同源对"],
                          "模态对": dict(sorted(v["模态对"].items(),
                                              key=lambda x: -x[1]))}
                     for k, v in sorted(by_ds.items())},
    }
