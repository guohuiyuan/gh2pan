#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""downloader —— 带断点续传与重试的单文件下载器（只用标准库）。"""

from __future__ import annotations

import os
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

CHUNK = 1 << 20  # 1 MiB
UA = "gh2quark/1.0"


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


def download(url: str, dest: Path, expected_size: int | None = None,
             token: str | None = None, retries: int = 3,
             quiet: bool = False, label: str = "") -> int:
    """下载到 dest（先写 .part，完成后改名）。支持 Range 续传。返回字节数。"""
    dest = Path(dest)
    dest.parent.mkdir(parents=True, exist_ok=True)
    part = dest.with_suffix(dest.suffix + ".part")

    if dest.exists() and dest.stat().st_size > 0:
        if expected_size is None or dest.stat().st_size == expected_size:
            return dest.stat().st_size

    last_err: Exception | None = None
    for attempt in range(1, retries + 1):
        have = part.stat().st_size if part.exists() else 0
        headers = {"User-Agent": UA, "Accept": "*/*"}
        if token and "api.github.com" in url:
            headers["Authorization"] = f"Bearer {token}"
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
                                f"{human(have)}/{human(total)} @ {human(speed)}/s   "
                            )
                            sys.stderr.flush()

            if not quiet:
                sys.stderr.write("\r" + " " * 100 + "\r")
                sys.stderr.flush()

            size = part.stat().st_size
            if expected_size and size != expected_size:
                raise DownloadError(f"大小不符：期望 {expected_size}，实际 {size}")

            if dest.exists():
                dest.unlink()
            os.replace(part, dest)
            return size

        except urllib.error.HTTPError as e:
            if e.code == 416 and part.exists():  # Range 越界：本地残片比远端还大，重来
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
