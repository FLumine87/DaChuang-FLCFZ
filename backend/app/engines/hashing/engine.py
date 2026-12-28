"""动态跨模态哈希检索引擎（真实实现）。

对接 HashingEngineInterface，整合三个部分：

  * features          : 文本特征（TF 哈希桶 ⊕ 主题语义桥）
  * real_features     : 真实图像 / 语音特征（48×48 面部图像描述子、MFCC+韵律）
  * cmfh              : 在线监督集体矩阵分解跨模态哈希（共享二值码 + 各模态投影）
  * multi_table_index : 时间窗 × 位带 的多哈希表索引（可证明召回 + 表质量评估）

核心设计（与旧版相比的四处关键修正）
------------------------------------
1. **单元级索引**：索引对象是「某条记录在某个模态下的视图」，而不是整条记录。
   一条记录 = 一个文本自述单元 + 一个图像单元 + 一个语音单元，三者共享同一二值码。
   因此用文本查询可以直接命中该记录的图像/语音单元（即真正的跨模态检索）。

2. **真实模态特征**：图像走 `real_features.image_feature`（强度分块 ⊕ HOG，192 维），
   语音走 `real_features.audio_feature`（MFCC ⊕ 韵律，64 维），
   文本走 `features.semantic_feature`（bge 512 维 ⊕ 主题 19 维 = 531 维；
   可用 HASHING_TEXT_BACKEND=tf 切回 256 桶 ⊕ 主题的 275 维实现）。
   三个模态维度不同，各自由 CMFH 学一个投影矩阵 W_m。
   旧实现里图像/语音特征是由文本派生的占位，所谓"跨模态"其实是自证。

3. **配对训练**：三个模态视图按记录行对齐组成 X_text / X_image / X_audio，
   共同重建同一码矩阵 B —— 跨模态对齐来自共享的 B 与重构项，
   语义监督 S 来自记录级主题 Jaccard（含风险类别主题）。

4. **查询只走本模态编码器**：文本查询只用 W_text，图像查询只用 W_image，
   再与所有模态的码比汉明距离 / 非对称距离。跨模态是靠训练学出来的，不是造出来的。

数据来源优先级（`_corpus_paths` 依次尝试）：
    real_corpus.db（真实数据集语料）→ corpus.db（合成语料）
    → 主库业务表 → retrieval_seed.db → demo_data 兜底

状态（模型 W + 单元码 + 元数据）持久化为本地 JSON，重启后直接复用；
新数据走 index_case 增量插入，无需全量重训。
"""
from array import array
from functools import lru_cache
import datetime
import json
import logging
import math
import os
import random
import threading
import time
from typing import Any, Dict, List, Optional, Tuple

from app.engines.hashing import real_features as RF
from app.engines.hashing.cmfh import OnlineSupervisedCMFH
from app.engines.hashing.demo_data import build_demo_dataset
from app.engines.hashing.interface import HashingEngineInterface
from app.engines.hashing.multi_table_index import MultiTableHashIndex
from app.engines.hashing.store import HashingStore
from app.engines.hashing.pairing import build_supervision
from app.engines.hashing.window_models import WindowModelBank
from app.engines.hashing.label_provenance import reference_labels
from app.engines.hashing import features as F

try:
    from app.config import settings
except Exception:  # 依赖未安装时（如独立跑算法脚本）使用兜底默认
    class _DefaultSettings:
        HASHING_CODE_LENGTH = 64
        HASHING_LAMBDA_S = 0.6
        HASHING_BAND_BITS = 8
        HASHING_TABLE_RHO_MIN = 0.10
        HASHING_TABLE_SIGMA_MIN = 0.02
        HASHING_WINDOW_DAYS = 30
        HASHING_EPOCH = "2025-01-01"
        HASHING_DATA_DIR = "./data/hashing"
        HASHING_CORPUS_DB = "./data/hashing/real_corpus.db"
        HASHING_FALLBACK_CORPUS_DB = "./data/hashing/corpus.db"
        HASHING_USE_CORPUS = True
        HASHING_TRAIN_MAX = 300
        HASHING_BALANCE_MODALITIES = True
        RETRIEVAL_SEED_DB = "./data/retrieval_seed.db"
    settings = _DefaultSettings()

# 状态文件版本：结构不兼容时自动重建（旧版本文件不会被误用）
# v4：单元新增 media_path / media_kind / dataset，且图像/语音改用真实特征
# v5：状态新增 corpus_meta（数据集来源标注需重启后仍可展示）
# v6：单元新增 media_meta（图像/语音命中展示真实文件名与数据集自带标注）
# v7：按审核状态重训，并使用正确的特征通道重新编码旧索引。
STATE_VERSION = 7
TRAIN_MODALITIES = ("text", "image", "audio")
logger = logging.getLogger(__name__)
# 微调 MobileNetV2 的表情特征维度（models/mobilenetv2-fer.onnx 的输出）
_CNN_IMAGE_DIM = 1280
MODALITY_LABEL = {"text": "文本", "image": "图像", "audio": "语音"}
# 媒体缩略图缓存上限（条）；超出后整体清空，避免长期运行内存膨胀
_MEDIA_CACHE_MAX = 600


def _date_iso(v) -> str:
    """日期兼容：sqlite3 返回 'YYYY-MM-DD HH:MM:SS' 字符串，ORM 可能返回 datetime。"""
    if not v:
        return ""
    if hasattr(v, "isoformat"):
        return v.isoformat()[:10]
    return str(v)[:10]


def _jaccard(a, b) -> float:
    sa, sb = set(a or []), set(b or [])
    u = sa | sb
    return (len(sa & sb) / len(u)) if u else 0.0


def _bits_to_hex(bits) -> str:
    """二值码 -> 十六进制串（64 位 -> 16 个 hex 字符），便于前端展示。"""
    if not bits:
        return ""
    s = "".join("1" if b else "0" for b in bits)
    width = (len(s) + 3) // 4
    return format(int(s, 2), "0{}x".format(width))


def _loads(raw, default=None):
    try:
        return json.loads(raw) if raw else (default if default is not None else [])
    except Exception:
        return default if default is not None else []



def _deterministic_pick(items, cap):
    """确定性取样：按原顺序均匀间隔取 cap 个。

    ★ 为什么不用 random.sample：
      训练时随机抽子集会让「换一个随机种子」变成「换一个实验条件」，
      同一份语料同一套代码能差 6 个点（σ≈0.016），任何配置对比都被噪声淹没。
      实测已排除其他猜测：评测查询集是固定的；把每窗训练上限从 150 提到 500
      后 σ 反而更大；engine 里除 random.sample 外没有 np.random 初始化。

    ★ 为什么不用「取前 cap 个」：
      语料按数据集聚在一起，取前 N 条会偏向排在前面的数据集。
      均匀间隔取样跨整个列表分布，确定性且有代表性。
    """
    n = len(items)
    if cap is None or cap >= n or cap <= 0:
        return list(items)
    step = n / float(cap)
    return [items[int(i * step)] for i in range(cap)]


def _train_pick(items, cap):
    """按配置选择抽样方式：默认确定性；HASHING_TRAIN_SAMPLING=random 时用旧的随机抽样。"""
    try:
        from app.config import settings
        mode = str(getattr(settings, "HASHING_TRAIN_SAMPLING", "deterministic")).lower()
    except Exception:
        mode = "deterministic"
    if mode == "random":
        return random.sample(items, min(cap, len(items)))
    return _deterministic_pick(items, cap)


class DynamicCrossModalHashingEngine(HashingEngineInterface):
    def __init__(self):
        self._initialized = False
        self.code_length = int(getattr(settings, "HASHING_CODE_LENGTH", 64))
        self.model = OnlineSupervisedCMFH(
            code_length=self.code_length, lambda_s=settings.HASHING_LAMBDA_S
        )
        self.window_bank = WindowModelBank(
            code_length=self.code_length,
            lambda_s=float(getattr(settings, "HASHING_LAMBDA_S", 0.6)),
            tau_days=int(getattr(settings, "HASHING_DECAY_TAU_DAYS", 365)),
        )
        self._window_trained: Dict[int, int] = {}
        self.index = self._new_index()
        self.records: Dict[str, Dict] = {}   # record_id -> {tags, alert_level, date, window, views}
        self.units: Dict[str, Dict] = {}     # unit_id -> {record_id, modality, excerpt, tags, code, ...}
        # 通道统计：channel -> {dim: 特征维度, count: 训练样本数}
        # 通道化后 W 的键是 modality@dataset；查询侧与运行时数据靠它按维度挑通道。
        self._channel_stats: Dict[str, Dict] = {}
        self.state_path = os.path.join(settings.HASHING_DATA_DIR, "hashing_state.json")
        self.index_db_path = os.path.join(settings.HASHING_DATA_DIR, "index.db")
        self._store = HashingStore(self.index_db_path)
        self._train_cap = int(getattr(settings, "HASHING_TRAIN_MAX", 300))
        self._source = ""          # corpus-real | corpus | db | seedfile | demo | store
        self._source_count = 0
        self._seeded_from_db = False
        self._corpus_path = ""     # 当前生效的语料库路径
        self._corpus_meta: Dict[str, str] = {}
        self._media_cache: Dict[str, Optional[str]] = {}
        self._feat_cache: Dict[Tuple, List[float]] = {}
        self._seed_vectors = None
        self._scope_epoch = 0      # 可见性缓存版本，审核变更时递增
        self._visible_cache: Dict[Tuple, set] = {}
        self._weight_cache: Tuple[float, Dict[int, float]] = (0.0, {})
        self._train_lock = threading.RLock()
        self._retrain_thread: Optional[threading.Thread] = None
        self.last_search_info: Dict = {}

    def _new_index(self) -> MultiTableHashIndex:
        return MultiTableHashIndex(
            code_length=self.code_length,
            band_bits=int(getattr(settings, "HASHING_BAND_BITS", 8)),
            probe_bits=int(getattr(settings, "HASHING_PROBE_BITS", 2)),
            rho_min=float(getattr(settings, "HASHING_TABLE_RHO_MIN", 0.10)),
            sigma_min=float(getattr(settings, "HASHING_TABLE_SIGMA_MIN", 0.02)),
            epoch=str(getattr(settings, "HASHING_EPOCH", "2025-08-01")),
            window_days=int(getattr(settings, "HASHING_WINDOW_DAYS", 122)),
        )

    # ------------------------- 生命周期 -------------------------

    async def _ensure_initialized(self):
        """惰性初始化（并发安全）：首次使用前自动训练 / 加载，避免每次请求重训。"""
        # HTTP requests run on different event loops. initialize() rechecks
        # the state under the same cross-thread lock as synchronous writers.
        if not self._initialized:
            await self.initialize()

    async def initialize(self) -> None:
        with self._train_lock:
            if not self._initialized:
                self._do_initialize()

    def _do_initialize(self):
        """加载索引：SQLite 索引库优先，其次迁移旧状态文件，最后按来源冷启动。

        与旧版的关键差别：索引库一旦有数据就以其为准，不再因为语料库条数变化
        而整体重建——否则每次语料更新都会把运行时新增数据冲掉。
        """
        self._store.init_schema()

        loaded = self._load_from_store()
        if not loaded and os.path.exists(self.state_path) and not self._store.meta_get("migrated_from"):
            try:
                migrated = self._store.migrate_state_file(self.state_path)
                if migrated:
                    loaded = self._load_from_store()
            except Exception:
                loaded = False

        if not loaded:
            try:
                self._rebuild()
            except Exception:
                self._rebuild_demo()
                self._persist_all()

        # 模型参数与索引分开存：索引在 SQLite，投影矩阵在 state.json
        repaired = self._restore_runtime_media()
        if not self._load_model():
            # 投影矩阵缺失或与特征维度不匹配 → 用库内数据重训，而不是清库重播
            self._retrain_in_place()
        elif self.index.K != self.code_length or repaired or self._store.meta_get("reencode_pending") == "1":
            self._reencode_units()
            self._store.meta_set("reencode_pending", "0")

        for uid in repaired:
            meta = self.units[uid]
            self._sync_unit_to_bridges(uid, meta, self._unit_features(meta), meta["modality"])

        self._initialized = True

    def _load_from_store(self) -> bool:
        """把 SQLite 中的单元与记录载入内存索引。"""
        try:
            units = self._store.load_units()
        except Exception:
            return False
        if not units:
            return False
        self.units = units
        self.records = self._store.load_records()
        self.index = self._new_index()
        fixed: List[str] = []
        for uid, meta in units.items():
            # 运行时数据的窗口每次按当前口径重算：旧版本用 122 天 / 2025-08-01 起算，
            # 会把 2026 年的新数据算进 2025 年 4 月的窗口，与历史数据混表。
            if (meta.get("source") or "") == "runtime":
                expect = self.index.window_of(meta.get("date"))
                if expect != meta.get("window"):
                    meta["window"] = expect
                    rec = self.records.get(meta.get("record_id") or "")
                    if rec is not None:
                        rec["window"] = expect
                    fixed.append(uid)
            if len(meta.get("code") or []) == self.code_length:
                self.index.insert(uid, meta["code"], meta, window=meta.get("window"))
        if fixed:
            try:
                self._store.meta_set("reencode_pending", "1")
                self._store.upsert_units({u: self.units[u] for u in fixed})
                self._store.upsert_records({self.units[u].get("record_id"):
                                            self.records[self.units[u].get("record_id")]
                                            for u in fixed
                                            if self.units[u].get("record_id") in self.records})
            except Exception:
                pass
        self._source = self._store.meta_get("source") or "store"
        self._source_count = int(self._store.meta_get("source_count") or len(units))
        raw_meta = self._store.meta_get("corpus_meta")
        if raw_meta:
            try:
                self._corpus_meta = json.loads(raw_meta)
            except Exception:
                self._corpus_meta = {}
        self._scope_epoch += 1
        return True

    def _restore_runtime_media(self) -> List[str]:
        """Repair older supplement entries whose upload path was dropped on insert."""
        from app.db import database as db
        from app.handlers.upload import resolve_index_media

        repaired = []
        for uid, meta in self.units.items():
            prefix, _, number = uid.partition("-")
            if (prefix != "sup" or not number.isdigit() or meta.get("media_path")
                    or meta.get("modality") not in ("audio", "image")):
                continue
            try:
                row = db.query_one(
                    "SELECT url FROM screening_supplements WHERE id=? AND user_id=? AND kind=?",
                    (int(number), meta.get("user_id"), meta["modality"]),
                )
                path = resolve_index_media(row["url"] or "", meta.get("user_id"), meta["modality"]) if row else None
                if path:
                    updated = {**meta, "media_path": path, "media_kind": meta["modality"]}
                    self._store.meta_set("reencode_pending", "1")
                    self._store.upsert_unit(uid, updated)
                    self.units[uid] = updated
                    repaired.append(uid)
            except Exception:
                logger.warning("无法补齐已保存采集的媒体索引", exc_info=True)
        return repaired

    def _allowed_ids(self, viewer: Optional[Dict]) -> Optional[set]:
        """按调用者身份算出可见单元集合。

        admin      全部（含待审与已拒，用于审核与排障）
        user       公共池 + 本人数据（本人数据无论审核状态都可自查）
        viewer 为 None 或 "all" 时不过滤，供内部评测与离线脚本使用。
        """
        if viewer is None or viewer == "all":
            return None
        role = (viewer or {}).get("role") or "user"
        uid = (viewer or {}).get("user_id")
        key = (role, uid, self._scope_epoch)
        cached = self._visible_cache.get(key)
        if cached is not None:
            return cached
        if role == "admin":
            ids = set(self.units.keys())
        else:
            ids = set()
            for unit_id, meta in self.units.items():
                scope = meta.get("scope") or "public"
                if scope == "public" or (uid is not None and meta.get("user_id") == uid):
                    ids.add(unit_id)
        # 只保留最新一份，避免长时间运行缓存膨胀
        self._visible_cache = {key: ids}
        return ids

    def _persist_all(self) -> None:
        """整库落盘（冷启动播种 / 重建后调用）。"""
        try:
            self._store.upsert_units(self.units)
            self._store.upsert_records(self.records)
            self._store.meta_set("source", self._source)
            self._store.meta_set("source_count", str(self._source_count))
            self._store.meta_set("corpus_meta", json.dumps(self._corpus_meta, ensure_ascii=False))
            self._store.meta_set("window_epoch", str(getattr(settings, "HASHING_EPOCH", "")))
            self._store.meta_set("window_days", str(getattr(settings, "HASHING_WINDOW_DAYS", "")))
        except Exception:
            pass

    async def health_check(self) -> bool:
        return self._initialized

    # ------------------------- 来源判定与播种 -------------------------

    def _corpus_paths(self) -> List[str]:
        """按优先级返回候选语料库路径。

        real_corpus.db 由 scripts/build_real_corpus.py 依据真实数据集生成
        （仓库外数据，本地构建，不入库）；corpus.db 是随仓库发布的合成语料。
        真实语料存在时优先使用，缺失时自动退回合成语料，保证开箱可用。
        """
        cands = [getattr(settings, "HASHING_CORPUS_DB", ""),
                 getattr(settings, "HASHING_FALLBACK_CORPUS_DB", "")]
        out, seen = [], set()
        for p in cands:
            if not p:
                continue
            ap = os.path.abspath(p)
            if ap not in seen:
                seen.add(ap)
                out.append(ap)
        return out

    def _rebuild(self):
        """按来源优先级重建索引：真实语料 -> 合成语料 -> 主库 -> 种子库 -> 演示集。"""
        self.model = OnlineSupervisedCMFH(
            code_length=self.code_length, lambda_s=settings.HASHING_LAMBDA_S
        )
        self.index = self._new_index()
        self.records = {}
        self.units = {}
        self._seeded_from_db = False
        self._media_cache = {}

        if getattr(settings, "HASHING_USE_CORPUS", True):
            for corpus in self._corpus_paths():
                if not os.path.exists(corpus):
                    continue
                if self._seed_from_corpus(corpus):
                    self._corpus_path = corpus
                    self._source = ("corpus-real"
                                    if self._corpus_meta.get("kind") == "real" else "corpus")
                    self._source_count = self._count_corpus_units()
                    self._persist_all()
                    self._save_state()
                    return

        rows = self._collect_db_rows()
        if rows and self._seed_from_rows(rows):
            self._source = "db"
            self._source_count = self._count_db_rows()
            self._seeded_from_db = True
            self._persist_all()
            self._save_state()
            return

        seed_db = getattr(settings, "RETRIEVAL_SEED_DB", "")
        if seed_db and os.path.exists(seed_db):
            rows = self._collect_rows_from_file(seed_db)
            if rows and self._seed_from_rows(rows):
                self._source = "seedfile"
                self._source_count = len(rows)
                self._seeded_from_db = True
                self._persist_all()
                self._save_state()
                return

        self._rebuild_demo()
        self._persist_all()
        self._save_state()

    def _rebuild_demo(self):
        self.model = OnlineSupervisedCMFH(
            code_length=self.code_length, lambda_s=settings.HASHING_LAMBDA_S
        )
        self.index = self._new_index()
        self.records = {}
        self.units = {}
        self._corpus_path = ""
        self._corpus_meta = {}
        ds = build_demo_dataset()
        cases = ds["cases"]
        # CMFH 的特征分解要求样本数不少于码长，演示集只有 24 条。
        # 样本不足时按样本数缩短码长，否则 symmetric_eig_largest 会越界。
        if len(cases) < self.code_length:
            self.code_length = max(8, len(cases))
            self.model = OnlineSupervisedCMFH(
                code_length=self.code_length, lambda_s=settings.HASHING_LAMBDA_S)
            self.window_bank = WindowModelBank(
                code_length=self.code_length,
                lambda_s=float(getattr(settings, "HASHING_LAMBDA_S", 0.6)),
                tau_days=int(getattr(settings, "HASHING_DECAY_TAU_DAYS", 365)),
            )
            self.index = self._new_index()
        self._train([{"record_id": c["id"], "views": {"text": c["summary"]},
                      "tags": c.get("tags") or []} for c in cases])
        for c in cases:
            self._add_unit(c["id"], {
                "record_id": c["id"], "modality": "text",
                "tags": c.get("tags") or [],
                "alert_level": c.get("alert_level", "green"), "date": c.get("date", ""),
                "content": c["summary"],
            })
        self._source = "demo"
        self._source_count = 0

    def _source_grew(self) -> bool:
        """判断数据源在停机期间是否增长（增长则重建）。"""
        if self._source in ("corpus", "corpus-real"):
            return self._count_corpus_units() > self._source_count
        if self._source in ("db", "seedfile"):
            return self._count_db_rows() > self._source_count
        return False

    def _count_corpus_units(self) -> int:
        path = self._corpus_path or next(
            (p for p in self._corpus_paths() if os.path.exists(p)), "")
        if not path or not os.path.exists(path):
            return 0
        try:
            import sqlite3
            conn = sqlite3.connect(path)
            try:
                return conn.execute("SELECT COUNT(*) FROM units").fetchone()[0]
            finally:
                conn.close()
        except Exception:
            return 0

    def _count_db_rows(self) -> int:
        """统计四张业务表的总行数，用于判断是否需要重新播种。"""
        try:
            from app.db import database as db
            total = 0
            for table in ("screenings", "cases", "alerts", "media_files"):
                row = db.query_one(f"SELECT COUNT(*) AS c FROM {table}")
                total += row["c"] if row else 0
            return total
        except Exception:
            return 0

    # ------------------------- 特征 -------------------------

    def _feature_of(self, modality: str, text: str, media_path: Optional[str] = None) -> Dict[str, List[float]]:
        """按模态取特征，返回 {modality: vector}。

        * 文本：TF 哈希桶 ⊕ 主题语义桥（`features.semantic_feature`）
        * 图像：`real_features.image_feature`（192 维手工描述子）
          或微调 MobileNetV2 的 1280 维 CNN 特征（`HASHING_IMAGE_FEATURE=cnn`）
        * 语音：`real_features.audio_feature`（64 维 MFCC ⊕ 韵律）

        媒体特征抽取失败（文件损坏 / 缺 Pillow / 缺模型）时退回文本编码器，
        保证编码永远能产出有效码，不会退化成全零码。
        """
        if modality == "image" and media_path:
            key = ("image", media_path)
            if key in self._feat_cache:
                return {"image": self._feat_cache[key]}
            f = None
            # CNN 特征优先：手工 192 维描述子抓不住表情细节，
            # 实测 top-10 同类率贴着随机线；CNN 特征在独立图像库上 0.501。
            if str(getattr(settings, "HASHING_IMAGE_FEATURE", "hand")).lower() == "cnn":
                f = self._cnn_image_feature(media_path)
            if not f:
                f = RF.image_feature(media_path)
            if f:
                self._remember_feature(key, f)
                return {"image": f}
        if modality == "audio" and media_path:
            key = ("audio", media_path)
            if key in self._feat_cache:
                return {"audio": self._feat_cache[key]}
            # ★ 后端必须按**库端实际通道维度**决定，不能只看 config：
            #   config 默认 mfcc(64 维)，而语料库里可能存的是 emotion2vec(768 维)
            #   → 维度不匹配 → _resolve_channels 找不到通道 → 静默退回文本编码器
            #   → 「音搜音」实际变成拿文件路径当文本查，精度掉到 0.0000
            #   （同期文搜音 0.4144 正常，正是这个错配的特征）。
            f = RF.audio_feature(media_path, self._audio_backend_for_query())
            if f:
                self._remember_feature(key, f)
                return {"audio": f}
        if self._seed_vectors is not None:
            return {"text": self._seed_vectors(text).tolist()}
        return {"text": F.semantic_feature(text)}

    def _cnn_image_feature(self, path: str) -> Optional[List[float]]:
        """微调 MobileNetV2 的 1280 维表情特征；不可用时返回 None 退回手工特征。"""
        enc = getattr(self, "_fer_encoder", None)
        if enc is None:
            try:
                from app.engines.hashing.fer_encoder import FerEncoder
                enc = FerEncoder()
            except Exception:
                enc = False
            self._fer_encoder = enc
        if not enc or not getattr(enc, "available", False):
            return None
        try:
            vec = enc.feature(path)
            if vec:
                return list(vec)
        except Exception:
            return None
        return None

    def _remember_feature(self, key, vec) -> None:
        """媒体特征缓存：训练与重编码会反复用到同一批图像/语音。

        不缓存的话，每次重训 + 重编码都要重新解码全部媒体文件，
        5000 个单元的窗口重编码会从秒级退化到分钟级。
        """
        if len(self._feat_cache) >= 8000:
            self._feat_cache.clear()
        self._feat_cache[key] = vec

    def _feature_vec(self, modality: str, text: str,
                     media_path: Optional[str] = None,
                     feature: Optional[List[float]] = None) -> List[float]:
        """取单模态特征向量（训练时按模态列对齐用）。

        feature 为索引库里存的已抽取特征：命中则直接复用，
        避免每次重训都把几千个图像/语音文件重新解码一遍。

        ★ 文本同样允许使用预存特征（原先只对 image/audio 生效）：
          MMPsy 的文本用 chinese-bert 句向量（768 维），与主语料的
          bge 531 维不在同一特征空间，必须各自独立成通道 ——
          预存特征正是「单元用哪个通道」的唯一依据
          （通道名 = 模态@特征维度，维度不同即自动分流）。
          现有语料的文本单元 feature 均为空，故不影响既有行为。

        但图像特征有「手工 192 维」与「CNN 1280 维」两种规格，语料里预抽取的
        可能是旧的 192 维 —— 若当前配置要用 CNN，直接复用会让 CNN 开关失效。
        因此图像按当前 HASHING_IMAGE_FEATURE 期望的维度校验，不匹配就重新抽取。
        """
        if feature:
            if modality == "image" and media_path and self._image_feature_dim_mismatch(feature):
                return self._feature_of(modality, text, media_path).get(modality) or list(feature)
            return list(feature)
        return list(self._feature_of(modality, text, media_path).values())[0]

    def _image_feature_dim_mismatch(self, feature: List[float]) -> bool:
        """图像特征维度与当前配置不符时返回 True（需要重新抽取）。"""
        want_cnn = (str(getattr(settings, "HASHING_IMAGE_FEATURE", "hand")).lower() == "cnn")
        n = len(feature)
        if want_cnn:
            return n != _CNN_IMAGE_DIM
        return n == _CNN_IMAGE_DIM

    def _view_text(self, view: Any) -> str:
        """视图兼容取值：新结构是 {text, path}，旧结构是纯字符串。"""
        if isinstance(view, dict):
            return view.get("text") or ""
        return view if isinstance(view, str) else str(view or "")

    def _view_path(self, view: Any) -> Optional[str]:
        return view.get("path") if isinstance(view, dict) else None

    # ------------------------- 训练 -------------------------

    def _prepare_training(self, records: List[Dict]):
        """把配对记录整理成 (feature_by_modality, similarity)，供单窗口训练复用。"""
        recs = [r for r in records if r.get("views")]
        if not recs:
            return None
        train_mods = tuple(m for m in settings.HASHING_TRAIN_MODALITIES
                           if m in TRAIN_MODALITIES) or ("text",)
        feats = {}
        # 保留单模态记录，按真实特征维度分通道。缺失视图留空。
        for i, record in enumerate(recs):
            for modality in train_mods:
                view = record["views"].get(modality)
                if not view:
                    continue
                cached = view.get("feature") if isinstance(view, dict) else None
                vec = self._feature_vec(modality, self._view_text(view), self._view_path(view), cached)
                if vec:
                    channel = self._channel_name(modality, len(vec))
                    if channel not in feats:
                        feats[channel] = [None] * len(recs)
                    feats[channel][i] = vec
        if not feats:
            return None

        # 记录每个通道的样本数与维度：查询侧/运行时数据要按特征维度挑通道
        self._channel_stats = {}
        for ch, vecs in feats.items():
            dim = next((len(v) for v in vecs if v is not None), 0)
            self._channel_stats[ch] = {
                "dim": dim,
                "count": sum(1 for v in vecs if v is not None),
            }

        # ── 监督矩阵：同源对强约束 + 其余主题弱监督 ───────────────────────
        registry = self._pairing_registry(recs)
        # units 要带 modality（用于定位「同源对两端各在哪一行」）
        _units = []
        for r in recs:
            for m in (r.get("views") or {}):
                _units.append({"record_id": r.get("record_id"), "modality": m})
        sim = build_supervision(recs, _units, registry,
                                lambda_strong=self._lambda_strong(),
                                lambda_weak=1.0)
        return feats, sim

    @staticmethod
    def _channel_name(modality: str, dim: Optional[int]) -> str:
        """通道名：modality@特征维度。

        ★ 按**特征空间**分，不按数据集分 —— 这是踩过坑的关键。

        最初按「模态×数据集」分通道（text@CSEMOTIONS / audio@EATD-Corpus…），
        结果九格从 0.3656 崩到 0.3111：文-音四格全崩，图像三格大涨。
        根因是**传递性对齐断了**：
          · 语料里三个数据集在记录索引上是**连续的块**（实测 EATD 0~971、
            CSEM 972~9291、FER 9292~13937）
          · 按数据集分通道后，各通道的 Gram 支持集**完全不相交**
          · G[i][j] 在「EATD 的 text」与「CSEM 的 audio」之间只剩 S 的主题连接，
            特征级关联消失 → 跨数据集的对齐传导断掉 → 音搜文/文搜文一起崩

        按特征空间分通道后：
          · text@531（bge）      ← EATD + CSEMOTIONS，同一特征空间 → 合并
          · audio@64（MFCC）     ← EATD + CSEMOTIONS → 合并
          · image@192（HOG）     ← FER2013 + AVDD-TCMI → 合并
          · audio@2048          ← AVDD-TCMI 的声学特征，维度不同 → 独立通道

        AVDD 的音↔图同源约束通过**共享的 image@192 通道**传导到图像侧 ——
        这正是 AVDD 的主要价值（给图像提供真同源锚点），
        而它的 2048 维声学特征只影响自己那 1230 条，不拖累主语料。
        """
        if not dim:
            return modality
        return f"{modality}@{dim}"

    def _to_primary_channel(self, feat: Dict[str, List[float]]) -> Dict[str, List[float]]:
        return self._features_for_encoder(feat, self.model)

    def _features_for_encoder(self, feat, encoder):
        """Match each vector to a projection with the same modality and dimension."""
        W = encoder.W or {}
        out = {}
        for modality, vec in feat.items():
            channel = next((c for c in self._resolve_channels(W, modality, len(vec))
                 if W[c] and len(W[c][0]) == len(vec)), None) if vec else None
            if channel:
                out[channel] = vec
        return out

    def _resolve_channels(self, W: Dict, modality: str,
                          dim: Optional[int] = None) -> List[str]:
        """为一个（模态, 特征维度）找出所有可用通道。

        通道键是 modality@dim（按特征空间划分，不是按数据集）。
        匹配顺序：
          1. 精确的 modality@dim
          2. 纯模态名（未通道化时的旧模型）
          3. 同模态任意通道（维度可能不匹配，调用方需自行校验）
        多个同维通道时按训练样本数降序 —— 样本多的那条更稳定。
        """
        if not W:
            return []
        if dim:
            exact = f"{modality}@{dim}"
            if exact in W:
                return [exact]
        if modality in W:
            return [modality]
        cands = [k for k in W if k.split("@", 1)[0] == modality]
        if not cands:
            return []
        cands.sort(key=lambda k: -(self._channel_stats.get(k) or {}).get("count", 0))
        return cands

    def _lambda_strong(self) -> float:
        """同源对的监督强度。"""
        return float(getattr(settings, "HASHING_LAMBDA_STRONG", 1.0) or 1.0)

    def _pairing_registry(self, recs: List[Dict]):
        """建立同源关系登记。

        来源有二，优先用记录显式声明的 same_source_pairs，
        否则从语料的 pairing_type 推导（队长的 schema 已有该字段：
        EATD/CSEMOTIONS = same_source_text_audio，
        FER2013 = weak_cross_dataset / image_only → 不同源）。
        """
        from .pairing import PairingRegistry, pairs_from_pairing_type
        reg = PairingRegistry()
        for r in recs:
            pairs = r.get("same_source_pairs") or []
            if not pairs:
                pairs = pairs_from_pairing_type(r.get("pairing_type") or "")
            for pair in pairs:
                if len(pair) == 2:
                    reg.declare(r.get("record_id"), pair[0], pair[1])
        return reg

    def _balance_supervision(self, records: List[Dict]) -> List[Dict]:
        """可选的监督比例采样，默认关闭。

        项目书的"有标签样本占 70%"是实验设置，描述批次构成，不是训练约束。
        默认不裁剪：无标签样本照样参与重构，模型才能见过新数据的分布。
        需要复现实验口径时把 HASHING_LABELED_RATIO 设成 0.7 再跑。
        """
        ratio = float(getattr(settings, "HASHING_LABELED_RATIO", 0) or 0)
        if ratio <= 0 or ratio >= 1:
            return records
        labeled = [r for r in records if r.get("tags")]
        unlabeled = [r for r in records if not r.get("tags")]
        if not labeled or not unlabeled:
            return records
        allowed = int(len(labeled) * (1 - ratio) / ratio)
        if len(unlabeled) <= allowed:
            return records
        keep = _train_pick(unlabeled, allowed)
        return labeled + keep

    def _train(self, records: List[Dict]) -> bool:
        """在「配对记录」上训练全局 CMFH（无窗口模型时的兜底编码器）。

        records: [{record_id, views: {modality: text | {text, path}}, tags: [...]}]
        三个模态视图按记录行对齐，共享同一码矩阵 B —— 这是跨模态对齐的来源。
        """
        prepared = self._prepare_training(self._balance_supervision(records))
        if not prepared:
            return False
        feats, sim = prepared
        self.model.fit(feats, sim)
        return True

    def _error_samples(self, window: int, records: List[Dict],
                       top_k: int = 3, threshold: float = 0.3) -> List[int]:
        """挑出映射冲突样本：近邻主题与自身明显不一致的记录。

        对应项目书 4.7.2 的"错误哈希样本校正"。增量训练时把这些样本
        重复纳入，让新表优先纠正它们，而不是只拟合新到数据。
        """
        model = (self.window_bank.get(window) or self.window_bank.nearest(window)
                 or self.model)
        if model is None or not getattr(model, "trained", False):
            return []
        codes: List[Optional[List[int]]] = []
        for r in records:
            view = r["views"].get("text")
            if not view:
                codes.append(None)
                continue
            try:
                codes.append(model.encode(self._to_primary_channel(
                    {"text": F.semantic_feature(self._view_text(view))})))
            except Exception:
                codes.append(None)
        bad: List[int] = []
        n = len(records)
        for i in range(n):
            # 无标签样本不参与判定：它没有"正确答案"，不能算映射冲突。
            # 之前的实现把 Jaccard 恒为 0 的无标签样本全部判成错误样本，
            # 等于给噪声加权（实测小窗口三条无标签记录全中）。
            if codes[i] is None or not records[i].get("tags"):
                continue
            dists = []
            for j in range(n):
                if i == j or codes[j] is None:
                    continue
                # 近邻也必须带标签，否则"主题不一致"只是没标签的假象
                if not records[j].get("tags"):
                    continue
                d = sum(1 for a, b in zip(codes[i], codes[j]) if a != b)
                dists.append((d, j))
            if not dists:
                continue
            dists.sort(key=lambda x: x[0])
            neigh = [j for _, j in dists[:top_k]]
            sim = sum(_jaccard(records[i].get("tags"), records[j].get("tags"))
                      for j in neigh) / len(neigh)
            if sim < threshold:
                bad.append(i)
        return bad

    def _train_window(self, window: int, records: List[Dict], *, balance: bool = True) -> bool:
        """为单个时间窗训练独立模型（项目书的「基于不同时间子集训练的哈希表」）。"""
        if self.window_bank.code_length != self.code_length:
            self.window_bank = WindowModelBank(
                code_length=self.code_length,
                lambda_s=float(getattr(settings, "HASHING_LAMBDA_S", 0.6)),
                tau_days=int(getattr(settings, "HASHING_DECAY_TAU_DAYS", 365)),
            )
        if len(records) < self.code_length:
            return False
        if balance:
            records = self._balance_supervision(records)
        if getattr(settings, "HASHING_ERROR_CORRECTION", True) and len(records) >= 30:
            try:
                bad = self._error_samples(window, records)
                if bad:
                    # 冲突样本重复两遍，最多占训练集的 30%，避免挤掉正常样本
                    cap = max(1, int(len(records) * 0.3))
                    extra = [records[i] for i in bad[:cap]]
                    records = list(records) + extra + extra
            except Exception:
                pass
        prepared = self._prepare_training(records)
        if not prepared:
            return False
        feats, sim = prepared
        ok = self.window_bank.fit(window, feats, sim, n_samples=len(sim))
        if ok:
            self._window_trained[window] = len(sim)
        return ok

    def _encoder_for(self, window: Optional[int]):
        """取某窗口的编码器：优先窗口模型，其次最近窗口模型，最后全局兜底。"""
        if window is not None:
            model = self.window_bank.model_for(int(window))
            if model is not None:
                return model
        return self.model

    def _unit_features(self, meta: Dict) -> Dict:
        modality = meta.get("modality") or "text"
        path = meta.get("media_path")
        content = meta.get("content") or meta.get("summary") or ""
        cached = meta.get("feature")
        if cached and modality == "text" and meta.get("source") == "corpus" and meta.get("user_id") is None:
            return {modality: cached}
        if modality in ("image", "audio") and cached:
            if modality == "image" and path and self._image_feature_dim_mismatch(cached):
                return {modality: self._feature_of(modality, content, path).get(modality) or cached}
            return {modality: cached}
        feat = self._feature_of(modality, content, path)
        if modality in feat:
            return feat
        # 只有合成语料才允许用文本代替缺失的媒体。个人上传需有真实特征。
        if meta.get("user_id") is None and not path:
            return {modality: feat["text"]} if feat.get("text") else {}
        return {}

    def _add_unit(self, unit_id: str, meta: Dict) -> None:
        """Encode an available view and keep its raw media features for retraining."""
        modality = meta.get("modality", "text")
        window = meta.get("window")
        if window is None:
            window = self.index.window_of(meta.get("date"))
        encoder = self._encoder_for(window)
        feat = self._unit_features(meta)
        projected = self._features_for_encoder(feat, encoder)
        code = list(encoder.encode(projected)) if projected else []
        if not code:
            record_id = meta.get("record_id")
            code = next((list(sibling["code"]) for uid, sibling in self.units.items()
                         if uid != unit_id and sibling.get("record_id") == record_id
                         and sibling.get("window") == window and sibling.get("code")), [])
        meta = dict(meta)
        meta["code"] = code
        if modality in ("image", "audio") and feat.get(modality):
            meta["feature"] = list(feat[modality])
        elif modality == "text" and (meta.get("source") != "corpus" or meta.get("user_id") is not None):
            meta.pop("feature", None)
        # 时间窗只算一次并写回单元：否则重启后重复推算，且 units 里 window 为空
        meta["window"] = window
        meta.setdefault("scope", "public")          # 语料与业务播种默认公共池
        meta.setdefault("source", "corpus" if self._source.startswith("corpus") else "runtime")
        self.units[unit_id] = meta
        rid = meta.get("record_id")
        if rid and rid not in self.records:
            self.records[rid] = {
                "record_id": rid, "tags": meta.get("tags") or [],
                "alert_level": meta.get("alert_level", "green"),
                "date": meta.get("date", ""), "window": meta.get("window"),
                "scope": meta.get("scope"), "source": meta.get("source"),
                "user_id": meta.get("user_id"),
            }
        elif rid and rid in self.records:
            # 同一记录的多模态视图可能带不同标签，补齐记录级字段
            rec = self.records[rid]
            if rec.get("window") is None:
                rec["window"] = meta.get("window")
            if meta.get("user_id") is not None:
                rec["user_id"] = meta.get("user_id")
            if meta.get("scope") and rec.get("scope") in (None, "", "reviewing"):
                rec["scope"] = meta.get("scope")
        self.index.remove(unit_id)
        if code:
            self.index.insert(unit_id, code, meta, window=meta.get("window"))
        # 同步到弱监督桥接：运行时新增的采集数据也要能被跨模态检索到。
        # 语料来源的单元不进桥接（桥接自己从语料构建，见 build_bridges.py）。
        self._sync_unit_to_bridges(unit_id, meta, feat, modality)

    def _sync_unit_to_bridges(self, unit_id: str, meta: Dict,
                               feat: Dict, modality: str) -> None:
        """把新增单元同步进对应的桥接通道。

        只处理非语料来源（runtime）—— 语料单元由 build_bridges.py 统一构建，
        避免重复与不一致。桥接不可用时静默跳过（桥接是可选通道）。
        """
        try:
            if (meta.get("source") or "").startswith("corpus"):
                return
            if modality not in ("text", "image", "audio"):
                return
            feature = (self._cnn_image_feature(meta.get("media_path")) if modality == "image" and meta.get("media_path") else (feat or {}).get(modality))
            if not feature:
                return
            from app.engines.hashing.bridge_manager import get_bridge_manager
            mgr = get_bridge_manager()
            # 语义侧模态（text / audio）与图像侧各成一对
            pairs = []
            if modality == "image":
                pairs = [("text", "image"), ("audio", "image")]
            elif modality in ("text", "audio"):
                pairs = [(modality, "image")]
            for pair in pairs:
                br = mgr.get(pair)
                if br is None:
                    continue
                if br.add_unit(unit_id, meta, list(feature), modality=modality):
                    from app.engines.hashing.bridge_store import BridgeStore
                    BridgeStore(mgr.data_dir, pair).upsert_units(
                        {unit_id: br.units[unit_id]})
        except Exception:
            # 桥接是可选通道，同步失败不应影响主引擎的入库
            pass

    # ------------------------- 语料播种（真实 / 合成多模态数据）-------------------------

    def _seed_from_corpus(self, path: str) -> bool:
        # Training and insertion revisit the same corpus. Keep double precision,
        # drop the entire cache on exit, and never cache user search text.
        @lru_cache(maxsize=1024)
        def vectors(text):
            return array("d", F.semantic_feature(text))

        with self._train_lock:
            self._seed_vectors = vectors
            try:
                return self._load_corpus(path)
            finally:
                self._seed_vectors = None
                vectors.cache_clear()

    def _load_corpus(self, path: str) -> bool:
        """从语料库播种索引。

        语料 schema 见 scripts/generate_retrieval_corpus.py（合成）与
        scripts/build_real_corpus.py（真实，额外含 media_path / feature / dataset）。
        两种语料共用同一段播种逻辑：真实语料多了媒体路径与离线特征，
        合成语料的图像/语音视图是文本派生文本，因此走文本特征即可。
        """
        try:
            import sqlite3
            conn = sqlite3.connect(path)
            conn.row_factory = sqlite3.Row
            try:
                rows = [dict(r) for r in conn.execute(
                    "SELECT * FROM units ORDER BY record_id, modality")]
                # 排序保证「参与配对训练的模态」先于「借用兄弟码的模态」入库：
                # 未训练的模态（如默认排除的 image）需要借用同记录已编码单元的码，
                # 若它先入库就借不到。模态优先级取自 HASHING_TRAIN_MODALITIES，
                # 其余模态排最后。同一记录内仍保持 record_id 聚集。
                _prio = {m: i for i, m in enumerate(
                    tuple(settings.HASHING_TRAIN_MODALITIES)
                    + tuple(m for m in TRAIN_MODALITIES
                            if m not in settings.HASHING_TRAIN_MODALITIES))}
                rows.sort(key=lambda r: (r.get("record_id") or "",
                                         _prio.get(r.get("modality"), 99),
                                         r.get("modality") or ""))
                meta = {}
                try:
                    meta = {r["key"]: r["value"] for r in conn.execute("SELECT * FROM meta")}
                except Exception:
                    meta = {}
            finally:
                conn.close()
        except Exception:
            return False
        if not rows:
            return False

        self._corpus_meta = meta

        by_rec: Dict[str, Dict[str, Dict]] = {}
        for u in rows:
            by_rec.setdefault(u["record_id"], {})[u["modality"]] = u
        rec_ids = sorted(by_rec.keys())

        def _train_record(rid: str) -> Optional[Dict]:
            views = {}
            for m, v in by_rec[rid].items():
                if m in TRAIN_MODALITIES:
                    views[m] = {"text": v.get("content") or "",
                                "path": v.get("media_path"),
                                "feature": _loads(v.get("feature"), None),
                                # 通道化需要知道视图来自哪个数据集：
                                # 通道名 = modality@dataset（W 的键）
                                "dataset": v.get("dataset")
                                or (_loads(v.get("meta") or {}, {}) or {}).get("dataset"),
                                # 同源关系（EATD 文↔音、AVDD 音↔图…）
                                "pairing_type": (_loads(v.get("meta") or {}, {}) or {})
                                .get("pairing_type")}
            if not views:
                return None
            any_unit = next(iter(by_rec[rid].values()))
            _pt = None
            for _v in by_rec[rid].values():
                _pt = (_loads(_v.get("meta") or {}, {}) or {}).get("pairing_type")
                if _pt:
                    break
            return {"record_id": rid, "views": views,
                    "tags": _loads(any_unit.get("themes")),
                    "dataset": any_unit.get("dataset"),
                    "pairing_type": _pt}

        # 全局兜底模型（窗口模型缺失时使用）
        # 训练池先去掉留出记录（HASHING_HOLDOUT_RATIO>0 时启用，默认 0 不留出）。
        from .holdout import training_pool
        pool_ids = training_pool(rec_ids)
        sample_ids = (pool_ids if len(pool_ids) <= self._train_cap
                      else _train_pick(pool_ids, self._train_cap))
        train_records = [r for r in (_train_record(rid) for rid in sample_ids) if r]
        if not self._train(train_records):
            return False

        # 分窗口训练：每个时间窗一套投影矩阵（窗口即模型分区）
        per_window: Dict[int, List[str]] = {}
        for rid in rec_ids:
            w = next(iter(by_rec[rid].values())).get("window")
            per_window.setdefault(int(w or 0), []).append(rid)
        cap = int(getattr(settings, "HASHING_WINDOW_TRAIN_MAX", 150))
        for w, ids in sorted(per_window.items()):
            ids = training_pool(ids)
            pick = ids if len(ids) <= cap else _train_pick(ids, cap)
            recs = [r for r in (_train_record(rid) for rid in pick) if r]
            if len(recs) >= 8:
                self._train_window(w, recs)

        for u in rows:
            content = u.get("content") or ""
            self._add_unit(u["unit_id"], {
                "record_id": u["record_id"],
                "modality": u.get("modality", "text"),
                "tags": _loads(u.get("themes")),
                "alert_level": u.get("alert_level") or "green",
                "date": (u.get("created_at") or "")[:10],
                "window": u.get("window"),
                "content": content,
                "media_path": u.get("media_path"),
                "media_kind": u.get("media_kind"),
                "feature": _loads(u.get("feature"), None),
                "media_meta": _loads(u.get("meta"), None),
                "dataset": u.get("dataset"),
                "source": "corpus",
            })
        return True

    # ------------------------- 业务表播种 -------------------------

    def _make_row(self, cid, summary, tags, alert_level, modality, date, deid_terms=None) -> Dict:
        return {
            "id": cid, "summary": summary, "tags": tags or [],
            "alert_level": alert_level, "modality": modality, "date": date,
            "deid_terms": deid_terms or [],
        }

    def _seed_from_rows(self, rows: List[Dict]) -> bool:
        public = [r for r in rows if r.get("scope", "public") == "public"]
        sample = _train_pick(public, self._train_cap)
        training = []
        for row in sample:
            modality = row.get("modality") or "text"
            feature = self._unit_features(row).get(modality)
            if feature:
                view = {"text": row.get("summary") or "", "path": row.get("media_path"),
                        "feature": feature}
                training.append({"record_id": row["id"], "views": {modality: view},
                                 "tags": row.get("tags") or []})
        if len(training) < self.code_length or not self._train(training):
            self._rebuild_demo()
        for r in rows:
            summary = r.get("summary") or ""
            self._add_unit(r["id"], {
                "record_id": r["id"], "modality": r.get("modality", "text"),
                "tags": r.get("tags") or [],
                "alert_level": r.get("alert_level", "green"),
                "date": r.get("date", ""), "content": summary,
                "deid_terms": r.get("deid_terms") or [],
                "scope": r.get("scope", "public"), "user_id": r.get("user_id"),
                "media_path": r.get("media_path"),
            })
        return True

    def _collect_db_rows(self) -> List[Dict]:
        """Seed business records with their owner and current review scope."""
        try:
            from app.db import database as db
            from app.handlers.upload import resolve_index_media
        except Exception:
            return []
        rows: List[Dict] = []
        scopes = {"approved": "public", "rejected": "rejected"}
        # 作者未授权时保留本人可检索的索引。审核列表会另查当前授权状态。
        try:
            consented = {int(r["id"]) for r in db.query(
                "SELECT id FROM users WHERE COALESCE(training_consent, 0) = 1")}
        except Exception:
            consented = set()

        def scope_for(review_status, user_id):
            if review_status == "rejected":
                return "rejected"
            if user_id is not None and int(user_id) not in consented:
                return "reviewing"
            return scopes.get(review_status, "reviewing")
        try:
            for s in db.query("SELECT * FROM screenings"):
                q = ""
                if s.get("questionnaire_id"):
                    qr = db.query_one(
                        "SELECT name FROM questionnaires WHERE id = ?", (s["questionnaire_id"],))
                    q = qr["name"] if qr else ""
                summary = f"{s.get('name') or ''}。{s.get('answers') or ''} {s.get('notes') or ''} {q}".strip()
                if len(summary) <= len(s.get("name") or "") + 1:
                    summary = f"{s.get('name')} 完成{q or '心理'}筛查，评分 {s.get('score')}。"
                row = self._make_row(
                    cid=f"scr-{s['id']}", summary=summary,
                    tags=F.extract_themes(summary),
                    alert_level=s.get("alert_level") or "green", modality="text",
                    date=_date_iso(s.get("created_at")),
                    deid_terms=[s.get("name")],
                )
                rows.append({**row, "scope": scope_for(s.get("review_status"), s.get("user_id")),
                             "user_id": s.get("user_id")})
            for c in db.query("SELECT * FROM cases"):
                summary = f"{c.get('name')}。{c.get('notes') or ''}".strip()
                tags = [t["name"] for t in db.query(
                    "SELECT t.name FROM case_tags_association a JOIN case_tag_master t ON a.tag_id = t.id "
                    "WHERE a.case_id = ?", (c["id"],))] or F.extract_themes(summary)
                row = self._make_row(
                    cid=f"case-{c['id']}", summary=summary, tags=tags,
                    alert_level=c.get("alert_level") or "green", modality="text",
                    date=_date_iso(c.get("created_at")),
                    deid_terms=[c.get("name")],
                )
                rows.append({**row, "scope": "reviewing", "user_id": c.get("user_id")})
            for item in db.query("SELECT * FROM screening_supplements"):
                kind = item.get("kind")
                if kind not in TRAIN_MODALITIES:
                    continue
                summary = item.get("text") or item.get("description") or item.get("filename") or ""
                row = self._make_row(f"sup-{item['id']}", summary, F.extract_themes(summary),
                                     "green", kind, _date_iso(item.get("created_at")))
                rows.append({**row, "scope": scope_for(item.get("review_status"), item.get("user_id")),
                             "user_id": item.get("user_id"),
                             "media_path": resolve_index_media(item.get("url") or "", item.get("user_id"), kind)})
        except Exception:
            return []
        return rows

    def _collect_rows_from_file(self, path: str) -> List[Dict]:
        """从独立的 SQLite 文件（检索种子库）读取四张检索表，复用同一套行构造逻辑。"""
        try:
            import sqlite3
            conn = sqlite3.connect(path)
            conn.row_factory = sqlite3.Row
        except Exception:
            return []
        rows: List[Dict] = []
        try:
            def all_(table):
                return [dict(r) for r in conn.execute(f"SELECT * FROM {table}")]

            for s in all_("screenings"):
                q = ""
                if s.get("questionnaire_id"):
                    r = conn.execute(
                        "SELECT name FROM questionnaires WHERE id = ?", (s["questionnaire_id"],)).fetchone()
                    q = r["name"] if r else ""
                summary = f"{s.get('name') or ''}。{s.get('answers') or ''} {s.get('notes') or ''} {q}".strip()
                if len(summary) <= len(s.get("name") or "") + 1:
                    summary = f"{s.get('name')} 完成{q or '心理'}筛查，评分 {s.get('score')}。"
                rows.append(self._make_row(
                    cid=f"scr-{s['id']}", summary=summary,
                    tags=F.extract_themes(summary),
                    alert_level=s.get("alert_level") or "green", modality="text",
                    date=_date_iso(s.get("created_at")),
                    deid_terms=[s.get("name")],
                ))
            for c in all_("cases"):
                summary = f"{c.get('name')}。{c.get('notes') or ''}".strip()
                tags = [r["name"] for r in conn.execute(
                    "SELECT t.name FROM case_tags_association a JOIN case_tag_master t ON a.tag_id = t.id "
                    "WHERE a.case_id = ?", (c["id"],)).fetchall()] or F.extract_themes(summary)
                rows.append(self._make_row(
                    cid=f"case-{c['id']}", summary=summary, tags=tags,
                    alert_level=c.get("alert_level") or "green", modality="text",
                    date=_date_iso(c.get("created_at")),
                    deid_terms=[c.get("name")],
                ))
            for a in all_("alerts"):
                summary = f"{a.get('name')}。{a.get('trigger') or ''} {a.get('description') or ''}".strip()
                rows.append(self._make_row(
                    cid=f"alt-{a['id']}", summary=summary,
                    tags=F.extract_themes(summary),
                    alert_level=a.get("level") or "green", modality="text",
                    date=_date_iso(a.get("created_at")),
                ))
            for m in all_("media_files"):
                summary = f"{m.get('description') or ''} {m.get('file_type') or ''} 资料".strip()
                modality_map = {"audio": "audio", "image": "image", "document": "text"}
                modality = modality_map.get(m.get("file_type"), m.get("file_type")) or "text"
                if modality not in ("text", "audio", "image", "multimodal"):
                    modality = "text"
                rows.append(self._make_row(
                    cid=f"media-{m['id']}", summary=summary,
                    tags=F.extract_themes(summary),
                    alert_level="green", modality=modality,
                    date=_date_iso(m.get("created_at")),
                ))
        except Exception:
            rows = []
        finally:
            conn.close()
        return rows

    # ------------------------- 接口实现 -------------------------

    def _audio_backend_for_query(self) -> str:
        """查询侧音频后端：按**库端实际存在的 audio 通道维度**决定。

        ★ 必须这样选，不能只看 config：
          语料库可能是用 emotion2vec(768 维) 刷的，而 config 默认仍是
          mfcc(64 维) → 查询抽 64 维、库端 768 维 → 维度不匹配 →
          _resolve_channels 找不到通道 → **静默退回文本编码器**，
          「音搜音」实际变成拿文件路径当文本查，精度直接掉到 0
          （实测九格里 音搜音=0.0000 而 文搜音=0.4144，就是这个错配）。
        """
        want = set()
        for k in (self.model.W or {}):
            if k.startswith("audio@"):
                try:
                    want.add(int(k.split("@")[1]))
                except ValueError:
                    pass
        cfg = str(getattr(settings, "HASHING_AUDIO_FEATURE", "mfcc")).lower()
        if not want:
            return cfg
        # 维度 → 后端
        by_dim = {64: "mfcc", 768: "emotion2vec"}
        pick = None
        for dim, backend in by_dim.items():
            if dim in want:
                if pick is None:
                    pick = backend
        if pick and pick != cfg:
            logger.warning(
                "查询侧音频后端(%s)与库端通道维度 %s 不一致，改用 %s（%d 维）"
                "——否则查询码与库码不同源，检索结果无意义。",
                cfg, sorted(want), pick, [d for d, b in by_dim.items() if b == pick][0])
        return pick or cfg

    def _extract_query_features(self, data: Any, modality: str,
                                media_path: Optional[str] = None) -> Dict[str, List[float]]:
        """查询编码：只使用查询模态自己的编码器（跨模态靠训练学出的共享码空间）。

        data        : 文本内容（也可以是媒体文件路径，兼容旧调用）
        media_path  : 媒体查询的本地文件路径（图像/语音上传后落盘的位置）
        """
        src = media_path
        text = ""
        if isinstance(data, (bytes, bytearray)):
            text = data.decode("utf-8", "ignore") or str(len(data))
        elif isinstance(data, str):
            if os.path.exists(data) and not src:
                src = data            # 旧调用：直接把文件路径当查询
            else:
                text = data
        else:
            text = str(data)

        return self._feature_of(modality, text, src)

    async def encode(self, data: Any, modality: str) -> List[int]:
        await self._ensure_initialized()
        feat = self._extract_query_features(data, modality)
        return self.model.encode(self._to_primary_channel(feat))

    def _window_weights(self) -> Dict[int, float]:
        """各时间窗表的融合权重（rho × sigma × 时效衰减）。

        评估有成本（每个窗口做近邻一致性抽样），30 秒内复用同一份结果。
        """
        now = time.time()
        if self._weight_cache and (now - self._weight_cache[0]) < 30:
            return self._weight_cache[1]
        try:
            stats = {s["window"]: s for s in self.index.evaluate_tables()}
        except Exception:
            return {}
        try:
            epoch = datetime.date.fromisoformat(str(getattr(settings, "HASHING_EPOCH", "2025-01-01")))
        except Exception:
            epoch = datetime.date(2025, 1, 1)
        days = int(getattr(settings, "HASHING_WINDOW_DAYS", 30))
        dual = bool(getattr(settings, "HASHING_DUAL_METRIC_WEIGHT", True))
        out: Dict[int, float] = {}
        for w, s in stats.items():
            rho = s.get("rho") or 0.0
            sigma = s.get("sigma") or 0.0
            if dual and not s.get("cold_start"):
                # 双指标：语义-汉明一致性（交叉熵的补） + 与全局模型的正交程度
                ce_score = min(1.0, rho / 0.4)
                redundancy = self._model_redundancy(int(w))
                quality = 0.55 * ce_score + 0.25 * (1.0 - redundancy) + 0.20 * min(1.0, sigma / 0.3)
                w_base = self.window_bank.weight_from_quality(
                    int(w), quality, epoch, days, cold_start=False)
            else:
                w_base = self.window_bank.weight(
                    int(w), rho, sigma, epoch, days,
                    cold_start=bool(s.get("cold_start")),
                )
            # 标签覆盖率折价：全无标签的窗口只保留下限权重
            floor = float(getattr(settings, "HASHING_LABEL_COVERAGE_FLOOR", 0.55))
            coverage = self._label_coverage(int(w))
            out[int(w)] = round(w_base * (floor + (1.0 - floor) * coverage), 6)
        self._weight_cache = (now, out)
        return out

    def _label_coverage(self, window: int) -> float:
        """该窗口记录中有主题标签的比例。

        无标签窗口训出来的模型只保留特征层面的相似，主题语义弱，
        融合时应按覆盖率打折，而不是和有监督的窗口同权。
        """
        total = labeled = 0
        for rec in self.records.values():
            if int(rec.get("window") or 0) != int(window):
                continue
            total += 1
            if rec.get("tags"):
                labeled += 1
        return (labeled / total) if total else 1.0

    def _model_redundancy(self, window: int) -> float:
        """该窗口模型与全局模型的平均余弦相似度，越低说明信息越独立。

        对应项目书 4.7.3 的双指标之一：余弦距离衡量不同模态哈希函数间的
        正交程度，用于判断表间信息重叠，重叠高的表降低权重。
        """
        model = self.window_bank.get(window)
        if model is None or not model.W or not self.model.W:
            return 0.5
        scores: List[float] = []
        for key in set(model.W) & set(self.model.W):
            rows_a, rows_b = model.W[key], self.model.W[key]
            for ra, rb in zip(rows_a, rows_b):
                na = math.sqrt(sum(x * x for x in ra))
                nb = math.sqrt(sum(x * x for x in rb))
                if not na or not nb:
                    continue
                scores.append(abs(sum(x * y for x, y in zip(ra, rb)) / (na * nb)))
        if not scores:
            return 0.5
        return sum(scores) / len(scores)

    def _multi_window_search(self, feat, top_k: int, modality_filter: Optional[str],
                             exclude_ids: Optional[List[str]], allowed: Optional[set],
                             balance: bool):
        """多窗口检索：每个窗口用自己的模型编码查询、各自召回，再按表权重融合。

        同一单元只属于一个时间窗，理论上不会重复命中；仍保留去重，
        以便窗口模型调整后出现跨窗口重叠时不会返回两条。
        """
        windows = set(self.index._active_windows())
        windows.update(meta["window"] for uid, meta in self.index.records.items()
                       if meta.get("user_id") is not None and (allowed is None or uid in allowed))
        weights = self._window_weights()
        scored: List[Dict] = []
        cand_total = 0
        keys_total = 0
        for w in sorted(windows):
            encoder = self._encoder_for(w)
            projected = self._features_for_encoder(feat, encoder)
            if not projected:
                continue
            qvec = encoder.encode_continuous(projected)
            code = [1 if value >= 0 else 0 for value in qvec]
            ids, sims, winfo = self.index.search(
                code, top_k=max(int(top_k) * 4, 40), modality_filter=modality_filter,
                exclude_ids=exclude_ids, windows=[w], query_vec=qvec,
                allowed_ids=allowed,
            )
            cand_total += winfo.get("candidates") or 0
            keys_total += winfo.get("keys_probed") or 0
            weight = weights.get(int(w), 0.5)
            # 查询自适应重排序：同一张表对不同查询的表征能力不同。
            # 用该窗口首位命中的相似度作为适配度，对权重做 ±25% 的微调，
            # 避免固定权重把"这张表明显不适合当前查询"的结果仍按原权重计入。
            adaptive = 1.0
            if getattr(settings, "HASHING_QUERY_ADAPTIVE", True) and sims:
                affinity = max(0.0, min(1.0, float(sims[0])))
                adaptive = 0.75 + 0.5 * max(0.0, affinity - 0.5)
                weight = weight * adaptive
            for uid, sim in zip(ids, sims):
                scored.append({"uid": uid, "sim": float(sim),
                               "rank": float(sim) * weight,
                               "code": code, "qvec": qvec, "window": int(w),
                               "weight": weight, "adaptive": round(adaptive, 4)})
        best: Dict[str, Dict] = {}
        for item in scored:
            cur = best.get(item["uid"])
            if cur is None or item["rank"] > cur["rank"]:
                best[item["uid"]] = item
        items = sorted(best.values(), key=lambda x: -x["rank"])
        items = self._interleave_scored(items, top_k) if balance else items[: int(top_k)]
        info = {
            "candidates": cand_total,
            "scanned_all": False,
            "keys_probed": keys_total,
            "probed_windows": sorted(int(w) for w in windows),
            "index_size": len(self.index.records),
            "scoring": "multi-window",
            "balanced": bool(balance),
            "query_adaptive": bool(getattr(settings, "HASHING_QUERY_ADAPTIVE", True)),
            "window_weights": {str(k): round(v, 4) for k, v in sorted(weights.items())},
        }
        return items, info

    def _estimate_query_topics(self, hits: List[Dict]) -> set:
        """语音/图像查询的主题估计：用码空间里最近的几条邻居的标签投票。

        文本查询可以靠关键词直接判断情绪主题并据此重排；语音、图像查询没有
        这一步。这里用「查询码的近邻标签」代替关键词：若最近的 N 条命中里
        有足够比例带同一个主题，就认为查询是这个主题。

        只在占比达到 HASHING_TOPIC_ROUTE_MIN_SHARE 时才返回主题，否则返回空集
        （放弃路由，保持哈希原始顺序），避免拿不准时把结果带偏。
        """
        n = max(1, int(getattr(settings, "HASHING_TOPIC_ROUTE_NEIGHBORS", 10)))
        min_share = float(getattr(settings, "HASHING_TOPIC_ROUTE_MIN_SHARE", 0.4))
        nearest = sorted(hits, key=lambda h: -(float(h.get("similarity") or 0.0)))[:n]
        votes: Dict[str, float] = {}
        total = 0.0
        for h in nearest:
            tags = set(h.get("tags") or [])
            if not tags:
                continue
            w = max(0.0, float(h.get("similarity") or 0.0))
            for t in tags:
                votes[t] = votes.get(t, 0.0) + w / len(tags)
            total += w
        if not votes or total <= 0:
            return set()
        tag, weight = max(votes.items(), key=lambda kv: kv[1])
        return {tag} if weight / total >= min_share else set()

    def _emotion2vec_query_topics(self, modality: str, media_path: Optional[str]) -> set:
        """语音查询的主题估计（emotion2vec 版）：用模型的情绪分类结果当查询主题。

        HASHING_TOPIC_ROUTE_SOURCE=emotion2vec 时启用。模型不可用、非语音查询、
        或最高类别概率低于阈值时返回空集，调用方退回「近邻标签投票」。
        """
        if modality != "audio" or not media_path:
            return set()
        try:
            from .speech_encoder import get_encoder
            from .theme_taxonomy import EMOTION2VEC_TO_THEMES
            enc = get_encoder()
            if enc is None or not getattr(enc, "available", False):
                return set()
            probs = enc.emotion_probs(media_path)
        except Exception:
            return set()
        if not probs:
            return set()
        label, p = max(probs.items(), key=lambda kv: kv[1])
        if p < float(getattr(settings, "HASHING_TOPIC_ROUTE_MIN_SHARE", 0.4)):
            return set()
        return set(EMOTION2VEC_TO_THEMES.get(label, ()))

    def _interleave_scored(self, items: List[Dict], top_k: int) -> List[Dict]:
        """按模态轮转交错（保持各模态内部按融合分降序）。"""
        buckets: Dict[str, List[Dict]] = {}
        for it in items:
            m = (self.units.get(it["uid"]) or {}).get("modality", "text")
            buckets.setdefault(m, []).append(it)
        if len(buckets) < 2:
            return items[: int(top_k)]
        order = sorted(buckets, key=lambda m: -buckets[m][0]["rank"])
        cursor = {m: 0 for m in buckets}
        out: List[Dict] = []
        while len(out) < int(top_k):
            progressed = False
            for m in order:
                if len(out) >= int(top_k):
                    break
                i = cursor[m]
                if i < len(buckets[m]):
                    out.append(buckets[m][i])
                    cursor[m] = i + 1
                    progressed = True
            if not progressed:
                break
        return out

    async def search_with_info(
        self, query: str, modality: str = "text", top_k: int = 5,
        modality_filter: Optional[str] = None, exclude_ids: Optional[List[str]] = None,
        media_path: Optional[str] = None, viewer: Optional[Dict] = None,
        theme_rerank: bool = True,
    ) -> Tuple[List[Dict], Dict]:
        """检索并返回 (结果列表, 检索过程信息)。

        media_path 供图像/语音查询使用：特征取自媒体文件，
        `query` 仍是该次查询的文字描述（用于抽取主题、展示"为什么相似"）。
        viewer 为调用者身份 {"user_id": int, "role": "admin"|"user"}：
        传 None 表示内部调用 / 评测，不做可见性过滤。
        theme_rerank=False 时关闭「文本查询按情绪关键词把同主题记录提前」的
        查询侧重排，只返回哈希召回的原始顺序 —— 评测纯哈希检索精度时用。
        默认 True，线上行为与以前一致。
        """
        await self._ensure_initialized()
        with self._train_lock:
            return self._search_index(query, modality, top_k, modality_filter, exclude_ids, media_path, viewer, theme_rerank)

    def _search_index(self, query, modality, top_k, modality_filter, exclude_ids, media_path, viewer, theme_rerank=True):
        allowed = self._allowed_ids(viewer)
        feat = self._extract_query_features(query, modality, media_path)
        projected = self._to_primary_channel(feat)
        # 混合视图（未指定结果模态）默认按模态轮转交错：
        # 真实语料下同模态码更相近，全局排序的前若干名会被查询模态占满
        # （实测文本查询 top-24 全为文本单元），跨模态命中根本进不了结果页。
        # 因此这里对每个模态各取 top_k 再轮转合并，保证跨模态结果可见。
        balance = (bool(getattr(settings, "HASHING_BALANCE_MODALITIES", True))
                   and not modality_filter and len(self.index.records) > top_k)

        # 仅文字查询的情绪主题参与重排，排除媒体文件名。
        strong_groups, weak_groups = (
            F.emotion_target_groups(query)
            if theme_rerank and modality == "text" and not media_path and isinstance(query, str)
            else ([], [])
        )
        rerank = bool(strong_groups or weak_groups)
        # 语音/图像查询的主题路由（HASHING_TOPIC_ROUTE，默认关）：查询没有可用关键词时，
        # 用码空间近邻的标签估计主题，再把同主题的候选提到前面。候选池同样要放大。
        routing = bool(theme_rerank and not rerank and media_path
                       and getattr(settings, "HASHING_TOPIC_ROUTE", False))
        pool_k = max(top_k * 6, 30) if (rerank or routing) else top_k

        if self.window_bank.models:
            # 多窗口路径：每个时间窗用各自的模型编码查询，按表权重融合排序
            items, info = self._multi_window_search(
                feat, pool_k, modality_filter,
                exclude_ids, allowed, balance)
            ids = [it["uid"] for it in items]
            sims = [it["sim"] for it in items]
            codes = [it["code"] for it in items]
            qvecs = [it["qvec"] for it in items]
            code = codes[0] if codes else []
            window_items = items
        elif not projected:
            window_items = None
            ids, sims, codes, qvecs, code = [], [], [], [], []
            info = {"candidates": 0, "scoring": "no-compatible-projection"}
        else:
            window_items = None
            qvec = self.model.encode_continuous(projected)
            code = [1 if value >= 0 else 0 for value in qvec]
            if balance:
                info = None
                pool_ids: List[str] = []
                pool_sims: List[float] = []
                cand_total = 0
                probed_total = 0
                present = self.index.modality_distribution()
                for m in TRAIN_MODALITIES:
                    if present.get(m, 0) == 0:
                        continue
                    mids, msims, minfo = self.index.search(
                        code, top_k=pool_k, modality_filter=m,
                        exclude_ids=exclude_ids, query_vec=qvec,
                        allowed_ids=allowed,
                    )
                    if info is None:
                        info = minfo
                    # 候选 / 探测桶按各模态检索累加，否则展示的是单模态的局部统计
                    cand_total += minfo["candidates"]
                    probed_total += minfo["keys_probed"]
                    pool_ids.extend(mids)
                    pool_sims.extend(msims)
                ids, sims = self._interleave_by_modality(pool_ids, pool_sims, pool_k)
                info["candidates"] = cand_total
                info["keys_probed"] = probed_total
                info["balanced"] = True
                info["modalities_present"] = sorted(
                    {(self.units.get(u) or {}).get("modality", "text") for u in pool_ids})
            else:
                ids, sims, info = self.index.search(
                    code, top_k=pool_k, modality_filter=modality_filter,
                    exclude_ids=exclude_ids, query_vec=qvec,
                    allowed_ids=allowed,
                )
            codes = [code] * len(ids)
            qvecs = [qvec] * len(ids)
        q_themes = F.extract_themes(query) if isinstance(query, str) else []
        hits = [self._to_hit(uid, sim, c, q_themes, modality, qv)
                for uid, sim, c, qv in zip(ids, sims, codes, qvecs)]
        if window_items:
            # 融合排序的中间量一并返回，便于前端解释"为什么这条排在前面"
            for hit, it in zip(hits, window_items):
                hit["explain"]["table_weight"] = round(float(it.get("weight") or 0), 4)
                hit["explain"]["rank_score"] = round(float(it.get("rank") or 0), 4)
        if rerank:
            # 主题权重只改变顺序，筛查仍使用原始相似度。
            ranked = []
            for hit in hits:
                tags = set(hit.get("tags") or [])
                strong_match = any(tags & group for group in strong_groups)
                weak_match = any(tags & group for group in weak_groups)
                hit["theme_match"] = strong_match
                multiplier = 1.22 if strong_match else (1.08 if weak_match else 0.88)
                rank = min(1.0, hit["similarity"] * multiplier)
                priority = 2.0 if strong_match else 0.0
                ranked.append({"uid": hit["id"], "rank": priority + rank, "hit": hit})
            ranked.sort(key=lambda item: -item["rank"])
            unique = {}
            for item in ranked:
                hit = item["hit"]
                key = (hit["record_id"], hit["modality"], hit.get("summary") or "")
                unique.setdefault(key, item)
            ranked = list(unique.values())
            ordered = self._interleave_scored(ranked, top_k) if balance else ranked[:top_k]
            hits = [item["hit"] for item in ordered]
        route_tags: set = set()
        if routing:
            if str(getattr(settings, "HASHING_TOPIC_ROUTE_SOURCE", "neighbors")).lower() == "emotion2vec":
                route_tags = self._emotion2vec_query_topics(modality, media_path)
            if not route_tags:
                route_tags = self._estimate_query_topics(hits)
            if route_tags:
                ranked = []
                for hit in hits:
                    match = bool(route_tags & set(hit.get("tags") or []))
                    ranked.append({"uid": hit["id"], "rank": (2.0 if match else 0.0) + hit["similarity"],
                                   "hit": hit})
                ranked.sort(key=lambda item: -item["rank"])
                ordered = self._interleave_scored(ranked, top_k) if balance else ranked[:top_k]
                hits = [item["hit"] for item in ordered]
        if modality in ("audio", "image") and modality_filter in (None, modality) and feat.get(modality):
            # 媒体可先用原始特征做同模态比对，等该时间窗有可用投影后再参与哈希召回。
            fallback = self._unencoded_media_hits(feat[modality], modality, allowed, exclude_ids, top_k, q_themes)
            if fallback:
                hits = sorted([*hits, *fallback], key=lambda hit: -hit["similarity"])[:top_k]
        info.update({
            "query_code_hex": _bits_to_hex(code),
            "query_themes": q_themes,
            "query_modality": modality,
            "query_media": bool(media_path),
            "theme_rerank": rerank,
            "topic_route": sorted(route_tags),
            "modality_filter": modality_filter,
            "data_source": self._source,
            "dataset": self._corpus_meta.get("dataset_name") or "",
        })
        self.last_search_info = info
        return hits, info

    def _unencoded_media_hits(self, query, modality, allowed, exclude_ids, top_k, themes):
        blocked = set(exclude_ids or ())
        norm = math.sqrt(sum(value * value for value in query))
        if not norm:
            return []
        scored = []
        for uid, meta in self.units.items():
            if (meta.get("modality") != modality or not meta.get("media_path") or meta.get("code")
                    or uid in blocked or (allowed is not None and uid not in allowed)):
                continue
            feature = meta.get("feature") or []
            if len(feature) != len(query):
                continue
            denom = norm * math.sqrt(sum(value * value for value in feature))
            if denom:
                score = max(0.0, min(1.0, sum(a * b for a, b in zip(query, feature)) / denom))
                scored.append((score, uid))
        hits = []
        for score, uid in sorted(scored, reverse=True)[:top_k]:
            hit = self._to_hit(uid, score, [], themes, modality)
            hit["explain"].update(route="media-feature", hamming_distance=None,
                                  hamming_similarity=None, asymmetric_score=None)
            hits.append(hit)
        return hits

    async def search(self, query: str, modality: str = "text", top_k: int = 5,
                     modality_filter: Optional[str] = None,
                     exclude_ids: Optional[List[str]] = None,
                     media_path: Optional[str] = None,
                     viewer: Optional[Dict] = None) -> List[Dict]:
        hits, _ = await self.search_with_info(
            query, modality=modality, top_k=top_k,
            modality_filter=modality_filter, exclude_ids=exclude_ids,
            media_path=media_path, viewer=viewer,
        )
        return hits

    def supplemental_hits(self, dataset, query, modality, result_modality, media_path, viewer):
        """Avoid a second inference when there are no visible matching units."""
        with self._train_lock:
            allowed = self._allowed_ids(viewer)
            if not any(meta.get("dataset") == dataset and meta.get("modality") == result_modality
                       and meta.get("feature") and (allowed is None or uid in allowed)
                       for uid, meta in self.units.items()):
                return []
            feat = self._extract_query_features(query, modality, media_path)
            return self.dataset_hits(dataset, feat, modality, result_modality, top_k=2, query=query,
                                     min_sim=0.30, allowed_ids=allowed)

    def forget_query_media(self, modality, path):
        with self._train_lock:
            self._feat_cache.pop((modality, path), None)

    def dataset_hits(self, dataset: str, feature_by_modality: Dict[str, List[float]],
                     query_modality: str, result_modality: str, top_k: int = 3,
                     query: str = "", min_sim: float = 0.30, *, allowed_ids=None) -> List[Dict]:
        """用全局模型给指定数据集的单元重新打分。

        新数据集（如 AVDD-TCMI）是后加的，没有参与各时间窗模型训练；
        直接用窗口模型会给它们偏低的排序。这里用全局 W 重新编码查询与单元，
        作为主检索结果的补充来源，保证“数据变多”后能在现有结果页看到。
        只扫描该数据集的单元，数量很小，开销可忽略。
        """
        if not getattr(self.model, "trained", False):
            return []
        if result_modality not in ("text", "image", "audio"):
            return []
        W = (self.model.W or {}).get(result_modality)
        if not W:
            # 通道化后 W 的键是 modality@dim；按特征维度找可用通道
            _ch = self._resolve_channels(self.model.W or {}, result_modality)
            if not _ch:
                return []
            W = (self.model.W or {})[_ch[0]]
        qvec = self.model.encode_continuous(
            self._to_primary_channel(feature_by_modality))
        if not qvec:
            return []
        q_themes = F.extract_themes(query) if isinstance(query, str) else []
        scored = []
        for uid, meta in self.units.items():
            if allowed_ids is not None and uid not in allowed_ids:
                continue
            if (meta.get("dataset") or "") != dataset:
                continue
            if (meta.get("modality") or "") != result_modality:
                continue
            feature = meta.get("feature")
            if not feature or len(feature) != len(W[0]):
                continue
            code = self.model.encode(self._to_primary_channel(
                {result_modality: list(feature)}))
            sim = max(0.0, min(1.0, (self.index.asym_score(qvec, code) + 1.0) / 2.0))
            if sim < min_sim:
                continue
            scored.append((sim, uid, code))
        scored.sort(key=lambda x: -x[0])
        return [self._to_hit(uid, sim, code, q_themes, query_modality, qvec)
                for sim, uid, code in scored[:max(1, int(top_k))]]

    def _interleave_by_modality(self, ids: List[str], sims: List[float],
                                top_k: int) -> Tuple[List[str], List[float]]:
        """混合视图按模态轮转交错取结果（各模态内部仍按相似度降序）。

        动机：真实语料下同一模态的码天然更接近同模态查询，纯全局排序会让
        top-k 被查询模态自身占满（实测文本查询 top5 全为文本单元），
        跨模态命中的单元被挤到很后面，前端看不到"跨模态检索"的效果。
        轮转交错保证每个模态都有代表进入结果页，是跨模态检索的可解释呈现方式；
        需要纯相似度排序时把 HASHING_BALANCE_MODALITIES 置 False（或指定
        modality_filter）即可回到全局排序。
        """
        buckets: Dict[str, List[Tuple[float, str]]] = {}
        for uid, sim in zip(ids, sims):
            m = (self.units.get(uid) or {}).get("modality", "text")
            buckets.setdefault(m, []).append((float(sim), uid))
        if len(buckets) < 2:
            return ids[:top_k], sims[:top_k]
        for m in buckets:
            buckets[m].sort(key=lambda x: -x[0])
        # 首个模态按"该模态最高分"排序，保证最相关的模态先出场
        order = sorted(buckets, key=lambda m: -buckets[m][0][0])
        cursor = {m: 0 for m in buckets}
        out_ids, out_sims = [], []
        while len(out_ids) < top_k:
            progressed = False
            for m in order:
                if len(out_ids) >= top_k:
                    break
                i = cursor[m]
                if i < len(buckets[m]):
                    sim, uid = buckets[m][i]
                    cursor[m] = i + 1
                    out_ids.append(uid)
                    out_sims.append(sim)
                    progressed = True
            if not progressed:
                break
        return out_ids, out_sims

    def _media_url(self, path: Optional[str], modality: str) -> Optional[str]:
        """媒体缩略图（内联 data URL）。数据集在仓库外，前端无法直接访问文件路径。

        生成一次后缓存：单张图像 ~5ms / 频谱 ~12ms，若每次检索都重算，
        top-50 的结果页会多花 300ms+。
        """
        if not path or modality not in ("image", "audio"):
            return None
        key = f"{modality}|{path}"
        if key in self._media_cache:
            return self._media_cache[key]
        if len(self._media_cache) >= _MEDIA_CACHE_MAX:
            self._media_cache.clear()
        url = RF.media_data_url(path, modality)
        self._media_cache[key] = url
        return url

    def media_payload(self, unit_id: str) -> Optional[dict]:
        """单元的真实媒体文件（非缩略图），按需取用。

        检索响应只带缩略图：语音平均 124KB，若随结果内联下发，
        每次检索的响应体会膨胀数百 KB。前端在用户点击播放/查看时再单独取。
        """
        meta = self.units.get(unit_id)
        if not meta:
            return None
        path, modality = meta.get("media_path"), meta.get("modality")
        if not path or modality not in ("image", "audio"):
            return None
        key = f"full|{modality}|{path}"
        url = self._media_cache.get(key)
        if url is None:
            url = RF.media_file_data_url(path, modality)
            if url is None:
                return None
            if len(self._media_cache) >= _MEDIA_CACHE_MAX:
                self._media_cache.clear()
            self._media_cache[key] = url
        return {
            "unit_id": unit_id,
            "modality": modality,
            "media_kind": meta.get("media_kind"),
            "media": url,
            "media_meta": meta.get("media_meta"),
        }

    def _to_hit(self, unit_id: str, sim: float, query_code: List[int],
                query_themes: List[str], query_modality: str,
                query_vec: Optional[List[float]] = None) -> Dict:
        meta = self.units.get(unit_id) or {}
        provenance = reference_labels(meta)
        code = meta.get("code") or []
        ham = sum(1 for a, b in zip(query_code, code) if a != b)
        shared = sorted(set(query_themes or []) & set(meta.get("tags") or []))
        asym = None
        if query_vec is not None and code:
            asym = round(self.index.asym_score(query_vec, code), 4)
        modality = meta.get("modality", "text")
        # 展示摘要在此处脱敏（索引内部保留原文用于编码，返回前端时去掉姓名/手机号）
        excerpt = meta.get("excerpt") or F.deidentify(
            meta.get("content") or meta.get("summary") or "", meta.get("deid_terms"))
        return {
            "id": unit_id,
            "record_id": meta.get("record_id") or unit_id,
            "modality": modality,
            "modality_label": MODALITY_LABEL.get(modality, "文本"),
            "similarity": round(float(sim), 4),
            "summary": excerpt,
            "tags": meta.get("tags") or [],
            "alert_level": meta.get("alert_level", "green"),
            "date": meta.get("date", ""),
            "cross_modal": modality != query_modality,
            # 真实媒体缩略图（图像 -> 灰度图；语音 -> 梅尔频谱），供前端直接展示
            "media": self._media_url(meta.get("media_path"), modality),
            "media_kind": meta.get("media_kind"),
            # 媒体真实元数据（文件名 / 来源目录 / 语音的情绪·说话人·发音·时长）
            "media_meta": meta.get("media_meta"),
            "data_source": self._source,
            "dataset": meta.get("dataset") or self._corpus_meta.get("dataset_name") or "",
            **provenance,
            "explain": {
                "hamming_distance": ham,
                "hamming_similarity": round(1.0 - ham / max(1, self.code_length), 4),
                "asymmetric_score": asym,
                "code_hex": _bits_to_hex(code),
                "query_code_hex": _bits_to_hex(query_code),
                "window": meta.get("window"),
                "shared_themes": shared,
                "source": self._source,
            },
        }

    async def index_case(self, case_data: Dict) -> bool:
        """增量写入一个案例（动态，异步入口）。"""
        await self._ensure_initialized()
        with self._train_lock:
            return self._index_case_impl(case_data)

    def index_case_sync(self, case_data: Dict) -> bool:
        """增量写入（同步入口），供同步的业务 Service / 脚本使用。"""
        try:
            with self._train_lock:
                if not self._initialized:
                    self._do_initialize()
                return self._index_case_impl(case_data)
        except Exception:
            logger.exception("哈希索引写入失败")
            return False

    def _index_case_impl(self, case_data: Dict) -> bool:
        """索引写入核心实现。case_data 至少含 id/summary，可选 modality / tags /
        alert_level / date / scope / user_id。未给 tags 时从 summary 自动抽取主题。

        新数据默认 scope=reviewing（待审）：本人可检索，不进公共池，也不进训练池。
        审核通过后由 review service 改为 public 并入训练队列。
        """
        cid = str(case_data.get("id") or case_data.get("case_id")
                  or f"CASE-{len(self.units) + 1}")
        summary = case_data.get("summary") or case_data.get("name") or ""
        tags = case_data.get("tags") or F.extract_themes(summary)
        modality = case_data.get("modality") or "text"
        date = _date_iso(case_data.get("date")) or datetime.date.today().isoformat()
        record_id = case_data.get("record_id") or cid
        previous = self.records.get(record_id, {})
        # 重试写入或补齐同一条记录的新视图时沿用已落库的审核结果。
        scope = previous.get("scope") or case_data.get("scope") or "reviewing"
        self._add_unit(cid, {
            "record_id": record_id,
            "modality": modality, "tags": tags,
            "alert_level": case_data.get("alert_level") or "green",
            "date": date, "content": summary,
            "media_path": case_data.get("media_path"),
            "media_kind": case_data.get("media_kind") or (modality if case_data.get("media_path") else None),
            "deid_terms": case_data.get("deid_terms") or [],
            "scope": scope,
            "source": case_data.get("source") or "runtime",
            "user_id": case_data.get("user_id"),
        })
        # 只落这一条，不重写整库
        try:
            self._store.upsert_unit(cid, self.units[cid])
            rid = self.units[cid].get("record_id")
            if rid and rid in self.records:
                self._store.upsert_record(rid, self.records[rid])
            self._source_count = max(self._source_count, len(self.units))
            self._store.meta_set("source_count", str(self._source_count))
        except Exception:
            logger.exception("哈希索引记录未能持久化")
            return False
        self._scope_epoch += 1
        return True

    def set_review_scope(self, record_id: str, scope: str, *, requesting_user=None) -> str:
        with self._train_lock:
            record = self.records.get(record_id)
            units = [meta for meta in self.units.values() if meta.get("record_id") == record_id]
            if not record or not units:
                raise ValueError("索引中不存在该记录")
            current = record.get("scope")
            if requesting_user is not None and record.get("user_id") != requesting_user:
                raise ValueError("无权修改该记录")
            if scope == "public" and current not in ("reviewing", "public"):
                raise ValueError("该记录需先申请公开，才能审核通过")
            if current == scope:
                return current
            self._store.set_review_scope(record_id, scope, record.get("window"))
            for meta in units:
                meta["scope"] = scope
            record["scope"] = scope
            self._scope_epoch += 1
            self._visible_cache = {}
            return scope

    def delete_record_sync(self, record_id: str) -> None:
        from app.engines.hashing.bridge_manager import get_bridge_manager

        with self._train_lock:
            if not self._initialized and os.path.exists(self.state_path):
                self._do_initialize()
            if self._initialized or os.path.isfile(self.index_db_path):
                self._store.delete_record(record_id)
            unit_ids = [uid for uid, meta in self.units.items() if meta.get("record_id") == record_id]
            for uid in unit_ids:
                self.index.remove(uid)
                self.units.pop(uid)
            self.records.pop(record_id, None)
            if unit_ids:
                self._scope_epoch += 1
                self._visible_cache.clear()
                self._media_cache.clear()
                self._feat_cache.clear()
                self._weight_cache = (0.0, {})
            get_bridge_manager().delete_record(record_id)

    # ------------------------- 运维 / 展示 -------------------------

    def retrain(self) -> bool:
        """用库内现有数据重训投影矩阵，不重建索引、不丢增量。

        旧实现走 `_rebuild()`，会从语料库重新播种，把运行时新增数据全部冲掉。
        """
        with self._train_lock:
            return self._retrain_in_place()

    def _training_records(self, window: Optional[int] = None) -> List[Dict]:
        """Collect public views with usable features for the shared model."""
        records: Dict[str, Dict] = {}
        for meta in self.units.values():
            if meta.get("scope") != "public":
                continue
            if window is not None and int(meta.get("window") or 0) != window:
                continue
            modality = meta.get("modality") or "text"
            if modality not in settings.HASHING_TRAIN_MODALITIES:
                continue
            rid = meta.get("record_id")
            record = self.records.get(rid)
            if not rid or (record and record.get("scope") != "public"):
                continue
            content = meta.get("content") or ""
            feature = meta.get("feature")
            # Text features are generated only for selected samples. Uploaded
            # media without a usable original must stay out of shared training.
            if modality != "text" and meta.get("user_id") is not None and not feature:
                feature = self._unit_features(meta).get(modality)
                if not feature:
                    continue
            if modality == "text" and not content.strip():
                continue
            media_meta = meta.get("media_meta") or {}
            sample = records.setdefault(rid, {
                "record_id": rid, "views": {}, "tags": meta.get("tags") or [],
                "window": int(meta.get("window") or 0),
                "pairing_type": media_meta.get("pairing_type"),
            })
            sample["views"][modality] = {
                "text": content, "path": meta.get("media_path"),
                "feature": feature, "pairing_type": media_meta.get("pairing_type"),
                "dataset": meta.get("dataset"),
            }
        return list(records.values())

    def _window_records(self, window: int) -> List[Dict]:
        return self._training_records(window)

    def _donor_records(self, window: int, limit: int = 120) -> List[Dict]:
        other = {int(meta.get("window") or 0) for meta in self.units.values()} - {window}
        samples = []
        for donor in sorted(other, key=lambda w: (abs(window - w), w)):
            samples.extend(self._window_records(donor))
            if len(samples) >= limit:
                break
        return samples[:limit]

    def _reencode_units(self, unit_ids=None) -> int:
        """Rebuild index entries with the same encoder mapping used for new inserts."""
        changed = {}
        sibling_codes = {}
        for uid in self.units if unit_ids is None else unit_ids:
            meta = self.units[uid]
            feat = self._unit_features(meta)
            encoder = self._encoder_for(meta.get("window"))
            projected = self._features_for_encoder(feat, encoder)
            code = list(encoder.encode(projected)) if projected else []
            key = (meta.get("record_id"), meta.get("window"))
            if code:
                sibling_codes.setdefault(key, code)
            updated = {**meta, "code": code}
            modality = meta.get("modality")
            if modality in ("image", "audio") and modality in feat:
                updated["feature"] = list(feat[modality])
            changed[uid] = updated
        for meta in changed.values():
            if not meta["code"]:
                meta["code"] = sibling_codes.get((meta.get("record_id"), meta.get("window")), [])

        rebuilt = self._new_index()
        for uid, existing in self.units.items():
            meta = changed.get(uid, existing)
            if meta.get("code"):
                rebuilt.insert(uid, meta["code"], meta, window=meta.get("window"))
        self._store.upsert_units(changed)
        self.units.update(changed)
        self.index = rebuilt
        self._weight_cache = (0.0, {})
        return sum(bool(meta["code"]) for meta in changed.values())

    def retrain_pending(self, max_tables: Optional[int] = None) -> Dict:
        """Train only windows with pending, approved records."""
        with self._train_lock:
            return self._retrain_pending(max_tables)

    def _retrain_pending(self, max_tables: Optional[int]) -> Dict:
        pending = self._store.pending_training()
        version = datetime.datetime.now().strftime("%Y%m%d%H%M%S")
        result = {"version": version, "pending": len(pending),
                  "retrained": [], "skipped": [], "dropped": []}
        by_window: Dict[int, List[Dict]] = {}
        discarded = []
        for row in pending:
            rec = self.records.get(row["record_id"])
            if not rec or rec.get("scope") != "public":
                discarded.append(row["id"])
                continue
            window = rec.get("window")
            if window is None:
                window = row.get("window")
            if window is None:
                result["skipped"].append({"record_id": row["record_id"], "reason": "无法确定所属时间窗"})
                continue
            by_window.setdefault(int(window), []).append(row)
        self._store.discard_pending(discarded)

        cap = int(getattr(settings, "HASHING_WINDOW_TRAIN_MAX", 150))
        for window, rows in sorted(by_window.items()):
            records = self._window_records(window)
            queued_ids = {row["record_id"] for row in rows}
            queued = [rec for rec in records if rec["record_id"] in queued_ids]
            if not queued:
                result["skipped"].append({"window": window, "reason": "待训练记录没有可用特征"})
                continue
            base = [rec for rec in records if rec["record_id"] not in queued_ids]
            shortage = self.code_length - len(records)
            donors = self._donor_records(window, shortage) if shortage > 0 else []
            base += donors
            queued = queued[:cap]
            pick = queued + _train_pick(base, cap - len(queued))
            if len(pick) < self.code_length:
                result["skipped"].append({"window": window, "reason": f"样本不足（{len(pick)} 条）"})
                continue

            before = self._window_encoders()
            old_bank = self.window_bank.to_state()
            if not self._train_window(window, pick, balance=False):
                result["skipped"].append({"window": window, "reason": "训练失败"})
                continue
            n = self._publish_window_models(before, old_bank)
            trained_ids = {rec["record_id"] for rec in queued}
            self._store.save_train_run(
                version=version, started_at=version,
                finished_at=datetime.datetime.now().isoformat(timespec="seconds"),
                windows=[window], n_samples=len(pick), note=f"incremental; reencoded={n}",
                queue_ids=[row["id"] for row in rows if row["record_id"] in trained_ids])
            result["retrained"].append({"window": window, "samples": len(pick),
                                        "reencoded": n, "cold_start": bool(donors)})

        limit = int(max_tables if max_tables is not None else getattr(settings, "HASHING_MAX_TABLES", 0))
        if result["retrained"] and limit > 0:
            before = self._window_encoders()
            old_bank = self.window_bank.to_state()
            dropped = self.window_bank.prune(limit, self._window_weights())
            if dropped:
                self._publish_window_models(before, old_bank)
                for window in dropped:
                    self._store.delete_table_meta(window)
                result["dropped"] = dropped
        return result

    def _window_encoders(self) -> Dict:
        return {window: self._encoder_for(window)
                for window in {meta.get("window") for meta in self.units.values()}}

    def _publish_window_models(self, previous: Dict, old_bank: Dict) -> int:
        # 新窗口可能被邻窗借用，所有编码器发生变化的单元需要一起重编码。
        affected = {window for window, old in previous.items() if self._encoder_for(window) is not old}
        self._store.meta_set("reencode_pending", "1")
        unit_ids = [uid for uid, meta in self.units.items() if meta.get("window") in affected]
        try:
            count = self._reencode_units(unit_ids)
            self._save_state()
        except Exception:
            self.window_bank.models.clear()
            self.window_bank.meta.clear()
            self.window_bank.from_state(old_bank)
            self._reencode_units(unit_ids)
            raise
        self._store.meta_set("reencode_pending", "0")
        return count

    def schedule_retrain(self) -> bool:
        """后台线程消费训练队列，避免阻塞审核请求。

        同一时刻只允许一个重训任务；重训期间检索照常可用，
        索引在重编码完成后一次性替换。
        """
        if self._retrain_thread and self._retrain_thread.is_alive():
            return False
        t = threading.Thread(target=self._retrain_bg, name="hashing-retrain", daemon=True)
        self._retrain_thread = t
        t.start()
        return True

    def _retrain_bg(self) -> None:
        try:
            self.retrain_pending()
        except Exception:
            logger.exception("哈希索引增量重训失败")

    def retrain_status(self) -> Dict:
        return {
            "running": bool(self._retrain_thread and self._retrain_thread.is_alive()),
            "pending": self._store.pending_count(),
            "last_version": self._store.last_train_version(),
            "windows": len(self.window_bank.models),
        }

    def drift_report(self, window: Optional[int] = None) -> Dict:
        """漂移检测：主题分布偏移、新词 OOV 率、近邻一致性下降。

        三个信号分别对应数据分布、词汇表覆盖、编码质量三个层面。
        任一越阈即可触发重训，不做定期无条件重训。
        """
        stats = {s["window"]: s for s in self.index.evaluate_tables()}
        windows = sorted(stats.keys())
        if not windows:
            return {"drift": False, "reason": "索引为空"}
        target = int(window) if window is not None else windows[-1]
        history = [w for w in windows if w != target]
        if not history:
            return {"drift": False, "reason": "只有一个时间窗", "window": target}

        def _theme_dist(wids: List[int]) -> Dict[str, float]:
            counts: Dict[str, int] = {}
            total = 0
            for meta in self.units.values():
                if int(meta.get("window") or 0) not in wids:
                    continue
                for t in (meta.get("tags") or []):
                    counts[t] = counts.get(t, 0) + 1
                total += 1
            if not total:
                return {}
            return {k: v / total for k, v in counts.items()}

        cur = _theme_dist([target])
        ref = _theme_dist(history)
        kl = 0.0
        for k, p in cur.items():
            q = ref.get(k, 1e-6)
            if p > 0:
                kl += p * math.log(p / q)
        theme_drift = round(max(0.0, kl), 4)

        # OOV：新窗口文本中未命中主题词典的字符占比
        oov_total = oov_hit = 0
        for meta in self.units.values():
            if int(meta.get("window") or 0) != target:
                continue
            text = meta.get("content") or ""
            if not text:
                continue
            oov_total += len(text)
            covered = sum(1 for kw in F.THEME_KEYWORDS.values() for k in kw if k in text)
            oov_hit += min(len(text), covered * 2)
        oov_rate = round(1.0 - (oov_hit / oov_total), 4) if oov_total else 0.0

        rho_now = (stats.get(target) or {}).get("rho") or 0.0
        rho_ref = sum((stats.get(w) or {}).get("rho") or 0.0 for w in history) / max(1, len(history))
        rho_drop = round(max(0.0, rho_ref - rho_now), 4)

        flags = {
            "theme_kl": theme_drift >= 0.5,
            "oov": oov_rate >= 0.6,
            "rho": rho_drop >= 0.1,
        }
        return {
            "window": target,
            "theme_kl": theme_drift,
            "oov_rate": oov_rate,
            "rho_now": round(rho_now, 4),
            "rho_ref": round(rho_ref, 4),
            "rho_drop": rho_drop,
            "flags": flags,
            "drift": any(flags.values()),
        }

    def rebuild_tables(self) -> List[Dict]:
        """重算时间窗哈希表的质量（σ 信息量 / ρ 语义一致性 / 是否活跃）。"""
        stats = self.index.evaluate_tables()
        try:
            self._store.save_table_meta(stats)
        except Exception:
            pass
        return stats

    def stats(self) -> Dict:
        tables = self.index.table_stats_list()
        return {
            "source": self._source,
            "units": len(self.units),
            "records": len(self.records),
            "code_length": self.code_length,
            "trained": self.model.trained,
            "modalities": self.index.modality_distribution(),
            "windows": self.index.window_distribution(),
            "tables": tables,
            "num_bands": self.index.num_bands,
            "guaranteed_radius": self.index.guaranteed_radius,
            "guaranteed_similarity": round(1.0 - self.index.guaranteed_radius / max(1, self.code_length), 4),
            "trained_modalities": list((self.model.W or {}).keys()),
            "storage": "sqlite",
            "index_db": self.index_db_path,
            "scope": self.scope_distribution(),
            "pending_training": self._store.pending_count(),
            "train_version": self._store.last_train_version(),
        }

    def scope_distribution(self) -> Dict[str, int]:
        dist: Dict[str, int] = {}
        for meta in self.units.values():
            s = meta.get("scope") or "public"
            dist[s] = dist.get(s, 0) + 1
        return dict(sorted(dist.items()))

    def reset(self):
        """清空索引并重新冷启动（开发调试用，会丢弃运行时增量）。"""
        if os.path.exists(self.state_path):
            os.remove(self.state_path)
        self._store.clear_all()
        self._rebuild()
        self._persist_all()
        self._save_state()

    # ------------------------- 持久化 -------------------------

    def _feature_dim(self) -> int:
        """当前特征提取器的输出维度（用于校验状态文件是否与特征版本匹配）。"""
        try:
            return len(F.semantic_feature("维度探测"))
        except Exception:
            return 0

    def _save_state(self):
        """只存模型参数与来源元信息（几十 KB）。

        索引单元与记录已迁到 SQLite（`index.db`），不再全量序列化：
        旧实现每次增量写入都要重写数 MB 的 JSON，写入成本随库增长线性上升。
        """
        os.makedirs(settings.HASHING_DATA_DIR, exist_ok=True)
        from app.engines.hashing import features as _F
        state = {
            "version": STATE_VERSION,
            "feature_dim": self._feature_dim(),
            "code_length": self.code_length,
            "text_backend": _F.TEXT_BACKEND,
            "image_backend": str(settings.HASHING_IMAGE_FEATURE).lower(),
            "train_modalities": list(settings.HASHING_TRAIN_MODALITIES),
            "lambda_s": self.model.lambda_s,
            "modalities": self.model.modalities,
            "W": self.model.W,
            "channel_stats": self._channel_stats,
            "source": self._source,
            "source_count": self._source_count,
            "seeded_from_db": self._seeded_from_db,
            # 语料元信息（数据集名称 / 配对规则 / 特征规格）：前端要展示
            # "数据来源"标注，重启后从状态文件恢复，避免显示为空
            "corpus_meta": self._corpus_meta,
            "storage": "sqlite",
            "window_epoch": str(getattr(settings, "HASHING_EPOCH", "")),
            "window_days": int(getattr(settings, "HASHING_WINDOW_DAYS", 0)),
            "window_models": self.window_bank.to_state(),
        }
        staged_path = self.state_path + ".tmp"
        with open(staged_path, "w", encoding="utf-8") as f:
            json.dump(state, f, ensure_ascii=False)
        os.replace(staged_path, self.state_path)

    def _load_model(self) -> bool:
        """从 state.json 恢复投影矩阵；不兼容时返回 False 由调用方重训。"""
        if not os.path.exists(self.state_path):
            return False
        try:
            with open(self.state_path, "r", encoding="utf-8") as f:
                state = json.load(f)
        except Exception:
            return False
        if state.get("version") != STATE_VERSION:
            return False
        # 特征维度变化（换特征提取器）会让投影矩阵失配，必须重训，
        # 否则编码会静默退化成全零码（所有相似度都相等，检索质量崩掉）。
        if state.get("feature_dim") != self._feature_dim():
            return False
        # 文本后端切换（tf 275 维 / bge 531 维）同样要重训：
        # 维度校验已能拦住两者，这里再加一道显式判断，防止将来出现同维度的后端
        from app.engines.hashing import features as _F
        if state.get("text_backend") not in (None, _F.TEXT_BACKEND):
            return False
        if state.get("image_backend", "hand") != str(settings.HASHING_IMAGE_FEATURE).lower():
            return False
        if tuple(state.get("train_modalities", TRAIN_MODALITIES)) != tuple(settings.HASHING_TRAIN_MODALITIES):
            return False
        W = state.get("W") or {}
        if not W:
            return False
        self.code_length = state.get("code_length") or self.code_length
        self.model = OnlineSupervisedCMFH(
            code_length=self.code_length, lambda_s=state.get("lambda_s", 0.6)
        )
        self.model.modalities = state.get("modalities") or []
        self.model.W = W
        self.model.trained = True
        # 通道统计：优先用 state 里的（训练时写下的维度与样本数）；
        # 旧 state 没有 → 从 W 的形状反推维度，样本数按 0 处理（排序退化但可用）
        self._channel_stats = state.get("channel_stats") or {}
        if not self._channel_stats:
            for k, v in (W or {}).items():
                if v and isinstance(v, list) and v[0]:
                    self._channel_stats[k] = {"dim": len(v[0]), "count": 0}
        bank_state = state.get("window_models")
        if bank_state:
            try:
                self.window_bank.from_state(bank_state)
            except Exception:
                pass
        self._source = state.get("source") or self._source
        self._source_count = state.get("source_count") or self._source_count
        self._seeded_from_db = state.get("seeded_from_db", False)
        if not self._corpus_meta:
            self._corpus_meta = state.get("corpus_meta") or {}
        return True

    def _retrain_in_place(self) -> bool:
        """Rebuild the shared model from public records while retaining private index entries."""
        records = self._training_records()
        if not records:
            return False
        pick = _train_pick(records, self._train_cap)
        if not self._train(pick):
            return False

        # Old window models may have been fitted on records outside the public pool.
        self.window_bank.models.clear()
        self.window_bank.meta.clear()
        self._window_trained.clear()
        by_window: Dict[int, List[Dict]] = {}
        for record in records:
            by_window.setdefault(record["window"], []).append(record)
        cap = int(getattr(settings, "HASHING_WINDOW_TRAIN_MAX", 150))
        for window, rows in sorted(by_window.items()):
            if min(len(rows), cap) >= self.code_length:
                self._train_window(window, _train_pick(rows, cap))

        self._store.meta_set("reencode_pending", "1")
        self._reencode_units()
        self._save_state()
        self._store.meta_set("reencode_pending", "0")
        return True
