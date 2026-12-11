#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""install —— 下载当前平台可用的 kuake 二进制到 ~/.gh2quark/bin。

可选 --skill：把本 skill 复制进 Agent 的 skills 目录（默认 ~/.workbuddy/skills/gh2quark）。
"""

from __future__ import annotations

import argparse
import json
import os
import platform
import shutil
import stat
import sys
import urllib.request
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
sys.path.insert(0, str(HERE))

from downloader import download, human  # noqa: E402

HOME = Path(os.environ.get("GH2QUARK_HOME") or (Path.home() / ".gh2quark"))
REPO = "zhangjingwei/kuake_cli"


def plat() -> tuple[str, str]:
    sysname = platform.system().lower()
    osname = {"windows": "windows", "linux": "linux", "darwin": "darwin"}.get(sysname, sysname)
    machine = platform.machine().lower()
    arch = {"x86_64": "amd64", "amd64": "amd64", "aarch64": "arm64", "arm64": "arm64"}.get(machine, machine)
    return osname, arch


def latest_release() -> dict:
    url = f"https://api.github.com/repos/{REPO}/releases/latest"
    req = urllib.request.Request(url, headers={"User-Agent": "gh2quark/1.0",
                                               "Accept": "application/vnd.github+json"})
    with urllib.request.urlopen(req, timeout=40) as r:
        return json.loads(r.read().decode("utf-8"))


def pick_asset(rel: dict, osname: str, arch: str) -> dict | None:
    want = f"-{osname}-{arch}"
    for a in rel.get("assets") or []:
        name = a["name"]
        if name.startswith("kuake-v") and want in name and not name.startswith("kuake-mcp"):
            return a
    return None


def main() -> int:
    ap = argparse.ArgumentParser(description="安装 kuake 二进制（可选安装 skill）")
    ap.add_argument("--version", default=None, help="指定 kuake 版本，如 v1.6.0（默认取最新）")
    ap.add_argument("--force", action="store_true", help="已存在也重新下载")
    ap.add_argument("--skill", action="store_true", help="同时把 skill 复制到 skills 目录")
    ap.add_argument("--skill-dir", default=None, help="skills 目录（默认 ~/.workbuddy/skills）")
    args = ap.parse_args()

    osname, arch = plat()
    if osname == "windows" and arch != "amd64":
        print(f"! 未验证的平台：{osname}/{arch}", file=sys.stderr)

    bin_dir = HOME / "bin"
    bin_dir.mkdir(parents=True, exist_ok=True)
    exe = bin_dir / ("kuake.exe" if osname == "windows" else "kuake")

    if exe.is_file() and not args.force:
        print(f"已存在：{exe}（加 --force 可重装）")
    else:
        rel = latest_release()
        if args.version and rel.get("tag_name") != args.version:
            url = f"https://api.github.com/repos/{REPO}/releases/tags/{args.version}"
            req = urllib.request.Request(url, headers={"User-Agent": "gh2quark/1.0"})
            with urllib.request.urlopen(req, timeout=40) as r:
                rel = json.loads(r.read().decode("utf-8"))

        asset = pick_asset(rel, osname, arch)
        if not asset:
            print(f"✗ {rel.get('tag_name')} 没有 {osname}-{arch} 的二进制。"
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

    if args.skill:
        skill_root = Path(args.skill_dir).expanduser() if args.skill_dir else (
            Path.home() / ".workbuddy" / "skills")
        dst = skill_root / "gh2quark"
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

    print(f"\n下一步：在项目根目录放 .env（复制 .env.example 并填 KUAKE_COOKIE），"
          f"然后运行 `python scripts/gh2quark.py doctor`")
    return 0


if __name__ == "__main__":
    sys.exit(main())
