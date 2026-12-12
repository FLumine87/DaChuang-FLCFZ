"""给 quantize_speech_model.py 加保真度门槛检查。

实测：emotion2vec 是 Transformer，动态 INT8 量化后特征余弦只有 0.75~0.97
（不是 >0.99）→ 量化会明显扰动表征，**不建议用于检索**。
保留门槛检查是为了免得队友误以为 90 MB 的量化版可以直接替换 355 MB 的 fp32。
"""
import io
import os

BK = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
P = os.path.join(BK, "scripts", "quantize_speech_model.py")
t = io.open(P, encoding="utf-8", newline="").read()
nl = "\r\n" if "\r\n" in t else "\n"
t = t.replace("\r\n", "\n")

if "THRESHOLD" not in t:
    old = """    # 抽样验证：两条 wav 的特征余弦
    try:
        import numpy as np
        from app.engines.hashing.speech_encoder import SpeechEmotionEncoder
        wavs = []
        for root, _dirs, files in os.walk(r"D:\\DaChuang\\EATD-Corpus"):
            for f in files:
                if f.lower().endswith(".wav"):
                    wavs.append(os.path.join(root, f))
                    if len(wavs) >= 3:
                        break
            if len(wavs) >= 3:
                break
        if wavs:
            e32 = SpeechEmotionEncoder(SRC)
            e8 = SpeechEmotionEncoder(DST)
            for w in wavs:
                v32, v8 = e32.feature(w), e8.feature(w)
                if v32 and v8:
                    a32 = np.asarray(v32)
                    a8 = np.asarray(v8)
                    cos = float(a32 @ a8 / (np.linalg.norm(a32) * np.linalg.norm(a8)))
                    print(f"    余弦 {cos:.5f}  {os.path.basename(w)}")
    except Exception as exc:
        print(f"  （抽样验证跳过：{exc}）")
    return 0"""
    new = '''    # ── 保真度门槛 ──────────────────────────────────────────────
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
        wavs = sorted(glob.glob(r"D:\\DaChuang\\CSEMOTIONS\\_audio\\cse_000*.wav"))[:6]
        if not wavs:
            wavs = sorted(glob.glob(r"D:\\DaChuang\\EATD-Corpus\\**\\*.wav",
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
                    print(f"\\n  ⚠️ 最低余弦 {mn:.4f} < 门槛 {THRESHOLD}")
                    print("     量化版**不建议用于检索**（Transformer 表征被明显扰动）。")
                    print("     体积敏感时改用 fp32 + 多进程，或换更小的语音模型。")
                else:
                    print(f"\\n  ✓ 最低余弦 {mn:.4f} ≥ {THRESHOLD}，量化版可用")
    except Exception as exc:
        print(f"  （抽样验证跳过：{exc}）")
    return 0'''
    assert old in t, "quantize anchor"
    t = t.replace(old, new, 1)
    io.open(P, "w", encoding="utf-8", newline="").write(t.replace("\n", nl))
    print("  ✓ quantize_speech_model 已加保真度门槛")
else:
    print("  · 已有门槛检查")
