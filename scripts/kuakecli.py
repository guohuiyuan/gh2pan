#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""kuakecli —— 对 kuake_cli（https://github.com/zhangjingwei/kuake_cli）的薄封装。

只负责：找二进制、带 Cookie 调用、把 stdout 的 JSON 解析出来、把常用操作包成方法。
不做业务编排，不做重试策略（上传本身不幂等，重试交给上层判断）。
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
HOME = Path(os.environ.get("GH2PAN_HOME") or (Path.home() / ".gh2pan"))
BIN_NAMES = ("kuake.exe", "kuake")


class KuakeError(RuntimeError):
    """kuake 调用失败，或返回 success=false。"""


def find_binary(explicit: str | None = None) -> Path:
    """按 显式参数 → KUAKE_BIN → 项目 tools/ → ~/.gh2pan/bin → PATH 查找。"""
    cands: list[Path] = []
    if explicit:
        cands.append(Path(explicit).expanduser())
    env_bin = os.environ.get("KUAKE_BIN")
    if env_bin:
        cands.append(Path(env_bin).expanduser())

    for name in BIN_NAMES:
        cands.append(PROJECT_ROOT / "tools" / name)
        cands.append(HOME / "bin" / name)

    for c in cands:
        if c.is_file():
            return c

    which = shutil.which("kuake")
    if which:
        return Path(which)

    raise KuakeError(
        "找不到 kuake 可执行文件。先运行 `python scripts/install.py` 下载，"
        "或用 --kuake /path/to/kuake 指定，或设环境变量 KUAKE_BIN。"
    )


def _dotenv_cookie() -> str:
    """从项目根目录 .env 读 KUAKE_COOKIE（不依赖 kuake 自身的 dotenv 实现）。"""
    env_file = PROJECT_ROOT / ".env"
    if not env_file.is_file():
        return ""
    for line in env_file.read_text(encoding="utf-8", errors="replace").splitlines():
        s = line.strip()
        if not s or s.startswith("#") or "=" not in s:
            continue
        k, v = s.split("=", 1)
        if k.strip() == "KUAKE_COOKIE":
            return v.strip().strip("'\"")
    return ""


class Kuake:
    def __init__(self, binary: str | None = None, cookie: str | None = None,
                 debug: bool = False):
        self.binary = find_binary(binary)
        self.cookie = cookie or os.environ.get("KUAKE_COOKIE") or _dotenv_cookie()
        self.debug = debug

    # ---------------- 底层 ----------------

    def _env(self) -> dict:
        env = os.environ.copy()
        if self.cookie:
            env["KUAKE_COOKIE"] = self.cookie
        return env

    def _run(self, args: list[str], timeout: int | None = 180, allow_fail: bool = False) -> dict:
        cmd = [str(self.binary)] + args
        try:
            proc = subprocess.run(
                cmd,
                capture_output=True,
                env=self._env(),
                cwd=str(PROJECT_ROOT),
                timeout=timeout,
            )
        except subprocess.TimeoutExpired as e:
            raise KuakeError(f"kuake {args[0]} 超时（{timeout}s）") from e

        out = (proc.stdout or b"").decode("utf-8", "replace").strip()
        err = (proc.stderr or b"").decode("utf-8", "replace").strip()

        if self.debug and err:
            print(err, file=sys.stderr)

        data = _last_json(out)
        if data is None:
            if allow_fail:
                return {"success": False, "message": err or out or f"exit {proc.returncode}"}
            raise KuakeError(
                f"kuake {args[0]} 没有返回 JSON（exit {proc.returncode}）：{(err or out)[:400]}"
            )

        if not data.get("success", False) and not allow_fail:
            msg = data.get("message") or data.get("error") or "未知错误"
            raise KuakeError(f"kuake {args[0]} 失败：{msg}（code={data.get('code')}）")
        return data

    # ---------------- 命令 ----------------

    def version(self) -> str:
        d = self._run(["version"], timeout=30, allow_fail=True)
        return d.get("message") or "unknown"

    def user(self) -> dict:
        return self._run(["user"], timeout=60).get("data") or {}

    def list_dir(self, path: str) -> dict[str, int]:
        """返回 {文件名: 字节数}。目录项 size 为 0。"""
        try:
            proc = subprocess.run(
                [str(self.binary), "list", path, "--stream"],
                capture_output=True, env=self._env(), cwd=str(PROJECT_ROOT), timeout=120,
            )
        except subprocess.TimeoutExpired as e:
            raise KuakeError(f"列目录超时：{path}") from e

        out = (proc.stdout or b"").decode("utf-8", "replace")
        result: dict[str, int] = {}
        for line in out.splitlines():
            line = line.strip()
            if not line:
                continue
            try:
                obj = json.loads(line)
            except json.JSONDecodeError:
                continue
            d = obj.get("data") or {}
            name = d.get("file_name") or d.get("name")
            if not name:
                continue
            if d.get("dir"):
                result[name] = -1
            else:
                try:
                    result[name] = int(d.get("size") or 0)
                except (TypeError, ValueError):
                    result[name] = 0

        if not result and proc.returncode != 0:
            err = (proc.stderr or b"").decode("utf-8", "replace").strip()
            if "not exist" in err.lower() or "不存在" in err:
                return {}
            raise KuakeError(f"列目录失败：{path}：{err[:300]}")
        return result

    def ensure_dir(self, remote_path: str) -> None:
        """逐级创建远端目录（幂等）。"""
        parts = [p for p in remote_path.split("/") if p]
        cur = "/"
        for seg in parts:
            d = self._run(["create", seg, cur], timeout=90, allow_fail=True)
            if not d.get("success", False):
                msg = str(d.get("message") or "")
                if not any(k in msg for k in ("已存在", "exist", "冲突", "conflict", "同名", "doloading")):
                    raise KuakeError(f"创建目录失败 {cur}{seg}：{msg}")
            cur = cur.rstrip("/") + "/" + seg

    def upload(self, local_path: str | Path, remote_path: str, parallel: int = 0) -> dict:
        args = ["upload", str(local_path), remote_path]
        if parallel and 1 <= parallel <= 16:
            args += ["--max_upload_parallel", str(parallel)]
        return self._run(args, timeout=None)

    def rename(self, remote_path: str, new_name: str) -> None:
        """改文件名。new_name 只是文件名，不含目录。"""
        self._run(["rename", remote_path, new_name], timeout=90)

    def share(self, remote_path: str, days: int = 0, passcode: bool = False) -> dict:
        """days: 0=永久 1/7/30。返回 {share_url, passcode, pwd_id, expires_at...}。"""
        d = self._run(["share", remote_path, str(days), "true" if passcode else "false"], timeout=120)
        return d.get("data") or {}

    def info(self, remote_path: str) -> dict:
        return self._run(["info", remote_path], timeout=90, allow_fail=True).get("data") or {}


def _last_json(text: str) -> dict | None:
    """从 stdout 里取最后一个 JSON 对象（kuake 正常情况下只有一行）。"""
    text = text.strip()
    if not text:
        return None
    try:
        obj = json.loads(text)
        return obj if isinstance(obj, dict) else None
    except json.JSONDecodeError:
        pass
    for line in reversed(text.splitlines()):
        line = line.strip()
        if not line.startswith("{"):
            continue
        try:
            obj = json.loads(line)
            if isinstance(obj, dict) and "success" in obj:
                return obj
        except json.JSONDecodeError:
            continue
    return None
