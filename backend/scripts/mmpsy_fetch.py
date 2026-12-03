"""按需从 MMPsy 的分卷 zip 中取条目（HTTP Range），不落地整包。

背景
----
np_data.zip 被切成 .001~.005 五个分卷，中央目录（ZIP64）在最后一卷尾部。
缺任何一卷都解不开，所以「只下 .001」这条路走不通。

但中央目录里每个条目都带**全局偏移 + 压缩后大小 + 原始大小**，
于是可以只下载需要的那些字节区间，逐条解压成 .npy：

    全局 offset → 本地文件头(30B + name + extra) → 压缩数据
    → zlib.decompress(raw, -15) → 写盘

跨分卷边界的条目分两次 Range 取再拼接。

用法
----
    python scripts/mmpsy_fetch.py --out D:/DaChuang/MMPsy/np_data \\
        --users 400 --kinds mel,sentence
"""
from __future__ import annotations

import argparse
import json
import os
import re
import struct
import sys
import time
import urllib.request
import zlib
from concurrent.futures import ThreadPoolExecutor

BASE = "https://shuyeit.oss-cn-guangzhou.aliyuncs.com/Mmpsy_OpenData/data/"
PARTS = [f"np_data.zip.{i:03d}" for i in range(1, 6)]
UA = {"User-Agent": "Mozilla/5.0"}


# ----------------------------------------------------------------- HTTP
def _http(req, timeout=120):
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return r.read()


def head_len(part: str) -> int:
    req = urllib.request.Request(BASE + part, method="HEAD", headers=UA)
    with urllib.request.urlopen(req, timeout=30) as r:
        return int(r.headers["Content-Length"])


def range_get(part: str, start: int, end: int) -> bytes:
    """取分卷内 [start, end] 闭区间。"""
    req = urllib.request.Request(
        BASE + part, headers={**UA, "Range": f"bytes={start}-{end}"})
    return _http(req)


# ----------------------------------------------------------------- 索引
def build_index(cache: str = "mmpsy_index.json") -> dict:
    """读中央目录，得到条目列表与分卷边界。"""
    if os.path.exists(cache):
        with open(cache, encoding="utf-8") as f:
            return json.load(f)
    lens = [head_len(p) for p in PARTS]
    starts, acc = [], 0
    for L in lens:
        starts.append(acc)
        acc += L
    total = acc

    def where(off):
        for i, (s, L) in enumerate(zip(starts, lens)):
            if s <= off < s + L:
                return i, off - s
        return None, None

    # 中央目录在最后一卷尾部
    tail = range_get(PARTS[-1], lens[-1] - 65536, lens[-1] - 1)
    z64 = tail.rfind(b"PK\x06\x06")
    if z64 < 0:
        raise RuntimeError("未找到 ZIP64 EOCD 记录")
    cdsize, cdoff = struct.unpack("<QQ", tail[z64 + 40:z64 + 56])
    idx, local = where(cdoff)
    if idx is None:
        raise RuntimeError("中央目录偏移不在任何分卷内")
    cd = range_get(PARTS[idx], local, local + cdsize - 1)

    off, entries = 0, []
    while off + 46 <= len(cd) and cd[off:off + 4] == b"PK\x01\x02":
        nlen, elen, clen = struct.unpack("<HHH", cd[off + 28:off + 34])
        csize, usize = struct.unpack("<II", cd[off + 20:off + 28])
        lho = struct.unpack("<I", cd[off + 42:off + 46])[0]
        name = cd[off + 46:off + 46 + nlen].decode("utf-8", "replace")
        extra = cd[off + 46 + nlen:off + 46 + nlen + elen]
        # ★ ZIP64 扩展字段：整包 22.43 GB > 4 GB，ZIP32 的 4 字节 offset
        #   字段会写成哨兵值 0xFFFFFFFF，真实值在 extra 里(header id 0x0001)。
        #   不解析就会拿着 0xFFFFFFFF 去读 → 拿到压缩数据而不是文件头。
        if 0xFFFFFFFF in (lho, csize, usize):
            p, z = 0, None
            while p + 4 <= len(extra):
                hid, hsz = struct.unpack("<HH", extra[p:p + 4])
                body = extra[p + 4:p + 4 + hsz]
                if hid == 0x0001:                 # ZIP64 extended information
                    q = 0
                    if usize == 0xFFFFFFFF and q + 8 <= len(body):
                        usize = struct.unpack("<Q", body[q:q + 8])[0]; q += 8
                    if csize == 0xFFFFFFFF and q + 8 <= len(body):
                        csize = struct.unpack("<Q", body[q:q + 8])[0]; q += 8
                    if lho == 0xFFFFFFFF and q + 8 <= len(body):
                        lho = struct.unpack("<Q", body[q:q + 8])[0]; q += 8
                    z = True
                    break
                p += 4 + hsz
            if not z:
                raise RuntimeError(f"{name} 的 ZIP64 扩展字段缺失，无法定位偏移")
        entries.append({"n": name, "c": csize, "u": usize, "o": lho})
        off += 46 + nlen + elen + clen
    data = {"entries": entries, "starts": starts, "lens": lens, "parts": PARTS,
            "total": total}
    with open(cache, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False)
    return data


def _read_global(idx: dict, gstart: int, glen: int) -> bytes:
    """读全局 [gstart, gstart+glen) 的字节，跨分卷时拼接。"""
    parts, starts, lens = idx["parts"], idx["starts"], idx["lens"]
    out = bytearray()
    pos = gstart
    remaining = glen
    while remaining > 0:
        for i, (s, L) in enumerate(zip(starts, lens)):
            if s <= pos < s + L:
                local = pos - s
                take = min(remaining, L - local)
                out += range_get(parts[i], local, local + take - 1)
                pos += take
                remaining -= take
                break
        else:
            raise RuntimeError(f"全局偏移 {pos} 不在任何分卷内")
    return bytes(out)


def _fetch_entry(idx: dict, e: dict) -> bytes:
    """取一个条目的原始内容（解压后）。"""
    # 先读本地文件头以确定 name/extra 长度
    head = _read_global(idx, e["o"], 30)
    if head[:4] != b"PK\x03\x04":
        raise RuntimeError(f"本地文件头签名异常: {head[:4]!r}")
    nlen, elen = struct.unpack("<HH", head[26:30])
    body_at = e["o"] + 30 + nlen + elen
    raw = _read_global(idx, body_at, e["c"]) if e["c"] else b""
    if not e["c"]:
        return b""
    method = struct.unpack("<H", head[8:10])[0]
    if method == 0:
        return raw
    if method != 8:
        raise RuntimeError(f"不支持的压缩方法 {method}")
    return zlib.decompress(raw, -15)


# ----------------------------------------------------------------- 主流程
def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", required=True, help="解压目标目录")
    ap.add_argument("--users", type=int, default=400, help="取前 N 个用户")
    ap.add_argument("--kinds", default="mel,sentence",
                    help="取哪几类：mel / sentence / spectrogram，逗号分隔")
    ap.add_argument("--workers", type=int, default=8)
    ap.add_argument("--index", default="mmpsy_index.json")
    ap.add_argument("--dry-run", action="store_true")
    args = ap.parse_args()

    idx = build_index(args.index)
    want = {k.strip() for k in args.kinds.split(",") if k.strip()}

    # 目录名 → 别名。注意 mel-spectrogram 必须在 spectrogram 之前判，
    # 否则 "spectrogram" 会命中 "mel-spectrogram"。
    KIND_DIRS = [("mel", "mel-spectrogram"),
                 ("sentence", "sentence_embeddings"),
                 ("spectrogram", "spectrogram")]

    def kind_of(name: str) -> str:
        for alias, dirname in KIND_DIRS:
            if alias not in want:
                continue
            if f"/{dirname}/" in name:
                return alias
        return ""

    sel = []
    users = sorted({m.group(1) for m in
                    (re.match(r"np_data/(user_[^/]+)/", e["n"]) for e in idx["entries"])
                    if m}, key=lambda x: int(x.split("_")[1]))
    keep = set(users[:args.users])
    for e in idx["entries"]:
        m = re.match(r"np_data/(user_[^/]+)/", e["n"])
        if not m or m.group(1) not in keep:
            continue
        if e["c"] == 0:
            continue
        if not kind_of(e["n"]):
            continue
        sel.append(e)

    dl = sum(e["c"] for e in sel)
    un = sum(e["u"] for e in sel)
    print(f"用户 {len(keep)} 个 / 条目 {len(sel)} 个")
    print(f"需下载 {dl / 1073741824:.2f} GB   解压后 {un / 1073741824:.2f} GB")
    if args.dry_run:
        return

    os.makedirs(args.out, exist_ok=True)
    t0 = time.time()
    done = [0]
    errs = []

    def work(e):
        try:
            data = _fetch_entry(idx, e)
            path = os.path.join(args.out, e["n"].replace("/", os.sep))
            os.makedirs(os.path.dirname(path), exist_ok=True)
            with open(path, "wb") as f:
                f.write(data)
            with open(os.devnull, "w"):
                pass
            done[0] += e["c"]
            el = time.time() - t0
            print(f"  [{done[0] / 1048576:8.0f} MB / {dl / 1048576:.0f} MB  "
                  f"{done[0] / el / 1048576:.2f} MB/s] {e['n']}", flush=True)
        except Exception as exc:
            errs.append((e["n"], f"{type(exc).__name__}: {exc}"))

    with ThreadPoolExecutor(max_workers=args.workers) as pool:
        list(pool.map(work, sel))
    print(f"\n完成：{len(sel) - len(errs)}/{len(sel)} 条目，"
          f"用时 {time.time() - t0:.0f} 秒")
    if errs:
        print(f"失败 {len(errs)} 条，前 5 条：")
        for n, r in errs[:5]:
            print("   ", n, r)


if __name__ == "__main__":
    main()
