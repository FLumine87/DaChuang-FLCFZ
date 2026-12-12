"""诊断：去共性后为什么「音搜音」为 0，而「文搜音」正常？

怀疑：查询侧现算的特征与库端存的特征不在同一空间
（中心向量没被两边同时应用，或维度/数值不一致）。

做法：取同一条音频
  A) 查询侧：encoder 现算特征 → 过引擎的投影矩阵 → 码
  B) 库端：  语料里存的特征 → 过同一个投影矩阵 → 码
比较两者的汉明距离；再与「另一条不同类别的音频」比较作对照。
"""
import json
import os
import sys
import sqlite3

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import numpy as np

from app.engines import get_hashing_engine
from app.engines.hashing.speech_encoder import get_encoder

DB = 'data/hashing/real_corpus.db'
conn = sqlite3.connect(DB)
rows = conn.execute(
    "select u.record_id, u.themes, u.media_path, u.feature "
    "from units u where u.modality='audio' and u.dataset='CSEMOTIONS' "
    "and u.media_path is not null limit 40").fetchall()
conn.close()

enc = get_encoder()
print(f'  encoder center: {"已加载 " + str(np.asarray(enc.center).shape) if enc and enc.center is not None else "未加载"}')

engine = get_hashing_engine()
engine._do_initialize()
print(f'  引擎 W 通道: {list((engine.model.W or {}).keys())}')

W = (engine.model.W or {}).get('audio@768')
if W is None:
    for k, v in (engine.model.W or {}).items():
        if k.startswith('audio'):
            W = v
            print(f'  → 用通道 {k}（shape {np.asarray(v).shape}）')
            break
if W is None:
    print('  ✗ 引擎里没有音频通道')
    raise SystemExit
W = np.asarray(W)
if W.shape[0] != 768:
    W = W.T


def code_of(vec):
    v = np.asarray(vec, dtype=np.float64)
    n = np.linalg.norm(v)
    if n > 0:
        v = v / n
    c = v @ W if W.shape[0] == v.shape[0] else v @ W.T
    return [1 if x >= 0 else -1 for x in c]


def ham(a, b):
    return sum(1 for x, y in zip(a, b) if x != y)


print()
print('  === 查询侧现算 vs 库端存储：同一条音频 ===')
for rid, th, mp, fjson in rows[:5]:
    q = enc.feature(mp)                     # 查询侧（含减均值）
    s = json.loads(fjson)                   # 库端存储（刷新时已减均值）
    cq, cs = code_of(q), code_of(s)
    # 对照：另一条音频
    other = json.loads(rows[5][3])
    co = code_of(other)
    print(f'  {rid:<14} 同条汉明 {ham(cq, cs):>3} 位   与他人 {ham(cq, co):>3} 位'
          f'   查询向量模长 {float(np.linalg.norm(q)):.4f}'
          f'   库端模长 {float(np.linalg.norm(s)):.4f}')

print()
print('  === 库端特征是否已中心化（首条）===')
s0 = np.asarray(json.loads(rows[0][3]))
q0 = np.asarray(enc.feature(rows[0][2]))
mu = enc.center if enc and enc.center is not None else None
print(f'  库端均值 {s0.mean():+.5f}  查询均值 {q0.mean():+.5f}'
      + (f'  中心向量均值 {np.asarray(mu).mean():+.5f}' if mu is not None else ''))
if mu is not None:
    print(f'  ‖库端 - (查询 - μ)‖ = {np.linalg.norm(s0 - (q0 - mu)):.4f}'
          f'   ‖库端 - 查询‖ = {np.linalg.norm(s0 - q0):.4f}')
