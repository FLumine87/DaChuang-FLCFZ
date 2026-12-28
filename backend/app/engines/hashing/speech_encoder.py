"""语音情绪特征编码器（emotion2vec+ base，ONNX）。

与 fer_encoder.py 同构：ONNX 推理 + 缺模型时优雅降级。

为什么用深度语音特征
--------------------
图像通道已经验证过一次：手工 HOG 192 维 → MobileNetV2-FER 1280 维，
图搜图 0.1455 → 0.4521（3.1 倍）。语音通道此前是 64 维手工 MFCC 统计量，
把频谱包络和帧间协方差都丢了，手工增强（418 维）实测只 +1 个点 ——
说明手工统计量已经榨干，要提必须上深度特征。

emotion2vec+ 是 ACL 2024 的中文语音情绪自监督预训练模型
（emotion2vec: Self-Supervised Pre-Training for Speech Emotion
Representation），输出帧级 768 维情绪表征，附带 9 类情绪线性分类头
（angry/disgusted/fearful/happy/neutral/sad/surprised/unknown/other）——
与 CSEMOTIONS 的七类情绪几乎一一对应，因此除了当检索特征，
它的分类概率还能作为**额外的监督信号**。

接口
----
    feature(path) -> List[float] | None
        768 维：帧级特征按时间轴均值池化后 L2 归一化。

    emotion_probs(path) -> Dict[str, float] | None
        9 类情绪的后验概率（用于监督信号增强）。

预处理
------
    16 kHz 单声道 float32，值域 [-1, 1]，形状 (1, N)。
    非 16 kHz 的输入用线性插值重采样（无 scipy/librosa 依赖）。
"""
from __future__ import annotations

import json
import os
import wave
from typing import Dict, List, Optional

import numpy as np

try:
    import onnxruntime as ort
    ort.disable_telemetry_events()
    ort.set_default_logger_severity(3)
except Exception:
    ort = None

_BACKEND = os.path.join(
    os.path.dirname(os.path.dirname(os.path.dirname(os.path.dirname(
        os.path.abspath(__file__))))), "models")
_MODEL = os.path.join(_BACKEND, "emotion2vec_plus_base.onnx")
_HEAD = os.path.join(_BACKEND, "emotion2vec_head.json")
# 语料级中心向量：查询时必须减同一个均值，否则查询与库码不在同一空间
_CENTER = os.path.join(_BACKEND, "audio_feature_center.npy")

_SESSIONS: dict = {}


def _read_wav_mono16k(path: str) -> Optional[np.ndarray]:
    """读 wav → 16 kHz 单声道 float32，值域归一到 [-1, 1]。"""
    try:
        with wave.open(path, "rb") as wf:
            n_ch = wf.getnchannels()
            sw = wf.getsampwidth()
            sr = wf.getframerate()
            raw = wf.readframes(wf.getnframes())
    except Exception:
        return None
    if sw == 2:
        x = np.frombuffer(raw, dtype=np.int16).astype(np.float32) / 32768.0
    elif sw == 4:
        x = np.frombuffer(raw, dtype=np.int32).astype(np.float32) / 2147483648.0
    elif sw == 1:
        x = (np.frombuffer(raw, dtype=np.uint8).astype(np.float32) - 128.0) / 128.0
    else:
        return None
    if n_ch > 1:
        x = x.reshape(-1, n_ch).mean(axis=1)
    if sr != 16000 and len(x) > 1:
        # 线性插值重采样（避免引入 scipy/librosa 依赖）
        n_out = max(1, int(round(len(x) * 16000.0 / sr)))
        xi = np.linspace(0.0, len(x) - 1, num=n_out, dtype=np.float64)
        x = np.interp(xi, np.arange(len(x), dtype=np.float64),
                      x).astype(np.float32)
    return x


class SpeechEmotionEncoder:
    """emotion2vec+ 语音情绪特征编码器。

    max_seconds：截断长度。emotion2vec 是 Transformer，注意力是 O(L²)，
    22 秒的音频比 10 秒慢 4~5 倍。而**情绪信息基本在前 10 秒表达完**
    （EATD/CSEM 的朗读片段情绪标签是整段的），故默认截断到 10 秒。
    设 0 表示不截断。
    """

    def __init__(self, model_path: str = "", head_path: str = "",
                 max_seconds: float = 10.0):
        self.model_path = model_path or _MODEL
        self.head_path = head_path or _HEAD
        self.session = None
        self.input_name = ""
        self.provider = "?"
        self.max_seconds = float(max_seconds)
        self.center = None
        self.head = None
        self.available = False
        self._load()

    def _load(self):
        if ort is None or not os.path.exists(self.model_path):
            return
        sess = _SESSIONS.get(self.model_path)
        if sess is None:
            # 优先 GPU：emotion2vec 是 Transformer，CPU 上单条约 0.45 s，
            # 全量 4600 条要 35 分钟；GPU 上快一个量级。
            # 没有 onnxruntime-gpu 或没 CUDA 时自动退回 CPU。
            opts = ort.SessionOptions()
            # ★ 多进程下必须关掉 CPU memory arena：
            #   BFC Arena 会给每个进程预留一大块内存，8 个进程同时跑
            #   355 MB 的 Transformer 会直接 "AllocateRawInternal Failed to
            #   allocate memory"（实测 8 进程刷全量只有 373/4646 成功）。
            #   关掉后按需分配，多进程才稳。
            opts.enable_cpu_mem_arena = False
            opts.enable_mem_pattern = False
            # 单线程即可：并行度靠多进程提供，ORT 内部再开线程只会互相抢核。
            opts.intra_op_num_threads = 1
            providers = []
            try:
                avail = ort.get_available_providers()
                if "CUDAExecutionProvider" in avail:
                    providers.append("CUDAExecutionProvider")
                providers.append("CPUExecutionProvider")
            except Exception:
                providers = ["CPUExecutionProvider"]
            try:
                sess = ort.InferenceSession(self.model_path, opts,
                                            providers=providers)
            except Exception:
                try:
                    sess = ort.InferenceSession(self.model_path, opts,
                                                providers=["CPUExecutionProvider"])
                except Exception:
                    return
            _SESSIONS[self.model_path] = sess
        self.session = sess
        self.input_name = sess.get_inputs()[0].name
        try:
            self.provider = sess.get_providers()[0]
        except Exception:
            self.provider = "?"
        if os.path.exists(self.head_path):
            try:
                with open(self.head_path, encoding="utf-8") as f:
                    self.head = json.load(f)
            except Exception:
                self.head = None
        # 语料级中心向量（若存在）
        if os.path.exists(_CENTER):
            try:
                self.center = np.load(_CENTER).astype(np.float32)
            except Exception:
                self.center = None
        self.available = True

    # ── 底层 ──
    def _frames(self, path: str) -> Optional[np.ndarray]:
        """返回帧级特征 (T, 768)。"""
        if not self.available:
            return None
        x = _read_wav_mono16k(path)
        if x is None or len(x) < 400:
            return None
        if self.max_seconds > 0 and len(x) > int(self.max_seconds * 16000):
            x = x[:int(self.max_seconds * 16000)]
        try:
            out = self.session.run(None, {self.input_name: x.reshape(1, -1)})[0]
            a = np.asarray(out, dtype=np.float32)
            if a.ndim == 3:
                a = a[0]
            if a.ndim != 2 or a.shape[0] == 0:
                return None
            return a
        except Exception:
            return None

    # ── 对外 ──
    def feature(self, path: str) -> Optional[List[float]]:
        """768 维情绪表征（帧级均值池化 + L2 归一化）。"""
        fr = self._frames(path)
        if fr is None:
            return None
        v = fr.mean(axis=0)
        # ★ 去全局均值：去掉「语音共性方向」，只留判别成分。
        #   见本文件顶部说明（实测九格 0.4043 → 0.3424 的根因与解法）。
        if self.center is not None and self.center.shape == v.shape:
            v = v - self.center
        n = float(np.linalg.norm(v))
        if n > 0:
            v = v / n
        return [float(x) for x in v]

    def emotion_probs(self, path: str) -> Optional[Dict[str, float]]:
        """9 类情绪后验概率（mean-pool → 线性头 → softmax）。"""
        fr = self._frames(path)
        if fr is None or not self.head:
            return None
        try:
            W = np.asarray(self.head["weight"], dtype=np.float32)
            B = np.asarray(self.head["bias"], dtype=np.float32)
            pooled = fr.mean(axis=0)
            logits = W @ pooled + B
            e = np.exp(logits - logits.max())
            p = e / e.sum()
            return {lb: float(v) for lb, v in zip(self.head["labels"], p)}
        except Exception:
            return None


_ENC = None


def get_encoder(model_path: str = "") -> Optional[SpeechEmotionEncoder]:
    global _ENC
    if _ENC is None:
        enc = SpeechEmotionEncoder(model_path)
        if not enc.available:
            return None
        _ENC = enc
    return _ENC
