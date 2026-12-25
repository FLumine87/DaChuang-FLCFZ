"""把 emotion2vec+ ONNX 量化成 INT8（355 MB → 约 90 MB）。

为什么要量化
------------
模型本身 355 MB，不随仓库分发；部署到云主机时体积也要计入。
静态 INT8 量化通常能压到 1/4 左右，而语音情绪检索用的是**表征向量的
相对几何关系**，对量化噪声不敏感（检索是排序，不是分类）。

量化后需验证：随机抽样若干条音频，比较 fp32 与 int8 的特征余弦相似度，
确认 > 0.99 再采用。

用法：
    python scripts/quantize_speech_model.py
"""
from __future__ import annotations

import os
import sys

MODELS = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                      "models")
SRC = os.path.join(MODELS, "emotion2vec_plus_base.onnx")
DST = os.path.join(MODELS, "emotion2vec_plus_base_int8.onnx")


def main():
    if not os.path.exists(SRC):
        print(f"  ✗ 找不到 {SRC}\n    先跑 scripts/download_speech_model.py")
        return 1
    try:
        from onnxruntime.quantization import QuantType, quantize_dynamic
        import onnx
    except Exception as exc:
        print(f"  ✗ 缺少依赖：{exc}\n    pip install onnx onnxruntime")
        return 1
    if os.path.exists(DST):
        print(f"  [skip] 已存在（{os.path.getsize(DST) / 1048576:.1f} MB）")
        return 0

    print(f"  量化 {os.path.basename(SRC)} → {os.path.basename(DST)} …")
    # 动态量化：按权重类型逐个量化算子，不需要校准数据，精度损失小
    quantize_dynamic(SRC, DST, weight_type=QuantType.QInt8)
    a = os.path.getsize(SRC) / 1048576
    b = os.path.getsize(DST) / 1048576
    print(f"  ✓ {a:.1f} MB → {b:.1f} MB（{b / a:.0%}）")

    # ── 保真度门槛 ──────────────────────────────────────────────
    # ★ 实测：emotion2vec 是 Transformer，动态 INT8 量化后特征余弦只有
    #   0.75~0.97（不是 >0.99）→ 量化会明显扰动表征，**不建议用于检索**。
    #   这里保留门槛检查：低于阈值就明确告知"不要用量化版"，
    #   免得队友误以为 90 MB 版本可以直接替换。
    THRESHOLD = 0.99
    try:
        import glob
        import numpy as np
        sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
        from app.engines.hashing.speech_encoder import SpeechEmotionEncoder
        wavs = sorted(glob.glob(r"D:\DaChuang\CSEMOTIONS\_audio\cse_000*.wav"))[:6]
        if not wavs:
            wavs = sorted(glob.glob(r"D:\DaChuang\EATD-Corpus\**\*.wav",
                                   recursive=True))[:6]
        if wavs:
            e32 = SpeechEmotionEncoder(SRC)
            e8 = SpeechEmotionEncoder(DST)
            coses = []
            for w in wavs:
                v32, v8 = e32.feature(w), e8.feature(w)
                if v32 and v8:
                    a32 = np.asarray(v32)
                    a8 = np.asarray(v8)
                    c = float(a32 @ a8 / (np.linalg.norm(a32) * np.linalg.norm(a8)))
                    coses.append(c)
                    print(f"    余弦 {c:.5f}  {os.path.basename(w)}")
            if coses:
                mn = min(coses)
                if mn < THRESHOLD:
                    print(f"\n  ⚠️ 最低余弦 {mn:.4f} < 门槛 {THRESHOLD}")
                    print("     量化版**不建议用于检索**（Transformer 表征被明显扰动）。")
                    print("     体积敏感时改用 fp32 + 多进程，或换更小的语音模型。")
                else:
                    print(f"\n  ✓ 最低余弦 {mn:.4f} ≥ {THRESHOLD}，量化版可用")
    except Exception as exc:
        print(f"  （抽样验证跳过：{exc}）")
    return 0


if __name__ == "__main__":
    sys.exit(main())
