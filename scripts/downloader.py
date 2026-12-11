#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""downloader —— 断点续传 + 多连接分段下载（只用标准库）。

为什么需要多连接：GitHub 的 Release 资产落在 objects.githubusercontent.com，
国内单条 TCP 连接常被压到 100~200 KB/s，而同一个文件开 4~6 条 Range
连接并行拉，往往能到 1 MB/s 以上——瓶颈是单流拥塞窗口，不是总带宽。

不支持 Range 的地址（例如 codeload 动态打包的源码 zip）自动退回单连接。
"""

from __future__ import annotations

import math
import os
import sys
import threading
import time
import urllib.error
import urllib.request
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path

CHUNK = 1 << 16          # 64 KiB，流式读
SEG_MIN = 4 << 20        # 单片最小 4 MiB
SEG_THRESHOLD = 8 << 20  # 小于 8 MiB 不值得分段
UA = "gh2pan/1.0"


class DownloadError(RuntimeError):
    pass


def human(n: float | int | None) -> str:
    if not n:
        return "0 B"
    n = float(n)
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if n < 1024 or unit == "TB":
            return f"{n:.0f} {unit}" if unit == "B" else f"{n:.1f} {unit}"
        n /= 1024
    return f"{n:.1f} TB"


def _headers_for(url: str, token: str | None) -> dict:
    h = {"User-Agent": UA, "Accept": "*/*"}
    if token and "api.github.com" in url:
        h["Authorization"] = f"Bearer {token}"
    return h


def probe(url: str, token: str | None = None, timeout: int = 25):
    """HEAD 探测 (大小, 是否支持 Range)。拿不到就 (None, False)。"""
    try:
        req = urllib.request.Request(url, method="HEAD",
                                     headers=_headers_for(url, token))
        with urllib.request.urlopen(req, timeout=timeout) as r:
            cl = r.headers.get("Content-Length")
            size = int(cl) if cl and cl.isdigit() else None
            ar = (r.headers.get("Accept-Ranges") or "").lower()
            return size, ("bytes" in ar)
    except Exception:
        return None, False


class _Progress:
    """多线程共享的进度计数。"""

    def __init__(self, total: int | None, label: str, quiet: bool):
        self.total = total
        self.label = label
        self.quiet = quiet
        self.done = 0
        self.t0 = time.time()
        self._lock = threading.Lock()
        self._last = 0.0

    def add(self, n: int) -> None:
        with self._lock:
            self.done += n
            now = time.time()
            if self.quiet or now - self._last < 0.4:
                return
            self._last = now
            pct = f"{self.done * 100 / self.total:.0f}%" if self.total else "?"
            speed = self.done / max(now - self.t0, 0.001)
            sys.stderr.write(f"\r    {self.label}: {pct} "
                             f"{human(self.done)}/{human(self.total)} @ {human(speed)}/s   ")
            sys.stderr.flush()

    def close(self) -> None:
        if not self.quiet:
            sys.stderr.write("\r" + " " * 100 + "\r")
            sys.stderr.flush()


def _seg_download(url: str, seg: Path, start: int, end: int,
                  headers: dict, prog: _Progress, retries: int = 3) -> int:
    """下载 [start, end] 闭区间到分片文件，返回字节数。"""
    want = end - start + 1
    if seg.exists() and seg.stat().st_size == want:
        prog.add(want)
        return want

    last: Exception | None = None
    for attempt in range(retries):
        try:
            h = dict(headers)
            h["Range"] = f"bytes={start}-{end}"
            req = urllib.request.Request(url, headers=h)
            with urllib.request.urlopen(req, timeout=90) as r:
                if r.status != 206:
                    raise DownloadError(f"服务端未按 Range 响应（HTTP {r.status}）")
                with open(seg, "wb") as f:
                    while True:
                        buf = r.read(CHUNK)
                        if not buf:
                            break
                        f.write(buf)
                        prog.add(len(buf))
            got = seg.stat().st_size
            if got != want:
                seg.unlink(missing_ok=True)
                raise DownloadError(f"分片不完整 {got}/{want}")
            return got
        except Exception as e:
            last = e
            if seg.exists():
                seg.unlink(missing_ok=True)
            if attempt < retries - 1:
                time.sleep(1.5 * (attempt + 1))

    raise DownloadError(f"分片 {start}-{end} 下载失败：{last}")


def _download_parallel(url: str, dest: Path, size: int, token: str | None,
                       workers: int, quiet: bool, label: str) -> int:
    part = dest.with_suffix(dest.suffix + ".part")
    headers = _headers_for(url, token)

    n = max(1, min(workers, math.ceil(size / SEG_MIN)))
    seg_size = math.ceil(size / n)
    plan = []
    for i in range(n):
        s = i * seg_size
        e = min(size - 1, (i + 1) * seg_size - 1)
        if s <= e:
            plan.append((i, s, e))

    prog = _Progress(size, label or dest.name, quiet)
    try:
        with ThreadPoolExecutor(max_workers=n) as pool:
            futs = {pool.submit(_seg_download, url,
                                part.with_suffix(part.suffix + f".{i:03d}"),
                                s, e, headers, prog): i
                    for i, s, e in plan}
            for f in as_completed(futs):
                f.result()  # 任一失败即抛出
    finally:
        prog.close()

    # 按序合并分片
    with open(part, "wb") as out:
        for i, s, e in plan:
            seg = part.with_suffix(part.suffix + f".{i:03d}")
            with open(seg, "rb") as f:
                while True:
                    buf = f.read(CHUNK)
                    if not buf:
                        break
                    out.write(buf)
            seg.unlink(missing_ok=True)

    got = part.stat().st_size
    if got != size:
        raise DownloadError(f"合并后大小不符：期望 {size}，实际 {got}")
    if dest.exists():
        dest.unlink()
    os.replace(part, dest)
    return got


def _download_serial(url: str, dest: Path, expected_size: int | None,
                     token: str | None, retries: int, quiet: bool,
                     label: str) -> int:
    """单连接 + Range 续传。用于不支持分段的地址（如 codeload 源码 zip）。"""
    part = dest.with_suffix(dest.suffix + ".part")
    last_err: Exception | None = None

    for attempt in range(1, retries + 1):
        have = part.stat().st_size if part.exists() else 0
        headers = _headers_for(url, token)
        if have:
            headers["Range"] = f"bytes={have}-"

        try:
            req = urllib.request.Request(url, headers=headers)
            with urllib.request.urlopen(req, timeout=60) as r:
                mode = "ab" if (have and r.status == 206) else "wb"
                if mode == "wb":
                    have = 0
                total = expected_size
                cl = r.headers.get("Content-Length")
                if total is None and cl and cl.isdigit():
                    total = int(cl) + have

                t0 = time.time()
                last_tick = 0.0
                with open(part, mode) as f:
                    while True:
                        buf = r.read(CHUNK)
                        if not buf:
                            break
                        f.write(buf)
                        have += len(buf)
                        now = time.time()
                        if not quiet and now - last_tick > 0.5:
                            last_tick = now
                            pct = f"{have * 100 / total:.0f}%" if total else "?"
                            speed = have / max(now - t0, 0.001)
                            sys.stderr.write(
                                f"\r    {label or dest.name}: {pct} "
                                f"{human(have)}/{human(total)} @ {human(speed)}/s   ")
                            sys.stderr.flush()

            if not quiet:
                sys.stderr.write("\r" + " " * 100 + "\r")
                sys.stderr.flush()

            got = part.stat().st_size
            if expected_size and got != expected_size:
                raise DownloadError(f"大小不符：期望 {expected_size}，实际 {got}")

            if dest.exists():
                dest.unlink()
            os.replace(part, dest)
            return got

        except urllib.error.HTTPError as e:
            if e.code == 416 and part.exists():  # Range 越界：本地残片比远端还大
                part.unlink(missing_ok=True)
                continue
            if e.code in (403, 404):
                raise DownloadError(f"HTTP {e.code}：{url}") from e
            last_err = e
        except (urllib.error.URLError, TimeoutError, ConnectionError, DownloadError) as e:
            last_err = e

        if attempt < retries:
            wait = min(2 ** attempt, 8)
            if not quiet:
                sys.stderr.write(f"\r    第 {attempt} 次失败（{last_err}），{wait}s 后重试\n")
            time.sleep(wait)

    raise DownloadError(f"下载失败（{retries} 次）：{url} —— {last_err}")


def download(url: str, dest: Path, expected_size: int | None = None,
             token: str | None = None, retries: int = 3,
             quiet: bool = False, label: str = "",
             workers: int = 6, accel=None) -> int:
    """下载到 dest（先写 .part，完成后改名）。返回字节数。

    大文件且服务端支持 Range 时走多连接分段；否则单连接续传。
    accel 不为空时先把原始 URL 换成加速站的等价地址；加速站通常不支持
    Range，所以会自动退化为单流。
    """
    dest = Path(dest)
    dest.parent.mkdir(parents=True, exist_ok=True)
    part = dest.with_suffix(dest.suffix + ".part")

    if dest.exists() and dest.stat().st_size > 0:
        if expected_size is None or dest.stat().st_size == expected_size:
            return dest.stat().st_size

    orig_url = url
    if accel is not None and getattr(accel, "name", "none") != "none":
        try:
            url = accel.resolve(url)
        except Exception as e:
            if not quiet:
                sys.stderr.write(f"\r    加速不可用（{e}），走原链接\n")
        else:
            if not getattr(accel, "supports_range", lambda: True)():
                workers = 1

    size, ranged = expected_size, False
    if not size or size >= SEG_THRESHOLD:
        psize, prange = probe(url, token)
        size = size or psize
        ranged = prange

    if workers > 1 and ranged and size and size >= SEG_THRESHOLD:
        try:
            return _download_parallel(url, dest, size, token, workers, quiet, label)
        except DownloadError:
            # 分段失败就退回单连接，别让一个不支持并发的 CDN 卡死整条流水线
            if not quiet:
                sys.stderr.write("\r    分段下载失败，改用单连接重试\n")
            part.unlink(missing_ok=True)

    try:
        return _download_serial(url, dest, size, token, retries, quiet, label)
    except DownloadError:
        # 加速站会 522 / 断流，这时候别让整条流水线卡死——回原链接再试一次
        if url != orig_url:
            if not quiet:
                sys.stderr.write("\r    加速通道失败，回退直连重试\n")
            part.unlink(missing_ok=True)
            for suf in ("-shm", "-wal"):
                Path(str(part) + suf).unlink(missing_ok=True)
            return _download_serial(orig_url, dest, size, token, retries, quiet, label)
        raise
