#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""accelerator —— GitHub 下载加速通道。

国内直连 GitHub 的 Release 资产（objects.githubusercontent.com）和源码归档
（codeload.github.com）常被压到几十 KB/s。这里把「加速站」抽象成一层：
给定原始 URL，返回一个可下载的等价 URL。

内置 doget（https://doget.nocsdn.com）：
    GET  /api/get_download_token?url=<原始URL>   -> {"data": "<JWT>"}
    GET  /api/download?token=<JWT>               -> 文件字节流

它不支持 Range，所以走加速时不能分段并行，只能单流——实测仍比直连快 3~7 倍。
"""

from __future__ import annotations

import json
import os
import urllib.error
import urllib.parse
import urllib.request

UA = "gh2pan/1.0"


class AcceleratorError(RuntimeError):
    pass


class Base:
    name = "none"

    def resolve(self, url: str) -> str:
        return url

    def supports_range(self) -> bool:
        return True


class NoneAccel(Base):
    name = "none"


class DogetAccel(Base):
    """doget.nocsdn.com —— 支持 Release 资产与 archive 源码包。"""

    name = "doget"
    API = "https://doget.nocsdn.com"

    def __init__(self, api: str | None = None):
        self.API = (api or os.environ.get("GH2PAN_ACCEL_API") or self.API).rstrip("/")
        self._cache: dict[str, str] = {}

    def supports_range(self) -> bool:
        return False

    def resolve(self, url: str) -> str:
        if url in self._cache:
            return self._cache[url]
        if not url.startswith(("https://github.com/", "http://github.com/",
                               "https://raw.githubusercontent.com/")):
            return url

        q = urllib.parse.quote(url, safe="")
        api = f"{self.API}/api/get_download_token?url={q}"
        req = urllib.request.Request(api, headers={"Accept": "application/json", "User-Agent": UA})
        try:
            with urllib.request.urlopen(req, timeout=25) as r:
                raw = r.read().decode("utf-8", "replace")
        except urllib.error.URLError as e:
            raise AcceleratorError(f"加速站取 token 失败：{e}") from e

        try:
            data = json.loads(raw)
        except Exception:
            raise AcceleratorError(f"加速站返回非 JSON：{raw[:200]!r}")

        token = data.get("data") or data.get("token")
        if not token:
            raise AcceleratorError(f"加速站没给 token：{raw[:200]}")

        out = f"{self.API}/api/download?token={urllib.parse.quote(token)}"
        self._cache[url] = out
        return out


_REGISTRY = {
    "none": NoneAccel,
    "doget": DogetAccel,
}


def get(name: str | None) -> Base:
    key = (name or os.environ.get("GH2PAN_ACCEL") or "none").strip().lower()
    if key in ("", "off", "none", "0", "false"):
        return NoneAccel()
    cls = _REGISTRY.get(key)
    if not cls:
        raise AcceleratorError(
            f"未知加速器 {name!r}，可用：{', '.join(sorted(_REGISTRY))}")
    return cls()


def available() -> list[str]:
    return sorted(_REGISTRY)
