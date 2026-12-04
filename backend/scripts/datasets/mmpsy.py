"""MMPsy（Mental-Perceiver Dataset）适配器。

数据集背景
----------
来自 arXiv:2408.12088《Mental-Perceiver: Audio-Textual Multimodal Learning
for Mental Health Assessment》的开源数据，MIT 许可。原始采集自广东省 1.5 万余名
中学生（教育部要求的每年心理健康评估），开源 1275 份**完全匿名**数据：

    每人 7~8 段治疗性对话录音（60 秒片段、10 秒重叠），
    逐段配对文本，以及 PHQ-9（抑郁）/ GAD-7（焦虑）两个标准量表的分数与等级。

原始录音因隐私未公开，开源的是**已提取的 mel 频谱特征与 BERT 句向量**
（np_data.zip 分片）以及元数据 wav_select.json。

本适配器当前只做 T1（文本通道）
--------------------------------
只读 wav_select.json（1.8 MB），把每段对话文本作为一条记录落进语料库，
走现有的 bge 语义通道（text@531）。**不引入音频视图**，因此：

    pairing_type 留空 → 这些记录之间只有主题相似度（弱监督），
    没有同源强约束 —— 与 FER2013 图像的情形相同。

等音频分片（audio@mel 通道）就位后，本适配器再扩展成
``same_source_text_audio``，届时逐句对齐的文本↔音频对才能吃到强约束。

主题命名空间
------------
PHQ-9 四档映射为**主标签 + 细粒度标签**两层：

    Normal   → ["SDS-筛查阴性", "PHQ9-正常"]     alert=green
    Mild     → ["SDS-筛查阳性", "PHQ9-轻度"]     alert=yellow
    Moderate → ["SDS-筛查阳性", "PHQ9-中度"]     alert=orange
    Severe   → ["SDS-筛查阳性", "PHQ9-重度"]     alert=red

主标签刻意复用 EATD 的 ``SDS-筛查阴性/阳性``：PHQ-9 与 SDS 都是抑郁筛查量表，
共用标签名才能让两份语料的主题 Jaccard 有交集（跨数据集的主题相似度才能连通）；
若各用各的前缀名，Jaccard 恒为 0，主题弱监督会完全失效。
细粒度 ``PHQ9-*`` 作为第二标签保留数据集内的分级信息。

alert_level 四档（危险/警告/关注/稳定）恰好与 PHQ-9 四档一一对应。
GAD-7 不参与主题计算（避免主题维度翻倍稀释检索），但分数与等级保留在
context / meta 里，需要时可单独取用。
"""
from __future__ import annotations

import json
import os
from typing import Dict, List, Optional, Tuple

from . import base

DATASET_NAME = "MMPsy"

# 主题命名空间模式（环境变量切换，用于消融实验）：
#   shared  （默认）主标签复用 EATD 的「SDS-筛查阴性/阳性」→ 跨数据集主题
#           Jaccard 有交集，MMPsy 会被拉进 EATD 的语义簇
#   isolated 主标签用 MMPsy 专属前缀 → 与主语料主题 Jaccard 恒为 0，
#           只靠特征级关联传导对齐，可验证「同簇不同质」是否为干扰主因
THEME_NS = os.environ.get("MMPsy_THEME_NS", "shared").strip().lower()

# PHQ-9 等级 → (主标签, 细粒度标签, alert_level)
_PHQ9_MAP = {
    "normal":   ("SDS-筛查阴性", "PHQ9-正常", "green"),
    "mild":     ("SDS-筛查阳性", "PHQ9-轻度", "yellow"),
    "moderate": ("SDS-筛查阳性", "PHQ9-中度", "orange"),
    "severe":   ("SDS-筛查阳性", "PHQ9-重度", "red"),
}

# 隔离模式下的主标签（不与任何现有数据集共用）
_PHQ9_MAP_ISOLATED = {
    "normal":   ("PHQ9-筛查阴性", "PHQ9-正常", "green"),
    "mild":     ("PHQ9-筛查阳性", "PHQ9-轻度", "yellow"),
    "moderate": ("PHQ9-筛查阳性", "PHQ9-中度", "orange"),
    "severe":   ("PHQ9-筛查阳性", "PHQ9-重度", "red"),
}

_PHQ9_TABLE = _PHQ9_MAP if THEME_NS == "shared" else _PHQ9_MAP_ISOLATED

# 本适配器产出的记录形态
_META_FILE = "wav_select.json"
# 兼容下载时改过的文件名
_META_ALIASES = ("wav_select.json", "mmpsy_wav_select.json")


def discover(root: str) -> Tuple[Optional[str], List[str]]:
    """定位 wav_select.json。

    root 可以是目录（其下直接有 wav_select.json），也可以是文件本身。
    返回 (meta_path, subjects)；meta_path 为 None 表示没找到。
    """
    if not root:
        return None, []
    cand = None
    if os.path.isfile(root):
        if os.path.basename(root).lower() in _META_ALIASES:
            cand = root
    elif os.path.isdir(root):
        for alias in _META_ALIASES:
            direct = os.path.join(root, alias)
            if os.path.isfile(direct):
                cand = direct
                break
        if cand is None:
            # 允许一层子目录（MMPsy/np_data/ 之类）
            try:
                for name in sorted(os.listdir(root)):
                    for alias in _META_ALIASES:
                        p = os.path.join(root, name, alias)
                        if os.path.isfile(p):
                            cand = p
                            break
                    if cand:
                        break
            except OSError:
                pass
    if cand is None:
        return None, []
    return cand, []


def _load_meta(path: str) -> List[Dict]:
    with open(path, encoding="utf-8") as f:
        data = json.load(f)
    if isinstance(data, dict):
        # 兼容 {"user_id": {...}} 形态
        out = []
        for uid, v in data.items():
            rec = dict(v)
            rec.setdefault("user_id", uid)
            out.append(rec)
        return out
    return list(data)


# ----------------------------------------------------------------- T2：音频通道
# MMPsy 公开的是**已提取的特征**而非原始录音：
#   mel-spectrogram/N.npy    (80, 1800)   80 个 mel bin × 1800 帧
#   sentence_embeddings/N.npy (175, 768)  chinese-bert 的 token 级句向量
#
# 两者的段数逐用户严格相等（1275/1275），因此**同一条记录**既有音频视图
# 也有文本视图，可声明 same_source_text_audio → 进监督矩阵的强约束。
#
# 特征降维（维度决定通道，必须与主语料不同才能独立成通道）：
#   mel   → 帧均值(80) ⊕ 帧标准差(80) = 160 维  → 通道 audio@160
#   文本  → token 均值池化 = 768 维            → 通道 text@768
# 主语料用的是 audio@64(MFCC) 与 text@531(bge)，维度均不同 → 互不干扰。
def _mel_feature(path: str):
    """mel (80, T) → 160 维（帧均值 ⊕ 帧标准差）。"""
    try:
        import numpy as np
    except Exception:
        return None
    try:
        a = np.load(path)
    except Exception:
        return None
    if a.ndim != 2:
        return None
    return [float(x) for x in a.mean(axis=1)] + [float(x) for x in a.std(axis=1)]


def _sent_feature(path: str):
    """chinese-bert token 向量 (T, 768) → 768 维（token 均值池化）。"""
    try:
        import numpy as np
    except Exception:
        return None
    try:
        a = np.load(path)
    except Exception:
        return None
    if a.ndim != 2:
        return None
    return [float(x) for x in a.mean(axis=0)]


def _resolve_np_data_dir(np_root: str) -> str:
    """定位真正存放 user_*/ 的目录。

    下载工具按条目原名落盘（条目名自带 np_data/ 前缀），可能出现
    <root>/np_data/user_1/... 或 <root>/np_data/np_data/user_1/... 两种形态，
    这里自动探测，避免调用方关心目录层级。
    """
    for cand in (os.path.join(np_root, "np_data"),
                 os.path.join(np_root, "np_data", "np_data")):
        if os.path.isdir(cand):
            try:
                if any(n.startswith("user_") for n in os.listdir(cand)):
                    return cand
            except OSError:
                pass
    return os.path.join(np_root, "np_data")


def _load_np_index(np_root: str) -> Dict[str, Dict]:
    """读 np_data.json → {user_id: {"mel": [...], "sent": [...]}}"""
    p = os.path.join(np_root, "np_data.json")
    if not os.path.isfile(p):
        return {}
    with open(p, encoding="utf-8") as f:
        data = json.load(f)
    out: Dict[str, Dict] = {}
    for item in (data if isinstance(data, list) else [data]):
        if not isinstance(item, dict):
            continue
        for uid, v in item.items():
            out[uid] = {
                "mel": list(v.get("mel-spectrogram") or []),
                "sent": list(v.get("sentence_embeddings") or []),
            }
    return out


def build_t2(root: str, rng, records_per_class=None, sample_max=None, **kw) -> Dict:
    """T2：接入音频通道（真同源）。

    每条记录 = 一个音频段：文本视图（chinese-bert 768 维）+ 音频视图（mel 160 维），
    两者声明为 same_source_text_audio → 监督矩阵里吃强约束 λ_strong。

    段与文本的对应：np_data 的音频按 60 秒切片、10 秒重叠切分，粒度比
    wav_select.json 的整段对话更细，两者段数不一致（音频均 2.3 段 / 文本均 7.4 段，
    且存在音频段数多于文本段数的用户），故**按序号取前 min(段数) 对齐**，
    只保留有音频的段以保证每条记录都有同源伙伴。
    """
    meta_path, _ = discover(root)
    if not meta_path:
        return {"records": [], "units": [], "queries": [], "root": root,
                "meta": {"dataset_name": DATASET_NAME, "skipped": "wav_select.json not found"}}
    np_root = os.path.dirname(meta_path)
    np_index = _load_np_index(np_root)
    np_data_dir = _resolve_np_data_dir(np_root)
    if not np_index:
        return {"records": [], "units": [], "queries": [], "root": root,
                "meta": {"dataset_name": DATASET_NAME, "skipped": "np_data.json not found"}}

    users = {str(u.get("user_id")): u for u in _load_meta(meta_path)}

    records: List[Dict] = []
    units: List[Dict] = []
    stats = {"aligned": 0, "no_audio": 0, "feat_fail": 0}

    for uid in sorted(np_index, key=lambda x: int(x.split("_")[1]) if "_" in x else 0):
        u = users.get(uid)
        if not u:
            continue
        mel_list = np_index[uid]["mel"]
        sent_list = np_index[uid]["sent"]
        n = min(len(mel_list), len(sent_list))
        if n == 0:
            stats["no_audio"] += 1
            continue
        phq = u.get("phq-label") or {}
        gad = u.get("gad-label") or {}
        phq_level = str(phq.get("level") or "").strip().lower()
        phq_score = phq.get("score")
        gad_level = str(gad.get("level") or "").strip().lower()
        gad_score = gad.get("score")
        main_tag, fine_tag, level = _PHQ9_TABLE.get(
            phq_level, ("SDS-筛查阳性", "PHQ9-未分级", "unknown"))
        themes = [main_tag, fine_tag]

        # 文本按 wav 序号顺序，与音频段序号对齐
        audios = u.get("audios") or {}
        texts = [texts for _, texts in sorted(audios.items())]
        n = min(n, len(texts))

        for i in range(n):
            mel_path = os.path.join(np_data_dir, mel_list[i].replace("/", os.sep))
            sent_path = os.path.join(np_data_dir, sent_list[i].replace("/", os.sep))
            text = (texts[i] or "").strip()
            if not text:
                continue
            afeat = _mel_feature(mel_path)
            tfeat = _sent_feature(sent_path)
            if afeat is None or tfeat is None:
                stats["feat_fail"] += 1
                continue

            rid = f"MMPsy-{uid}-a{i:02d}"
            idx = len(records) + 1
            created, win = base.simulated_created(idx)
            ctx = (f"MMPsy {uid} 音频段{i}｜PHQ-9 {phq_score}（{phq_level or '未知'}）"
                   f"｜GAD-7 {gad_score}（{gad_level or '未知'}）｜"
                   f"中学生治疗性对话，同源文本+语音片段，自评筛查参考")

            rec = {
                "record_id": rid,
                "label": f"phq9:{phq_level or 'unknown'}",
                "themes": list(themes),
                "emotion_label": None,
                "screening_label": phq_level or "unknown",
                "label_source": "MMPsy/PHQ-9",
                "label_validity": "self_report_screening",
                # ★ 真同源：同一段对话的文本与语音片段
                "pairing_type": "same_source_text_audio",
                "screening_usable": phq_level in _PHQ9_TABLE,
                "severity": phq_score if isinstance(phq_score, (int, float)) else 0,
                "alert_level": level,
                "created_at": created, "window": win,
                "context": ctx,
                "entry": text,
                "content": text,
            }
            records.append(rec)

            # 文本单元：预存 chinese-bert 768 维 → 通道 text@768
            tu = base.make_text_unit(
                rid, text, themes, level, created, win, DATASET_NAME,
                entry=text, context=ctx)
            tu["feature"] = tfeat
            tu["meta"] = {**(tu.get("meta") or {}), **{
                "audio_file": mel_list[i], "user_id": uid,
                "phq9_score": phq_score, "phq9_level": phq_level,
                "gad7_score": gad_score, "gad7_level": gad_level,
                "feature_backend": "chinese-bert-wwm-ext (768) mean-pool",
            }}
            units.append(tu)

            # 音频单元：预存 mel 统计 160 维 → 通道 audio@160
            au = {
                "unit_id": f"{rid}-aud", "record_id": rid, "modality": "audio",
                "content": f"MMPsy {uid} 音频段{i}（mel 频谱 80bin×1800帧）",
                "themes": list(themes), "alert_level": level,
                "created_at": created, "window": win,
                "media_path": mel_path, "media_kind": "mel_spectrogram",
                "feature": afeat, "dataset": DATASET_NAME,
                "meta": {"user_id": uid, "seg": i,
                         "mel_shape": "80x1800",
                         "feature_backend": "mel mean+std (160)"},
            }
            units.append(au)
            stats["aligned"] += 1

    # 采样（按用户保序，保留 PHQ-9 分布）
    if sample_max and len(records) > sample_max:
        keep = set()
        by_level: Dict[str, List[Dict]] = {}
        for r in records:
            by_level.setdefault(r["screening_label"], []).append(r)
        total = len(records)
        for lvl, group in by_level.items():
            k = max(1, int(sample_max * len(group) / total))
            for r in base.balanced_sample(group, min(k, len(group)), rng,
                                         key=lambda x: x["record_id"])[:k]:
                keep.add(r["record_id"])
        records = [r for r in records if r["record_id"] in keep]
        units = [u for u in units if u["record_id"] in keep]

    base.attach_units(records, units)
    record_by_id = {r["record_id"]: r for r in records}
    for unit in units:
        unit["meta"] = {**(unit.get("meta") or {}), **{
            key: record_by_id[unit["record_id"]][key] for key in (
                "emotion_label", "screening_label", "label_source",
                "label_validity", "pairing_type", "screening_usable")}}

    queries = base.build_queries(records, rng, kw.get("num_queries", 0))
    dist: Dict[str, int] = {}
    for r in records:
        dist[r["screening_label"]] = dist.get(r["screening_label"], 0) + 1

    return {
        "records": records, "units": units, "queries": queries,
        "root": np_root,
        "meta": {
            "dataset_name": DATASET_NAME,
            "segments": len(records),
            "phq9_distribution": dist,
            "align_stats": stats,
            "pairing": ("same_source_text_audio (真同源): 每段对话的文本与 "
                        "chinese-bert 句向量、mel 频谱片段一一对应"),
            "channels": {"text": "text@768 (chinese-bert 均值池化)",
                         "audio": "audio@160 (mel 帧均值⊕标准差)"},
            "note": ("np_data 的音频按 60 秒切片、10 秒重叠切分，粒度比 "
                     "wav_select.json 的整段对话更细；按序号取前 min(段数) 对齐，"
                     "只保留有音频的段，确保每条记录都有同源伙伴"),
        },
    }


def build(root: str, rng, records_per_class=None, sample_max=None, **kw) -> Dict:
    meta_path, _ = discover(root)
    if not meta_path:
        return {"records": [], "units": [], "queries": [], "root": root,
                "meta": {"dataset_name": DATASET_NAME, "skipped": "wav_select.json not found"}}

    users = _load_meta(meta_path)

    # 把每个用户的每段对话摊平成一条记录（文本视图）
    items = []
    for u in users:
        uid = str(u.get("user_id") or "?")
        phq = u.get("phq-label") or {}
        gad = u.get("gad-label") or {}
        phq_level = str(phq.get("level") or "").strip().lower()
        phq_score = phq.get("score")
        gad_level = str(gad.get("level") or "").strip().lower()
        gad_score = gad.get("score")
        audios = u.get("audios") or {}
        for seg_no, (fname, text) in enumerate(sorted(audios.items()), start=1):
            text = (text or "").strip()
            if not text:
                continue
            items.append({
                "uid": uid, "seg": seg_no, "fname": fname, "text": text,
                "phq_level": phq_level, "phq_score": phq_score,
                "gad_level": gad_level, "gad_score": gad_score,
            })

    # 分层采样：保持 PHQ-9 四档的原始比例，避免采样把分布带偏
    if sample_max and len(items) > sample_max:
        by_level: Dict[str, List[Dict]] = {}
        for it in items:
            by_level.setdefault(it["phq_level"] or "unknown", []).append(it)
        total = len(items)
        chosen: List[Dict] = []
        for lvl, group in by_level.items():
            k = int(sample_max * len(group) / total)
            k = max(1, k) if sample_max >= len(by_level) else k
            picked = base.balanced_sample(group, min(k, len(group)), rng,
                                         key=lambda x: x["fname"])
            chosen.extend(picked)
        # 补齐差额（分层取整可能少几条）
        if len(chosen) < sample_max:
            rest = [x for x in items if x not in chosen]
            chosen.extend(base.balanced_sample(rest, sample_max - len(chosen), rng,
                                               key=lambda x: x["fname"]))
        items = chosen[:sample_max]

    records: List[Dict] = []
    units: List[Dict] = []
    for idx, it in enumerate(items, start=1):
        rid = f"MMPsy-{it['uid']}-{it['seg']:02d}"
        main_tag, fine_tag, level = _PHQ9_TABLE.get(
            it["phq_level"], ("SDS-筛查阳性", "PHQ9-未分级", "unknown"))
        themes = [main_tag, fine_tag]
        sev = it["phq_score"] if isinstance(it["phq_score"], (int, float)) else 0
        ctx = (f"MMPsy {it['uid']} 第{it['seg']}段｜PHQ-9 {it['phq_score']}"
               f"（{it['phq_level'] or '未知'}）｜GAD-7 {it['gad_score']}"
               f"（{it['gad_level'] or '未知'}）｜中学生治疗性对话，自评筛查参考")
        created, win = base.simulated_created(idx)

        rec = {
            "record_id": rid,
            "label": f"phq9:{it['phq_level'] or 'unknown'}",
            "themes": list(themes),
            "emotion_label": None,
            "screening_label": it["phq_level"] or "unknown",
            "label_source": "MMPsy/PHQ-9",
            "label_validity": "self_report_screening",
            # T1 阶段只有文本视图，不声明同源对（否则会声明出并不存在的音频伙伴）
            "pairing_type": "",
            "screening_usable": it["phq_level"] in _PHQ9_TABLE,
            "severity": sev,
            "alert_level": level,
            "created_at": created, "window": win,
            "context": ctx,
            "entry": it["text"],
            "content": it["text"],
        }
        records.append(rec)

        tu = base.make_text_unit(
            rid, it["text"], themes, level, created, win, DATASET_NAME,
            entry=it["text"], context=ctx)
        # 记住原始音频文件名与量表，供后续接 audio@mel 时按名对齐
        tu["meta"] = {**(tu.get("meta") or {}), **{
            "audio_file": it["fname"], "user_id": it["uid"],
            "phq9_score": it["phq_score"], "phq9_level": it["phq_level"],
            "gad7_score": it["gad_score"], "gad7_level": it["gad_level"],
        }}
        units.append(tu)

    base.attach_units(records, units)
    record_by_id = {r["record_id"]: r for r in records}
    for unit in units:
        unit["meta"] = {**(unit.get("meta") or {}), **{
            key: record_by_id[unit["record_id"]][key] for key in (
                "emotion_label", "screening_label", "label_source",
                "label_validity", "pairing_type", "screening_usable")}}

    queries = base.build_queries(records, rng, kw.get("num_queries", 120))

    n_users = len({it["uid"] for it in items})
    dist: Dict[str, int] = {}
    for it in items:
        dist[it["phq_level"] or "unknown"] = dist.get(it["phq_level"] or "unknown", 0) + 1

    return {
        "records": records, "units": units, "queries": queries,
        "root": os.path.dirname(meta_path) or root,
        "meta": {
            "dataset_name": DATASET_NAME,
            "subjects": n_users,
            "segments": len(items),
            "phq9_distribution": dist,
            "pairing": ("text only (T1); np_data mel features not linked yet, "
                        "so no same_source pair is declared"),
            "label_rule": ("PHQ-9 level -> alert_level green/yellow/orange/red; "
                           "main tag reuses EATD's SDS-筛查± for cross-dataset "
                           "theme overlap, fine tag PHQ9-* keeps grading detail"),
            "theme_ns": THEME_NS,
            "note": ("1 record = 1 student x 1 conversation turn; "
                     "GAD-7 kept in meta/context but not used as a theme"),
        },
    }
