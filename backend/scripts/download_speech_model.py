"""下载语音情绪模型（emotion2vec+ base，ONNX）。

为什么要单独下载
----------------
语料的语音通道此前是 64 维手工 MFCC 统计量；图像通道换成 MobileNetV2-FER
1280 维后，图搜图 mAP 从 0.1455 提升到 0.4521（3.1 倍）。语音要拿到同量级
的收益，得用深度特征 —— 这里用 emotion2vec+（ACL 2024，中文语音情绪自监督
预训练），输出 768 维帧级情绪表征，并附带 9 类情绪分类头。

模型 355 MB，不随仓库分发（backend/.gitignore 已忽略）。
体积敏感时可用 quantize_speech_model.py 生成 INT8 量化版（约 90 MB）。

用法：
    python scripts/download_speech_model.py
    python scripts/download_speech_model.py --int8     # 下载后直接量化
    python scripts/download_speech_model.py --mirror https://huggingface.co
"""
from __future__ import annotations

import argparse
import os
import sys
import time
import urllib.request

REPO_ID = "pankotaro/emotion2vec-plus-base-onnx"
FILES = ("emotion2vec_plus_base.onnx", "emotion2vec_head.json")
MIRRORS = {
    "hf-mirror": "https://hf-mirror.com",
    "hf": "https://huggingface.co",
}


def download(url: str, dst: str) -> int:
    req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
    t0 = time.time()
    with urllib.request.urlopen(req, timeout=120) as r, open(dst, "wb") as f:
        total = int(r.headers.get("Content-Length", 0))
        got, last = 0, 0
        while True:
            b = r.read(1 << 20)
            if not b:
                break
            f.write(b)
            got += len(b)
            if got - last > 40 * 1048576:
                last = got
                pct = (got / total * 100) if total else 0
                print(f"    {got / 1048576:.0f}/{total / 1048576:.0f} MB "
                      f"({pct:.0f}%) {got / 1048576 / (time.time() - t0):.1f} MB/s",
                      flush=True)
    return got


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--dest", default=os.path.join(
        os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "models"))
    ap.add_argument("--mirror", default="hf-mirror",
                    choices=list(MIRRORS) + ["custom"])
    ap.add_argument("--base", default="", help="自定义源前缀（配合 --mirror custom）")
    ap.add_argument("--int8", action="store_true", help="下载后生成 INT8 量化版")
    args = ap.parse_args()

    base = args.base or MIRRORS.get(args.mirror, MIRRORS["hf-mirror"])
    os.makedirs(args.dest, exist_ok=True)
    print(f"模型源：{base}/{REPO_ID}")

    for fn in FILES:
        dst = os.path.join(args.dest, fn)
        if os.path.exists(dst) and os.path.getsize(dst) > 0:
            print(f"  [skip] {fn} 已存在（{os.path.getsize(dst) / 1048576:.1f} MB）")
            continue
        url = f"{base}/{REPO_ID}/resolve/main/{fn}"
        print(f"  下载 {fn} …")
        try:
            n = download(url, dst)
            print(f"    ✓ {n / 1048576:.1f} MB")
        except Exception as exc:
            print(f"    ✗ 失败：{type(exc).__name__}: {exc}")
            print(f"       可手动下载后放到 {dst}")
            print(f"       国内镜像：{MIRRORS['hf-mirror']}/{REPO_ID}/resolve/main/{fn}")
            return 1

    if args.int8:
        print("\n生成 INT8 量化版 …")
        sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
        import quantize_speech_model
        quantize_speech_model.main()

    print("\n完成。模型位置：", args.dest)
    return 0


if __name__ == "__main__":
    sys.exit(main())
