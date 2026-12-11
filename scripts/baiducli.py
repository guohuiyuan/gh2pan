#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""baiducli —— 对 BaiduPCS-Go v4.0.2（https://github.com/qjfoidnh/BaiduPCS-Go）的薄封装。

和 kuakecli 对称：只负责找二进制、注入 Cookie、把 stdout 解析成结构化数据，
不做业务编排，不做重试策略。

它自己不管登录态持久化——那是 BaiduPCS-Go 的事，但配置目录被我们钉到
`~/.gh2pan/baidupcs`，免得跟用户本机的其它百度账号互相顶掉。
"""

from __future__ import annotations

import os
import random
import re
import shutil
import string
import subprocess
import sys
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
HOME = Path(os.environ.get("GH2PAN_HOME") or (Path.home() / ".gh2pan"))
BIN_NAMES = ("BaiduPCS-Go.exe", "BaiduPCS-Go")
CONFIG_DIR = HOME / "baidupcs"

# 分享链接里出现过的两种形态，都抓
_URL_RE = re.compile(r"https?://pan\.baidu\.com/s/[\w\-]+")
_PWD_RE = re.compile(r"(?:pwd=|提取码[:：]\s*)([0-9A-Za-z]{4})")
# 实测输出：`shareID: 28944227212, 链接: https://pan.baidu.com/s/xxx?pwd=7134`
_SID_RE = re.compile(r"share\s*ID[:：]\s*(\d+)", re.I)
# `ls -l` 是固定列宽的文本表格，列之间至少两个空格。
# 表头：  #  FS ID  APP ID  文件大小  创建日期  修改日期  MD5  文件(目录)
_LS_SEP = re.compile(r"\s{2,}")
_SIZE_UNITS = {"B": 1, "KB": 1024, "MB": 1024 ** 2, "GB": 1024 ** 3,
               "TB": 1024 ** 4, "PB": 1024 ** 5}
# `meta` 输出里的精确大小：  文件大小          1534370092, 1.428994GB
_META_SIZE_RE = re.compile(r"文件大小\s+(\d+)")


class BaiduError(RuntimeError):
    """BaiduPCS-Go 调用失败，或输出里带错误。"""


def _parse_ls_row(line: str) -> tuple[str, int] | None:
    """解析 `ls -l` 的一行 → (名字, 字节数)；目录 -1；不是数据行返回 None。"""
    cols = [c.strip() for c in _LS_SEP.split(line.strip()) if c.strip()]
    if len(cols) < 5 or not cols[0].isdigit():
        return None
    size_tok, name = cols[3], cols[-1]
    if not name or name in ("-", "总:") or name.startswith("总:"):
        return None
    if name.endswith("/") or size_tok == "-":
        return name.rstrip("/"), -1
    if name in (".", ".."):
        return None
    return name, _parse_size(size_tok)


def _parse_size(tok: str) -> int:
    """'10.00MB' / '123B' / '1.2GiB' → 字节数。"""
    m = re.match(r"^([\d.]+)\s*([BKMGTP]?)i?B$", tok.strip(), re.I)
    if not m:
        return 0
    try:
        n = float(m.group(1))
    except ValueError:
        return 0
    return int(n * _SIZE_UNITS.get((m.group(2) or "B").upper() + "B", 1))


def find_binary(explicit: str | None = None) -> Path:
    """按 显式参数 → BAIDUPCS_BIN → 项目 tools/ → ~/.gh2pan/bin → PATH 查找。"""
    cands: list[Path] = []
    if explicit:
        cands.append(Path(explicit).expanduser())
    env_bin = os.environ.get("BAIDUPCS_BIN")
    if env_bin:
        cands.append(Path(env_bin).expanduser())

    for name in BIN_NAMES:
        cands.append(PROJECT_ROOT / "tools" / name)
        cands.append(HOME / "bin" / name)

    for c in cands:
        if c.is_file():
            return c

    # 官方压缩包解压出来是 tools/BaiduPCS-Go-v4.0.2-windows-x64/BaiduPCS-Go.exe
    tools = PROJECT_ROOT / "tools"
    if tools.is_dir():
        for d in sorted(tools.glob("BaiduPCS-Go*")):
            if not d.is_dir():
                continue
            for name in BIN_NAMES:
                f = d / name
                if f.is_file():
                    return f

    which = shutil.which("BaiduPCS-Go")
    if which:
        return Path(which)

    raise BaiduError(
        "找不到 BaiduPCS-Go 可执行文件。先运行 `python scripts/install.py --with-baidu` 下载，"
        "或用 --baidupcs /path/to/BaiduPCS-Go 指定，或设环境变量 BAIDUPCS_BIN。"
    )


def _rand_pwd(n: int = 4) -> str:
    """百度强制 4 位提取码，数字+小写字母最稳。"""
    return "".join(random.choice(string.digits + string.ascii_lowercase) for _ in range(n))


class BaiduPCS:
    def __init__(self, binary: str | None = None, cookie: str | None = None,
                 debug: bool = False):
        self.binary = find_binary(binary)
        self.cookie = (cookie or os.environ.get("BAIDU_COOKIE") or "").strip()
        self.debug = debug
        CONFIG_DIR.mkdir(parents=True, exist_ok=True)

    # ---------------- 底层 ----------------

    @classmethod
    def from_env(cls, binary: str | None = None, cookie: str | None = None):
        """没配 Cookie 就返回 None（调用方据此判断「只能上传不能分享」）。"""
        c = (cookie or os.environ.get("BAIDU_COOKIE") or "").strip()
        if not c:
            return None
        return cls(binary=binary, cookie=c)

    def _env(self) -> dict:
        env = os.environ.copy()
        # 隔离登录态：别跟用户本机的其它百度账号互相顶掉
        env["BAIDUPCS_GO_CONFIG_DIR"] = str(CONFIG_DIR)
        env.pop("BAIDUPCS_GO_VERBOSE", None)
        return env

    def _run(self, args: list[str], timeout: int | None = 300,
             allow_fail: bool = False) -> str:
        """跑一条命令，返回 stdout+stderr 合并文本（BaiduPCS-Go 把提示也写 stdout）。"""
        cmd = [str(self.binary)] + args
        try:
            proc = subprocess.run(
                cmd, capture_output=True, env=self._env(),
                cwd=str(PROJECT_ROOT), timeout=timeout,
                input=b"",
            )
        except subprocess.TimeoutExpired as e:
            raise BaiduError(f"BaiduPCS-Go {args[0]} 超时（{timeout}s）") from e

        out = (proc.stdout or b"").decode("utf-8", "replace")
        err = (proc.stderr or b"").decode("utf-8", "replace")
        text = (out + ("\n" + err if err.strip() else "")).strip()

        if self.debug and err.strip():
            print(err.strip(), file=sys.stderr)

        bad = _detect_error(text)
        if bad and not allow_fail:
            raise BaiduError(f"BaiduPCS-Go {args[0]} 失败：{bad}")
        return text

    # ---------------- 账号 ----------------

    def version(self) -> str:
        t = self._run(["help"], timeout=30, allow_fail=True)
        m = re.search(r"VERSION:\s*\n?\s*(v[\d.]+)", t)
        return m.group(1) if m else "unknown"

    def login(self) -> dict:
        """用 Cookie 登录，返回 who() 的结果。uid=0 视为失败。"""
        if not self.cookie:
            raise BaiduError("没有 BAIDU_COOKIE，登录不了")
        self._run([f"login", f"-cookies={self.cookie}"], timeout=180)
        u = self.who()
        if not u.get("uid"):
            raise BaiduError("Cookie 无效或已过期（uid=0）：请重新从浏览器复制整段 Cookie")
        return u

    def who(self) -> dict:
        """解析 `who` 输出：当前帐号 uid: 1, 用户名: xxx, 性别: , 年龄: 0.0"""
        t = self._run(["who"], timeout=60, allow_fail=True)
        out: dict = {"raw": t}
        m = re.search(r"uid:\s*(\d+)", t)
        out["uid"] = int(m.group(1)) if m else 0
        m = re.search(r"用户名:\s*([^,，]*)", t)
        out["name"] = (m.group(1).strip() if m else "")
        return out

    def quota(self) -> str:
        t = self._run(["quota"], timeout=60, allow_fail=True)
        m = re.search(r"总空间[:：]\s*([^\n]+)", t)
        return m.group(1).strip() if m else ""

    # ---------------- 文件 ----------------

    def list_dir(self, path: str) -> dict[str, int]:
        """返回 {名字: 字节数}；目录记 -1。

        BaiduPCS-Go 只给文本表格，没有 JSON，所以这里按列宽解析 `ls -l`。
        实测一行长这样：
            0  529612405979218  0  12B  2026-12-11 14:45:47  2026-12-11 14:45:47  <md5>  name.txt
        目录的大小列是 `-`，名字带结尾 `/`。解析不出来的行直接丢——宁可当成
        「远端没有」，也不要瞎判成同名去覆盖。
        """
        t = self._run(["ls", "-l", path], timeout=120, allow_fail=True)
        out: dict[str, int] = {}
        for line in t.splitlines():
            row = _parse_ls_row(line)
            if row:
                out[row[0]] = row[1]
        return out

    def size_of(self, remote_path: str) -> int | None:
        """取远端文件的精确字节数。

        `ls -l` 的大小列是四舍五入的展示值（1.4 GB、1.03 MB 这种），拿来跟本地
        字节数比对必然「不相等」，会被误判成同名冲突而去改备份、重传一遍。
        真要判等就走 `meta`，它给的是精确值：`文件大小  1534370092, 1.428994GB`。
        """
        t = self._run(["meta", remote_path], timeout=90, allow_fail=True)
        m = _META_SIZE_RE.search(t)
        return int(m.group(1)) if m else None

    def ensure_dir(self, remote_path: str) -> None:
        """逐级创建远端目录（幂等；已存在不算错）。"""
        parts = [p for p in remote_path.split("/") if p]
        cur = ""
        for seg in parts:
            cur = cur + "/" + seg
            self._run(["mkdir", cur], timeout=90, allow_fail=True)

    def rename(self, remote_path: str, new_name: str) -> None:
        """把 remote_path 改名为同目录下的 new_name（用于同名文件备份）。"""
        d = remote_path.rsplit("/", 1)[0]
        self._run(["mv", remote_path, f"{d}/{new_name}"], timeout=90)

    def upload(self, local_path: str | Path, remote_path: str,
               parallel: int = 0) -> None:
        """把本地文件传到 remote_path（含文件名的完整路径）。

        BaiduPCS-Go 的 upload 只接受「目标目录」，所以这里自己拆目录/文件名。
        """
        remote_path = remote_path.replace("\\", "/")
        parent, _, name = remote_path.rpartition("/")
        parent = parent or "/"
        self.ensure_dir(parent)

        args = ["upload"]
        if parallel and 1 <= parallel <= 16:
            args += ["-p", str(parallel)]
        args += ["--policy", "overwrite", str(Path(local_path).resolve()), parent]
        t = self._run(args, timeout=None)
        # 三种正常收尾：真传上去了 / 秒传 / 远端已有同内容被跳过
        ok_marks = ("上传文件成功", "秒传", "已存在", "跳过")
        if not any(k in t for k in ok_marks):
            raise BaiduError(f"上传未见成功提示：{t.strip()[:300]}")

    # ---------------- 分享 ----------------

    def share(self, remote_path: str, days: int = 0, passcode: bool = False) -> dict:
        """建分享。返回 {share_url, passcode, share_id, period}。

        百度**强制**有提取码，所以 passcode=False 也照样会有一个——
        只是让它自己随机生成，而不是我们指定。
        """
        pwd = _rand_pwd() if passcode else ""
        args = ["share", "set", remote_path, "--period", str(max(0, int(days))), "-f"]
        if pwd:
            args += ["-p", pwd]
        t = self._run(args, timeout=180)

        m = _URL_RE.search(t)
        if not m:
            raise BaiduError(f"没解析出分享链接：{t.strip()[:300]}")
        url = m.group(0)
        p = _PWD_RE.search(t)
        sid = _SID_RE.search(t)
        return {
            "share_url": url,
            "passcode": (p.group(1) if p else pwd),
            "share_id": (sid.group(1) if sid else ""),
            "period": days,
            "expires_at": 0 if days == 0 else None,
            "raw": t.strip(),
        }


def _detect_error(text: str) -> str:
    """从输出里挑出错误行；没错误返回空串。"""
    if not text:
        return ""
    for line in text.splitlines():
        s = line.strip()
        if not s:
            continue
        low = s.lower()
        if ("遇到错误" in s or "失败" in s or "错误:" in s
                or "errno" in low or "error" in low):
            # 「上传成功」里也可能带「失败重试」之类的噪声，先放过明确成功的行
            if "成功" in s and "失败" not in s:
                continue
            return s[:200]
    return ""
