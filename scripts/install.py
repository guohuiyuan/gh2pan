#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""install —— 下载当前平台可用的网盘客户端二进制到 ~/.gh2pan/bin。

默认装 kuake（夸克）；加 --with-baidu 再装 BaiduPCS-Go（百度）。
可选 --skill：把本 skill 复制进 Agent 的 skills 目录（默认 ~/.workbuddy/skills/gh2pan）。
"""

from __future__ import annotations

import argparse
import json
import os
import platform
import shutil
import stat
import sys
import tempfile
import urllib.request
import zipfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
sys.path.insert(0, str(HERE))

from downloader import download, human  # noqa: E402

HOME = Path(os.environ.get("GH2PAN_HOME") or (Path.home() / ".gh2pan"))
REPO = "zhangjingwei/kuake_cli"
BAIDU_REPO = "qjfoidnh/BaiduPCS-Go"

# BaiduPCS-Go 的资产命名跟别人不一样：windows 叫 x64 不叫 amd64，darwin 带 osx-
_BAIDU_OS = {"windows": "windows", "linux": "linux", "darwin": "darwin"}
_BAIDU_ARCH = {
    ("windows", "amd64"): "x64",
    ("windows", "arm64"): "arm64",
    ("windows", "386"): "x86",
    ("darwin", "amd64"): "osx-amd64",
    ("darwin", "arm64"): "osx-arm64",
    ("linux", "amd64"): "amd64",
    ("linux", "arm64"): "arm64",
    ("linux", "386"): "386",
}


def plat() -> tuple[str, str]:
    sysname = platform.system().lower()
    osname = {"windows": "windows", "linux": "linux", "darwin": "darwin"}.get(sysname, sysname)
    machine = platform.machine().lower()
    arch = {"x86_64": "amd64", "amd64": "amd64", "aarch64": "arm64", "arm64": "arm64"}.get(machine, machine)
    return osname, arch


def pick_asset(rel: dict, osname: str, arch: str) -> dict | None:
    want = f"-{osname}-{arch}"
    for a in rel.get("assets") or []:
        name = a["name"]
        if name.startswith("kuake-v") and want in name and not name.startswith("kuake-mcp"):
            return a
    return None


def _release(repo: str, version: str | None) -> dict:
    """取指定版本（或最新）的 release JSON。"""
    url = (f"https://api.github.com/repos/{repo}/releases/tags/{version}" if version
           else f"https://api.github.com/repos/{repo}/releases/latest")
    req = urllib.request.Request(url, headers={"User-Agent": "gh2pan/2.0",
                                              "Accept": "application/vnd.github+json"})
    with urllib.request.urlopen(req, timeout=40) as r:
        return json.loads(r.read().decode("utf-8"))


def install_kuake(version: str | None, force: bool, osname: str, arch: str,
                  bin_dir: Path) -> int:
    exe = bin_dir / ("kuake.exe" if osname == "windows" else "kuake")
    if exe.is_file() and not force:
        print(f"kuake 已存在：{exe}（加 --force 可重装）")
    else:
        rel = _release(REPO, version)
        asset = pick_asset(rel, osname, arch)
        if not asset:
            print(f"✗ {rel.get('tag_name')} 没有 {osname}-{arch} 的 kuake 二进制。"
                  f"可用的有：{[a['name'] for a in rel.get('assets', [])]}", file=sys.stderr)
            return 1
        print(f"下载 {asset['name']}（{human(asset['size'])}）")
        download(asset["browser_download_url"], exe, expected_size=asset["size"],
                 label=asset["name"])
        if osname != "windows":
            exe.chmod(exe.stat().st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)

    import subprocess
    try:
        out = subprocess.run([str(exe), "version"], capture_output=True, timeout=30)
        print(out.stdout.decode("utf-8", "replace").strip() or "(version 无输出)")
    except Exception as e:
        print(f"! 无法执行 {exe}：{e}", file=sys.stderr)
        return 1
    return 0


def install_baidu(version: str | None, force: bool, osname: str, arch: str,
                  bin_dir: Path) -> int:
    """BaiduPCS-Go 只有 zip 包，下载后把里面的 exe 拎出来放到 bin_dir。"""
    exe = bin_dir / ("BaiduPCS-Go.exe" if osname == "windows" else "BaiduPCS-Go")
    if exe.is_file() and not force:
        print(f"BaiduPCS-Go 已存在：{exe}（加 --force 可重装）")
        return 0

    key = (osname, arch)
    if key not in _BAIDU_ARCH:
        print(f"✗ BaiduPCS-Go 没有 {osname}/{arch} 的包（支持：{sorted(_BAIDU_ARCH)}）",
              file=sys.stderr)
        return 1
    rel = _release(BAIDU_REPO, version)
    tag = (rel.get("tag_name") or "").lstrip("v")
    want = f"BaiduPCS-Go-v{tag}-{_BAIDU_OS.get(osname, osname)}-{_BAIDU_ARCH[key]}.zip"
    asset = next((a for a in rel.get("assets") or [] if a["name"] == want), None)
    if not asset:
        print(f"✗ {rel.get('tag_name')} 里没有 {want}。"
              f"可用的有：{[a['name'] for a in rel.get('assets', [])]}", file=sys.stderr)
        return 1

    print(f"下载 {asset['name']}（{human(asset['size'])}）")
    with tempfile.TemporaryDirectory() as td:
        zp = Path(td) / asset["name"]
        download(asset["browser_download_url"], zp, expected_size=asset["size"],
                 label=asset["name"])
        with zipfile.ZipFile(zp) as z:
            member = next((n for n in z.namelist()
                           if Path(n).name in ("BaiduPCS-Go.exe", "BaiduPCS-Go")), None)
            if not member:
                print(f"✗ 压缩包里没找到可执行文件：{z.namelist()}", file=sys.stderr)
                return 1
            with z.open(member) as src, open(exe, "wb") as dst:
                shutil.copyfileobj(src, dst)
    if osname != "windows":
        exe.chmod(exe.stat().st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)

    import subprocess
    try:
        out = subprocess.run([str(exe), "help"], capture_output=True, timeout=30)
        lines = [l.strip() for l in out.stdout.decode("utf-8", "replace").splitlines()]
        ver = ""
        for i, l in enumerate(lines):
            if l.startswith("VERSION"):
                ver = next((x for x in lines[i + 1:] if x), "")
                break
        print(f"BaiduPCS-Go 已装好：{exe}（{ver}）")
    except Exception as e:
        print(f"! 无法执行 {exe}：{e}", file=sys.stderr)
        return 1
    return 0


def main() -> int:
    ap = argparse.ArgumentParser(description="安装网盘客户端二进制（可选安装 skill）")
    ap.add_argument("--version", default=None, help="指定 kuake 版本，如 v1.6.0（默认取最新）")
    ap.add_argument("--force", action="store_true", help="已存在也重新下载")
    ap.add_argument("--with-baidu", action="store_true", help="同时安装 BaiduPCS-Go")
    ap.add_argument("--baidu-version", default=None, help="指定 BaiduPCS-Go 版本（默认取最新）")
    ap.add_argument("--skill", action="store_true", help="同时把 skill 复制到 skills 目录")
    ap.add_argument("--skill-dir", default=None, help="skills 目录（默认 ~/.workbuddy/skills）")
    args = ap.parse_args()

    osname, arch = plat()
    if osname == "windows" and arch != "amd64":
        print(f"! 未验证的平台：{osname}/{arch}", file=sys.stderr)

    bin_dir = HOME / "bin"
    bin_dir.mkdir(parents=True, exist_ok=True)

    rc = install_kuake(args.version, args.force, osname, arch, bin_dir)
    if args.with_baidu:
        rc = install_baidu(args.baidu_version, args.force, osname, arch, bin_dir) or rc

    if args.skill:
        skill_root = Path(args.skill_dir).expanduser() if args.skill_dir else (
            Path.home() / ".workbuddy" / "skills")
        dst = skill_root / "gh2pan"
        if dst.exists():
            shutil.rmtree(dst)
        dst.mkdir(parents=True, exist_ok=True)
        for name in ("SKILL.md", "README.md", "LICENSE", ".env.example"):
            if (ROOT / name).is_file():
                shutil.copy2(ROOT / name, dst / name)
        for d in ("scripts", "references"):
            if (ROOT / d).is_dir():
                shutil.copytree(ROOT / d, dst / d,
                                ignore=shutil.ignore_patterns("__pycache__", "*.pyc"))
        print(f"skill 已安装到 {dst}")

        # skill 目录里不带 .env（凭证不进代码仓），复制一份到用户级 ~/.gh2pan/.env，
        # 这样无论从哪个工作目录调用都能读到 Cookie
        src_env, dst_env = ROOT / ".env", HOME / ".env"
        if src_env.is_file():
            if dst_env.is_file():
                print(f"已有 {dst_env}，未覆盖（要更新请手动同步）")
            else:
                HOME.mkdir(parents=True, exist_ok=True)
                shutil.copy2(src_env, dst_env)
                print(f"凭证已同步到 {dst_env}")

    print(f"\n下一步：在项目根目录放 .env（复制 .env.example 并填 "
          f"KUAKE_COOKIE / BAIDU_COOKIE），然后运行 `python scripts/gh2pan.py doctor`")
    return rc


if __name__ == "__main__":
    sys.exit(main())
