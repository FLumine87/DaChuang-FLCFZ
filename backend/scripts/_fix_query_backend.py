"""修：查询侧音频后端必须由「库端实际通道维度」决定，而不是 config。

问题
----
config 里 HASHING_AUDIO_FEATURE 默认是 mfcc（64 维），而语料库里可能存的是
emotion2vec 的 768 维 → 查询侧抽 64 维、库端是 768 维 → 维度不匹配 →
_resolve_channels 找不到通道 → **静默退回文本编码器**，
于是「音搜音」实际变成「拿文件路径当文本查」，精度直接掉到 0。

实测：去共性版九格里 音搜音 = 0.0000，而文搜音 = 0.4144（库端是好的）——
正是这个错配的特征。

修法
----
查询侧按**库里实际存在的 audio 通道维度**来挑后端：
    库里有 audio@768 → 用 emotion2vec
    库里有 audio@64  → 用 mfcc
两者都有 → 以 config 为准（并告警）。
这样无论 config 怎么配、语料是哪个版本刷的，查询码与库码都同源。
"""
import io
import os

BK = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

# ── ① real_features.audio_feature 支持指定后端 ───────────────────────
P = os.path.join(BK, "app", "engines", "hashing", "real_features.py")
t = io.open(P, encoding="utf-8", newline="").read()
nl = "\r\n" if "\r\n" in t else "\n"
t = t.replace("\r\n", "\n")

if "backend=None" not in t:
    old = """def audio_feature(path):
    \"\"\"语音文件 -> 特征向量；失败返回 None。"""
    new = """def audio_feature(path, backend=None):
    \"\"\"语音文件 -> 特征向量；失败返回 None。

    backend：显式指定后端（'mfcc' / 'emotion2vec'）；None 时读 config。
    查询侧应传入**与库端一致**的后端（见 engine 的 _audio_backend_for_query）。"""
    assert old in t, "rf sig"
    t = t.replace(old, new, 1)

    old = """    try:
        from app.config import settings
        backend = str(getattr(settings, "HASHING_AUDIO_FEATURE", "mfcc")).lower()
    except Exception:
        backend = "mfcc\""""
    new = """    if backend is None:
        try:
            from app.config import settings
            backend = str(getattr(settings, "HASHING_AUDIO_FEATURE", "mfcc")).lower()
        except Exception:
            backend = "mfcc"
    else:
        backend = str(backend).lower()"""
    assert old in t, "rf backend"
    t = t.replace(old, new, 1)
    io.open(P, "w", encoding="utf-8", newline="").write(t.replace("\n", nl))
    print("  ✓ real_features.audio_feature 支持指定后端")
else:
    print("  · real_features 已支持指定后端")

# ── ② engine：按库端通道维度选后端 ──────────────────────────────────
P2 = os.path.join(BK, "app", "engines", "hashing", "engine.py")
t2 = io.open(P2, encoding="utf-8", newline="").read()
nl2 = "\r\n" if "\r\n" in t2 else "\n"
t2 = t2.replace("\r\n", "\n")

if "_audio_backend_for_query" not in t2:
    # ②a 新增方法
    old = """    def _extract_query_features(self, data: Any, modality: str,"""
    new = '''    def _audio_backend_for_query(self) -> str:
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

    def _extract_query_features(self, data: Any, modality: str,'''
    assert old in t2, "engine method anchor"
    t2 = t2.replace(old, new, 1)

    # ②b 调用处传入后端
    old2 = """                 else RF.audio_feature(src) if modality == "audio" and src else None)"""
    new2 = """                 else RF.audio_feature(src, self._audio_backend_for_query())
                      if modality == "audio" and src else None)"""
    assert old2 in t2, "engine call anchor"
    t2 = t2.replace(old2, new2, 1)

    io.open(P2, "w", encoding="utf-8", newline="").write(t2.replace("\n", nl2))
    print("  ✓ engine._audio_backend_for_query 已加，查询侧后端按库端维度选")
else:
    print("  · engine 已有 _audio_backend_for_query")
