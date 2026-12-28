"""bge-small-zh 句向量编码器（ONNX）。

当前文本特征是 256 维 TF 哈希 + 19 维主题桥，只认字面重合：
实测「最近总是睡不着」与「失眠好几天了」相似度 0.146，与「今天天气不错」
0.134，几乎没有区分力；「和室友关系很僵」与「宿舍相处不太愉快」甚至算出 0。

这里换成语义句向量。模型缺失或依赖不可用时返回 None，调用方自动退回 TF。

分词用 tokenizers（项目 venv 已装），推理只用 onnxruntime，
不需要 transformers / torch。
"""
import os
import sys
import threading
from typing import Dict, List, Optional

import numpy as np

try:
    from tokenizers import Tokenizer
except Exception:
    Tokenizer = None

try:
    import onnxruntime as ort
    ort.disable_telemetry_events()
    ort.set_default_logger_severity(3)
except Exception:
    ort = None

_BASE = os.path.dirname(os.path.dirname(os.path.dirname(os.path.dirname(
    os.path.abspath(__file__)))))
# 可用 HASHING_BGE_MODEL 指定其他变体（如 int8 量化版），
# 切换模型必须重建索引，否则查询码与库码不同源。
DEFAULT_MODEL = os.environ.get(
    "HASHING_BGE_MODEL",
    os.path.join(_BASE, "models", "bge-small-zh.onnx"))
DEFAULT_TOKENIZER = os.path.join(_BASE, "models", "bge-small-zh", "tokenizer.json")
MAX_LEN = 256


class TextEncoder:
    def __init__(self, model_path: str = "", tokenizer_path: str = ""):
        self.model_path = model_path or DEFAULT_MODEL
        self.tokenizer_path = tokenizer_path or DEFAULT_TOKENIZER
        self.session = None
        self.tokenizer = None
        self.dim = 0
        self.available = False
        # ★ 加载失败的原因要可见。此前三个失败点全部静默 return，
        #   调用方只能看到「编码器是 None」，无法判断是依赖缺失、模型文件
        #   丢失还是推理异常 —— 排查时极易误判成算法问题。
        #   实际踩过：换了 Python 环境，onnxruntime/tokenizers 没装，
        #   语义特征悄悄从 531 维掉回 275 维的 tf 后端，九格精度从 0.52 掉到 0.13。
        self.reason = ""
        self._load()

    def _load(self):
        if ort is None or Tokenizer is None:
            missing = []
            if ort is None:
                missing.append("onnxruntime")
            if Tokenizer is None:
                missing.append("tokenizers")
            self.reason = ("缺少依赖 " + "、".join(missing) +
                           "（当前解释器未安装，无法加载 ONNX 语义模型）")
            return
        if not os.path.exists(self.model_path):
            self.reason = f"模型文件不存在: {self.model_path}"
            return
        if not os.path.exists(self.tokenizer_path):
            self.reason = f"分词器文件不存在: {self.tokenizer_path}"
            return
        try:
            options = ort.SessionOptions()
            try:
                threads = int(os.getenv("HASHING_ORT_THREADS", "2"))
            except ValueError:
                threads = 2
            options.intra_op_num_threads = min(max(1, threads), os.cpu_count() or 1)
            self.session = ort.InferenceSession(self.model_path, sess_options=options)
            self.tokenizer = Tokenizer.from_file(self.tokenizer_path)
            self.tokenizer.enable_truncation(max_length=MAX_LEN)
            self.tokenizer.enable_padding(length=None)
            self.dim = int(self.session.get_outputs()[0].shape[-1])
            self.available = True
        except Exception as exc:
            self.session = None
            self.tokenizer = None
            self.available = False
            self.reason = f"加载失败 {type(exc).__name__}: {exc}"

    def encode(self, text: str) -> Optional[List[float]]:
        if not self.available:
            return None
        text = (text or "").strip()
        if not text:
            return None
        try:
            enc = self.tokenizer.encode(text)
            ids = np.array([enc.ids], dtype=np.int64)
            mask = np.array([enc.attention_mask], dtype=np.int64)
            out = self.session.run(None, {"input_ids": ids, "attention_mask": mask})[0][0]
            v = np.asarray(out, dtype=np.float32)
            n = float(np.linalg.norm(v))
            return (v / n).tolist() if n > 1e-9 else v.tolist()
        except Exception:
            return None

    def encode_batch(self, texts: List[str]) -> Optional[np.ndarray]:
        vecs = [self.encode(t) for t in texts]
        if any(v is None for v in vecs):
            return None
        return np.stack(vecs)


_ENCODER = None
_TRIED = False
_WARNED = False


def _warn_unavailable(reason: str) -> None:
    """编码器不可用时打醒目告警（只打一次，避免刷屏）。"""
    global _WARNED
    if _WARNED:
        return
    _WARNED = True
    print("=" * 72, file=sys.stderr)
    print("[HASHING] ⚠ bge 语义编码器不可用：" + (reason or "未知原因"), file=sys.stderr)
    print("[HASHING]   已回退到 tf 后端（256 哈希桶 + 19 主题 = 275 维，只认字面重合）。",
          file=sys.stderr)
    print("[HASHING]   影响：同义改写召不回，检索精度显著下降；"
          "且索引与查询必须同后端，否则码空间不一致、结果全错。", file=sys.stderr)
    print("[HASHING]   处置：确认当前解释器已安装 onnxruntime 与 tokenizers，"
          "且 backend/models/bge-small-zh.onnx 存在，然后重建索引。", file=sys.stderr)
    print("=" * 72, file=sys.stderr)


_LOAD_LOCK = threading.Lock()


def get_text_encoder() -> Optional[TextEncoder]:
    global _ENCODER, _TRIED
    if _TRIED:
        return _ENCODER
    with _LOAD_LOCK:
        if not _TRIED:
            enc = TextEncoder()
            _ENCODER = enc if enc.available else None
            if not enc.available:
                _warn_unavailable(enc.reason)
            _TRIED = True
        return _ENCODER


def status() -> Dict:
    """当前编码器状态，供评测脚本做前置检查（避免静默降级）。"""
    enc = get_text_encoder()
    if enc is not None:
        return {"available": True, "dim": enc.dim, "reason": "",
                "model": enc.model_path}
    probe = TextEncoder()
    return {"available": False, "dim": 0, "reason": probe.reason,
            "model": probe.model_path}
