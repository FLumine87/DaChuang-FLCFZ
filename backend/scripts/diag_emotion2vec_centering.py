"""诊断：为什么更判别的语音特征反而让码空间变差？

假设：emotion2vec 的 768 维特征里，**所有样本共享一个很强的"共性方向"**
（模型学到的通用语音表征主轴）。判别间隔只有 0.19，但同类/异类的
绝对余弦都在 0.54~0.73 —— 说明特征彼此高度相似。

Gram(X) 会被这个共性方向主导 → 共享码空间被"语音的共性"占满 →
其他模态（文本/图像）的结构被挤掉 → 九格全面下降。

验证：减去全局均值（去共性）后，判别间隔是否变大？Gram 的谱是否更均匀？

用法：python scripts/diag_emotion2vec_centering.py
"""
import sys, os, json, sqlite3, collections
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import numpy as np
from app.engines.hashing.speech_encoder import get_encoder

conn = sqlite3.connect('data/hashing/real_corpus.db')
rows = conn.execute(
    "select u.record_id, u.themes, u.media_path from units u "
    "where u.modality='audio' and u.dataset='CSEMOTIONS' and u.media_path is not null"
).fetchall()
conn.close()

byc = collections.defaultdict(list)
for rid, th, mp in rows:
    for t in json.loads(th or '[]'):
        if t.startswith('情绪-'):
            byc[t].append(mp)

sel = []
for c, v in byc.items():
    sel += v[:10]
print(f'  取 {len(sel)} 条（{len(byc)} 类）')

enc = get_encoder()
feats, tags = [], []
for p in sel:
    v = enc.feature(p)
    if v:
        feats.append(np.asarray(v))
        tags.append(next(t for t in byc if p in byc[t]))
F = np.stack(feats)
print(f'  特征矩阵 {F.shape}')


def cos(a, b):
    return float(a @ b / (np.linalg.norm(a) * np.linalg.norm(b)))


def gap(X, tag_list):
    same, diff = [], []
    for i in range(len(X)):
        for j in range(i + 1, len(X)):
            (same if tag_list[i] == tag_list[j] else diff).append(cos(X[i], X[j]))
    return np.mean(same), np.mean(diff), np.mean(same) - np.mean(diff)


s, d, g = gap(F, tags)
print(f'\n  原始特征        同类 {s:.4f}  异类 {d:.4f}  间隔 {g:.4f}')

# 去全局均值（去共性）
mu = F.mean(axis=0)
Fc = F - mu
s2, d2, g2 = gap(Fc, tags)
print(f'  去全局均值后    同类 {s2:.4f}  异类 {d2:.4f}  间隔 {g2:.4f}'
      f'   ← 间隔变化 {g2 - g:+.4f}')

# 去均值后再 L2 归一化
Fn = Fc / np.maximum(np.linalg.norm(Fc, axis=1, keepdims=True), 1e-9)
s3, d3, g3 = gap(Fn, tags)
print(f'  去均值+归一化   同类 {s3:.4f}  异类 {d3:.4f}  间隔 {g3:.4f}')

# Gram 的谱：能量集中度
for name, X in (('原始', F), ('去均值', Fc)):
    G = X @ X.T
    ev = np.linalg.eigvalsh(G)[::-1]
    ev = np.clip(ev, 0, None)
    tot = ev.sum() or 1.0
    top1 = ev[0] / tot
    top10 = ev[:10].sum() / tot
    # 参与率：有效秩
    p = ev / tot
    p = p[p > 0]
    eff_rank = float(np.exp(-(p * np.log(p)).sum()))
    print(f'\n  {name:<8} Gram 谱: 最大特征值占比 {top1:.3f}  前10占比 {top10:.3f}  '
          f'有效秩 {eff_rank:.1f} / {len(ev)}')
print('\n  → 有效秩越低，说明特征越集中在少数方向（Gram 被共性主导）')
