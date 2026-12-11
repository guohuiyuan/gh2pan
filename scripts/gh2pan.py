#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""gh2pan —— 把一个 GitHub 仓库的产物（Release 资产 / 源码归档 / README 直链）
下载后存进网盘（夸克 / 百度），并生成各家原生分享链接。

执行层全是现成轮子：夸克走 kuake_cli，百度走 BaiduPCS-Go v4.0.2。

用法见 `python scripts/gh2pan.py --help` 或 SKILL.md。
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))

import baiducli  # noqa: E402
import downloader  # noqa: E402
import ghsource  # noqa: E402
import kuakecli  # noqa: E402
from baiducli import BaiduPCS  # noqa: E402
from downloader import download, human  # noqa: E402
from kuakecli import Kuake, KuakeError  # noqa: E402

VERSION = "2.0.0"
# 归档默认落在这个网盘顶层目录里，两个网盘同名，方便在 App 里一眼找到
DEFAULT_ROOT = "/b站分享"
# 一个 repo 默认就出两条链接：夸克一条、百度一条
DEFAULT_PANS = ("quark", "baidu")
HOME = Path(os.environ.get("GH2PAN_HOME") or (Path.home() / ".gh2pan"))
PROJECT_ROOT = HERE.parent

for _s in (sys.stdout, sys.stderr):
    try:
        _s.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass


# --------------------------------------------------------------------------
# 小工具
# --------------------------------------------------------------------------

def eprint(*a) -> None:
    print(*a, file=sys.stderr)


def now_iso() -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%S%z")


def slug(meta: dict) -> str:
    return f"{meta['owner']}__{meta['name']}"


def safe_seg(s: str) -> str:
    import re
    return re.sub(r"[^A-Za-z0-9._+-]", "_", s).strip("_") or "unknown"


def normalize_root(root: str) -> str:
    """把网盘根目录规整成 `/Foo/Bar`。

    专门处理 Git Bash 的路径转换：命令行里写 `--remote-root /GitHubTest` 会被
    MSYS 当成 Unix 路径，转成 `C:/.../PortableGit/GitHubTest` 再传进来。
    这种值一眼能认出来（盘符开头），取最后一段还原成 `/GitHubTest` 并告警。
    """
    import re
    r = (root or DEFAULT_ROOT).strip().replace("\\", "/")
    if re.match(r"^[A-Za-z]:/", r):
        tail = r.rstrip("/").rsplit("/", 1)[-1] or DEFAULT_ROOT.strip("/")
        eprint(f"! --remote-root 被 Git Bash 转成了本地路径（{r}），"
               f"按最后一段还原为 /{tail}；建议加 MSYS_NO_PATHCONV=1")
        r = "/" + tail
    r = r.strip("/")
    return "/" + r if r else ""


def link_with_pwd(url: str, pwd: str | None) -> str:
    """把提取码拼进分享链接，让用户点开就自动填。

    夸克 H5 会读 URL 上的 `pwd` 参数（share-h5 里 `jS("pwd")` 直接当 passcode 用），
    百度官方分享文案本来就是 `?pwd=xxxx` 的形态，两边都吃得下。
    """
    if not url:
        return ""
    if not pwd or "pwd=" in url:
        return url
    sep = "&" if "?" in url else "?"
    return f"{url}{sep}pwd={pwd}"


def remote_dir(root: str, meta: dict, tag: str) -> str:
    root = normalize_root(root)
    return f"{root}/{meta['owner']}/{meta['name']}/{safe_seg(tag)}"


def cache_root(args) -> Path:
    if getattr(args, "cache_dir", None):
        return Path(args.cache_dir).expanduser()
    return HOME / "cache"


def load_state(path: Path) -> dict:
    if path.is_file():
        try:
            return json.loads(path.read_text(encoding="utf-8"))
        except Exception:
            pass
    return {"version": 1, "items": {}, "share": None}


def save_state(path: Path, state: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    state["updated_at"] = now_iso()
    path.write_text(json.dumps(state, ensure_ascii=False, indent=2), encoding="utf-8")


def print_plan(target: dict, repo: dict, rdir: str, filtered: list[dict] | None = None) -> None:
    rel = target.get("release")
    head = f"{repo['full_name']} @ {target['tag']}"
    print(f"\n{head}")
    print("-" * min(len(head) * 2, 78))
    if rel:
        print(f"  发布      {rel['published_at'][:10] or '未知'}"
              f"{'  (pre-release)' if rel['prerelease'] else ''}")
    print(f"  网盘目录  {rdir}")
    print(f"  条目      {len(target['items'])} 个，合计 {human(ghsource.total_size(target['items']))}")
    print()
    for i, it in enumerate(target["items"], 1):
        size = human(it["size"]) if it.get("size") else "  ?  "
        print(f"  {i:>3}. {size:>10}  {it['kind']:<14} {it['name']}")
    if filtered:
        print(f"\n  已滤掉 {len(filtered)} 个不常见产物（--all-assets 可全量）：")
        for d in filtered[:10]:
            print(f"       · {d['name']}  — {d['reason']}")
        if len(filtered) > 10:
            print(f"       · …另有 {len(filtered) - 10} 个")
    if target.get("links"):
        print(f"\n  仅记录、不归档的链接（{len(target['links'])} 个）：")
        for l in target["links"][:20]:
            label = l.get("text") or ""
            print(f"       · [{l['kind']}] {l['url']}{('  (' + label + ')') if label else ''}")


# --------------------------------------------------------------------------
# 归档说明 / 报告
# --------------------------------------------------------------------------

def build_readme(repo: dict, target: dict, rdir: str, items: list[dict],
                 filtered: list[dict] | None = None) -> str:
    rel = target.get("release") or {}
    lines = [
        f"# {repo['full_name']} @ {target['tag']}",
        "",
        f"> 本目录由 [gh2pan](https://github.com/guohuiyuan/gh2pan) 自动归档，"
        f"生成于 {time.strftime('%Y-%m-%d %H:%M')}。",
        "",
        "| 项 | 值 |",
        "| --- | --- |",
        f"| 原仓库 | {repo['url']} |",
        f"| 版本 | {target['tag']}"
        + (f"（发布于 {rel.get('published_at', '')[:10]}）" if rel.get("published_at") else "")
        + " |",
        f"| 许可证 | {repo.get('license') or '未声明'} |",
        f"| 网盘目录 | `{rdir}` |",
        f"| 文件 | {len(items)} 个 · {human(ghsource.total_size(items))} |",
    ]
    if repo.get("description"):
        lines.append(f"| 简介 | {repo['description'][:120]} |")

    lines += ["", "## 文件清单", "", "| # | 文件 | 大小 |", "| --- | --- | --- |"]
    for i, it in enumerate(items, 1):
        lines.append(f"| {i} | {it['name']} | {human(it['size']) if it.get('size') else '未知'} |")

    if filtered:
        lines += ["", "## 未归档的产物", "",
                  "下列产物因冷门架构/格式被跳过，需要的话回原仓库下载：", ""]
        for d in filtered:
            lines.append(f"- `{d['name']}` — {d['reason']}")

    links = target.get("links") or []
    if links:
        lines += ["", "## 相关链接（未归档）", "",
                  "下列链接出现在原仓库 README 中，无法直接下载归档，仅作索引：", ""]
        for l in links:
            label = l.get("text") or l["url"]
            lines.append(f"- [{label}]({l['url']}) — {l.get('reason') or l['kind']}")
    lines.append("")
    return "\n".join(lines)


def build_report(repo: dict, target: dict, rdir: str, state: dict,
                 shares: dict | None, errors: list[str]) -> dict:
    items = []
    for it in target["items"]:
        rec = state["items"].get(it["id"], {})
        items.append({
            "name": it["name"],
            "kind": it["kind"],
            "size": it.get("size"),
            "status": rec.get("status", "pending"),
            "remote_path": rec.get("remote_path", ""),
            "pans": rec.get("pans") or {},
            "error": rec.get("error", ""),
        })
    ok = [i for i in items if i["status"] in ("uploaded", "skipped", "partial")]
    shares = shares or {}
    return {
        "tool": f"gh2pan/{VERSION}",
        "generated_at": now_iso(),
        "repo": {
            "full_name": repo["full_name"],
            "url": repo["url"],
            "license": repo.get("license"),
            "description": repo.get("description"),
            "stars": repo.get("stars"),
        },
        "release": target.get("release"),
        "tag": target["tag"],
        "remote_dir": rdir,
        "shares": shares,
        # 兼容旧调用方：只取第一个分享
        "share": next(iter(shares.values()), None),
        "items": items,
        "links": target.get("links") or [],
        "stats": {
            "total": len(items),
            "ok": len(ok),
            "failed": len(items) - len(ok),
            "bytes": sum(int(i.get("size") or 0) for i in items),
        },
        "errors": errors,
    }


def report_markdown(rep: dict) -> str:
    shares = rep.get("shares") or {}
    names = "、".join(shares.keys()) or "未分享"
    lines = [
        f"# {rep['repo']['full_name']} @ {rep['tag']} → {names}",
        "",
        "| 项 | 值 |",
        "| --- | --- |",
        f"| 仓库 | {rep['repo']['url']} |",
        f"| 版本 | {rep['tag']} |",
        f"| 网盘目录 | `{rep['remote_dir']}` |",
    ]
    if shares:
        for pan, s in shares.items():
            exp = s.get("expires_at_formatted") or "永久"
            if exp.startswith("2100"):  # kuake 对永久分享返回 2100-01-01
                exp = "永久"
            link = s.get("share_url_pwd") or link_with_pwd(s.get("share_url"), s.get("passcode"))
            lines.append(f"| {pan} 分享 | {link or '未创建'} |")
            lines.append(f"| {pan} 提取码 | {s.get('passcode') or '无'} |")
            lines.append(f"| {pan} 有效期 | {exp} |")
    else:
        lines.append("| 分享链接 | 未创建 |")
    lines += [
        f"| 文件 | {rep['stats']['ok']}/{rep['stats']['total']} 个 · {human(rep['stats']['bytes'])} |",
        f"| 生成时间 | {rep['generated_at']} |",
        "",
        "## 文件清单",
        "",
        "| # | 文件 | 大小 | 状态 |",
        "| --- | --- | --- | --- |",
    ]
    for i, it in enumerate(rep["items"], 1):
        status = {"uploaded": "已上传", "skipped": "已存在（跳过）",
                  "partial": "部分网盘完成", "too_big": "跳过（超限）",
                  "failed": "失败", "pending": "未处理"}.get(it["status"], it["status"])
        lines.append(f"| {i} | {it['name']} | {human(it['size']) if it.get('size') else '未知'} | {status} |")

    if rep["links"]:
        lines += ["", "## 仅记录、未归档的链接", ""]
        for l in rep["links"]:
            lines.append(f"- [{l.get('text') or l['url']}]({l['url']}) — {l.get('reason') or l['kind']}")

    if rep["errors"]:
        lines += ["", "## 失败项", ""]
        lines += [f"- {e}" for e in rep["errors"]]
    lines.append("")
    return "\n".join(lines)


# --------------------------------------------------------------------------
# 流水线
# --------------------------------------------------------------------------


_ACCEL_CACHE: dict[str, object] = {}


def _accel(args):
    """按 --accelerator 取加速器实例（进程内复用）。"""
    import accelerator
    name = (getattr(args, "accelerator", None) or "doget").lower()
    if name not in _ACCEL_CACHE:
        try:
            _ACCEL_CACHE[name] = accelerator.get(name)
        except Exception as e:
            eprint(f"! 加速器 {name} 初始化失败（{e}），走直连")
            _ACCEL_CACHE[name] = accelerator.get("none")
    return _ACCEL_CACHE[name]


class Pan:
    """一个目标网盘：上传器 + 原生分享器。

    上传和分享都走同一家的原生客户端，不经过任何中转层：
      - 夸克：kuake_cli（kuake upload / kuake share）
      - 百度：BaiduPCS-Go v4.0.2（upload / share set）
    """

    def __init__(self, name: str, uploader, sharer=None, backend: str = ""):
        self.name = name
        self.uploader = uploader
        self.sharer = sharer
        self.backend = backend or name

    def __repr__(self) -> str:
        return f"<Pan {self.name} backend={self.backend}>"


_SHARER_CACHE: dict[str, object] = {}


def parse_pans(args) -> list[str]:
    """--pan → 网盘名列表（去重、保序）。

    写法：`--pan quark`、`--pan baidu`、`--pan quark --pan baidu`。
    没给就读 GH2PAN_PANS（逗号分隔），再没有就默认「夸克 + 百度」两个都要。
    """
    raw = list(getattr(args, "pan", None) or [])
    if not raw:
        env = (os.environ.get("GH2PAN_PANS") or "").strip()
        raw = [x.strip() for x in env.split(",") if x.strip()] or list(DEFAULT_PANS)
    out: list[str] = []
    for spec in raw:
        # 兼容旧写法 baidu:/baidu —— 冒号后面那截已经没意义了，丢掉
        name = spec.strip().partition(":")[0].strip().lower()
        if name and name not in out:
            out.append(name)
    return out


def _make_sharer(name: str, args):
    """按网盘名造原生分享器；凭据缺失返回 None（只上传不分享）。"""
    if name in _SHARER_CACHE:
        return _SHARER_CACHE[name]
    sharer = None
    try:
        if name == "quark":
            sharer = Kuake(args.kuake, cookie=args.cookie)
        elif name == "baidu":
            bp = BaiduPCS.from_env(binary=getattr(args, "baidupcs", None),
                                   cookie=getattr(args, "baidu_cookie", None))
            if bp is None:
                eprint("! 百度：没配 BAIDU_COOKIE，能上传但生成不了 pan.baidu.com 链接")
            else:
                bp.login()
                sharer = bp
        else:
            eprint(f"! {name}：还没实现原生分享，只上传")
    except Exception as e:
        eprint(f"! {name} 分享器初始化失败：{e}")
        sharer = None
    _SHARER_CACHE[name] = sharer
    return sharer


def build_pans(args) -> list[Pan]:
    """造出一组目标网盘。不可用的跳过并告警，不让整条流水线崩。"""
    pans: list[Pan] = []
    for name in parse_pans(args):
        try:
            if name == "quark":
                uploader = Kuake(args.kuake, cookie=args.cookie)
            elif name == "baidu":
                uploader = BaiduPCS.from_env(binary=getattr(args, "baidupcs", None),
                                             cookie=getattr(args, "baidu_cookie", None))
                if uploader is None:
                    eprint("! 百度：没配 BAIDU_COOKIE，跳过")
                    continue
                uploader.login()
            else:
                eprint(f"! {name}：不支持的网盘（只支持 quark / baidu）")
                continue
        except Exception as e:
            eprint(f"! {name} 初始化失败：{e}")
            continue
        pans.append(Pan(name, uploader, _make_sharer(name, args), name))
    return pans


def _expected_size(it: dict) -> int | None:
    """下载时用来校验的期望字节数。

    源码 zip 的 size 是树统计估出来的（压缩前字节数），只能当量级参考：
    实测 ERRRC/xingcezhenti 估 43.7 MB、实际 zip 30.4 MB，拿它校验会一直
    报「大小不符」并无限重试。所以源码包一律不校验。
    """
    if it.get("kind") == "source-archive":
        return None
    return it.get("size")


def _need_download(args, it: dict, rec: dict, max_bytes: int,
                   max_file_mb: int, errors: list[str]) -> bool:
    """本地缺文件时按需补下载。返回 True 表示可以继续上传。"""
    local = Path(rec["local"])
    if local.is_file():
        return True
    if rec.get("status") == "skipped":
        return False
    if not it.get("url"):
        rec["status"] = "failed"
        rec["error"] = "本地文件缺失且无下载地址"
        errors.append(f"{it['name']}：本地文件缺失")
        return False
    if getattr(args, "no_download", False):
        rec["status"] = "pending"
        rec["error"] = "本地缺失（--no-download，未补下载）"
        errors.append(f"{it['name']}：本地缺失，未补下载")
        return False
    if max_bytes and (it.get("size") or 0) > max_bytes:
        rec["status"] = "too_big"
        rec["error"] = f"超过 --max-file-mb {max_file_mb}"
        errors.append(f"{it['name']}：{rec['error']}")
        return False
    eprint(f"  补下载 {it['name']}")
    try:
        if not it.get("size"):
            it["size"] = ghsource.head_size(it["url"], args.token)
            rec["size"] = it["size"]
        download(it["url"], local, expected_size=_expected_size(it),
                 token=args.token, label=it["name"],
                 workers=getattr(args, "workers", 6), accel=_accel(args))
        return True
    except Exception as e:
        rec["status"] = "failed"
        rec["error"] = f"补下载失败：{e}"
        errors.append(f"{it['name']}：{e}")
        return False


def _upload_to_pan(args, pan, work: Path, rdir: str, target: dict, state: dict,
                   state_path: Path, max_bytes: int, max_file_mb: int,
                   on_conflict: str, parallel: int, errors: list[str],
                   filtered: list[dict] | None, repo: dict) -> int:
    """把一个归档目录里的所有文件传到一个网盘。返回本轮新上传数量。"""
    pending = [it for it in target["items"]
               if state["items"][it["id"]].get("status") != "too_big"]
    if not pending:
        return 0
    try:
        pan.uploader.ensure_dir(rdir)
        remote = pan.uploader.list_dir(rdir)
    except Exception as e:
        errors.append(f"[{pan.name}] 网盘目录准备失败：{e}")
        return 0

    n_up = 0
    for it in pending:
        rec = state["items"][it["id"]]
        prec = rec.setdefault("pans", {}).setdefault(pan.name, {})
        # 这个网盘已经传过就别再传了——百度的 list_dir 是解析文本表格得来的，
        # 靠它判断「远端已有」不够稳，本地 state 才是准的。
        # 但必须核对远端路径：换了 --remote-root 之后旧记录不能算数。
        want_path = f"{rdir}/{it['name']}"
        if (prec.get("status") in ("uploaded", "skipped")
                and prec.get("path") == want_path
                and not getattr(args, "force", False)):
            continue
        if not _need_download(args, it, rec, max_bytes, max_file_mb, errors):
            save_state(state_path, state)
            continue
        local = Path(rec["local"])
        size = local.stat().st_size
        exist = remote.get(it["name"])

        # 有些客户端的 ls 给的是四舍五入的展示值（百度「1.4 GB」），直接跟本地
        # 字节数比必然不等，会被误判成同名冲突：旧文件被改成 .bak、再重传一份。
        # 所以大小对不上时，能用 meta 复核的就复核一次。
        if exist is not None and exist != -1 and exist != size:
            exact_size = getattr(pan.uploader, "size_of", None)
            if callable(exact_size):
                try:
                    real = exact_size(f"{rdir}/{it['name']}")
                except Exception:
                    real = None
                if real is not None:
                    exist = real
                    remote[it["name"]] = real

        if exist is not None and exist != -1 and (exist == size or on_conflict == "skip"):
            prec.update({"status": "skipped", "path": f"{rdir}/{it['name']}"})
            continue
        if exist == -1:
            prec.update({"status": "skipped", "path": f"{rdir}/{it['name']}",
                         "error": "远端同名目录"})
            continue

        if exist is not None and on_conflict == "replace":
            bak = f"{it['name']}.bak-{time.strftime('%Y%m%d%H%M%S')}"
            try:
                if hasattr(pan.uploader, "rename"):
                    pan.uploader.rename(f"{rdir}/{it['name']}", bak)
                elif hasattr(pan.uploader, "_run"):
                    pan.uploader._run(["rename", f"{rdir}/{it['name']}", bak], timeout=90)
            except Exception as e:
                eprint(f"    备份同名文件失败（继续覆盖）：{e}")

        eprint(f"  [{pan.name}] 上传 {it['name']}  ({human(size)})")
        try:
            pan.uploader.upload(local, f"{rdir}/{it['name']}", parallel=parallel)
            prec.clear()
            prec.update({"status": "uploaded", "path": f"{rdir}/{it['name']}"})
            remote[it["name"]] = size
            n_up += 1
        except Exception as e:
            prec.update({"status": "failed", "error": str(e)})
            errors.append(f"[{pan.name}] {it['name']}：{e}")
        save_state(state_path, state)

    # 归档说明
    try:
        note = work / "_归档说明.md"
        note.write_text(build_readme(repo, target, rdir, target["items"], filtered),
                        encoding="utf-8")
        pan.uploader.upload(note, f"{rdir}/_归档说明.md", parallel=parallel)
    except Exception as e:
        eprint(f"    归档说明上传失败（不影响主流程）：{e}")
    return n_up


def _aggregate_status(state: dict, target: dict) -> None:
    """把各网盘的结果汇总成条目的总状态。

    uploaded = 所有网盘都有；partial = 只有部分网盘有；failed = 一个都没有。
    """
    for it in target["items"]:
        rec = state["items"][it["id"]]
        if rec.get("status") == "too_big":
            continue
        pr = rec.get("pans") or {}
        if not pr:
            continue
        vals = [v.get("status") for v in pr.values()]
        if all(v in ("uploaded", "skipped") for v in vals):
            rec["status"] = "uploaded"
            rec["remote_path"] = next(
                (v.get("path") for v in pr.values() if v.get("path")), "")
        elif any(v in ("uploaded", "skipped") for v in vals):
            rec["status"] = "partial"
        else:
            rec["status"] = "failed"


def process_target(args, repo: dict, target: dict,
                   do_download: bool, do_upload: bool, do_share: bool,
                   filtered: list[dict] | None = None,
                   pans: list[Pan] | None = None) -> dict:
    pans = pans or []
    tag = target["tag"]
    work = cache_root(args) / slug(repo) / safe_seg(tag)
    files_dir = work / "files"
    files_dir.mkdir(parents=True, exist_ok=True)
    state_path = work / "state.json"
    state = load_state(state_path)
    state.update({"repo": repo["full_name"], "tag": tag})
    rdir = remote_dir(args.remote_root, repo, tag)
    state["remote_dir"] = rdir

    for it in target["items"]:
        state["items"].setdefault(it["id"], {})
        state["items"][it["id"]].update({
            "name": it["name"], "kind": it["kind"], "url": it["url"],
            "size": it.get("size"), "local": str(files_dir / it["name"]),
        })

    max_file_mb = getattr(args, "max_file_mb", 0) or 0
    on_conflict = getattr(args, "on_conflict", "replace")
    parallel = getattr(args, "parallel", 0) or 0
    max_bytes = max_file_mb * 1024 * 1024
    errors: list[str] = []

    # ---- 下载 ----
    if do_download:
        for n, it in enumerate(target["items"], 1):
            rec = state["items"][it["id"]]
            local = Path(rec["local"])
            if local.exists() and (not it.get("size") or local.stat().st_size == it["size"]):
                rec["status"] = "downloaded"
                continue
            if max_bytes and (it.get("size") or 0) > max_bytes:
                rec["status"] = "too_big"
                rec["error"] = f"超过 --max-file-mb {max_file_mb}"
                errors.append(f"{it['name']}：{rec['error']}")
                continue

            if not it.get("size"):
                it["size"] = ghsource.head_size(it["url"], args.token)
                rec["size"] = it["size"]

            eprint(f"  [{n}/{len(target['items'])}] 下载 {it['name']}")
            try:
                got = download(it["url"], local, expected_size=_expected_size(it),
                               token=args.token, label=it["name"],
                               workers=getattr(args, "workers", 6),
                               accel=_accel(args))
                rec["status"] = "downloaded"
                rec["size"] = got
                it["size"] = got
            except Exception as e:
                rec["status"] = "failed"
                rec["error"] = str(e)
                errors.append(f"{it['name']}：{e}")
            save_state(state_path, state)

    # ---- 上传（逐个网盘）----
    shares: dict = state.setdefault("shares", {})
    old_share = state.pop("share", None)
    if old_share and not shares:
        shares[old_share.get("provider") or "quark"] = old_share

    if do_upload and pans:
        for pan in pans:
            eprint(f"  ── {pan.name}（{pan.backend}）")
            _upload_to_pan(args, pan, work, rdir, target, state, state_path,
                           max_bytes, max_file_mb, on_conflict, parallel,
                           errors, filtered, repo)
        _aggregate_status(state, target)

    # ---- 分享（逐个网盘，各走原生接口）----
    if do_share and pans:
        ok_cnt = sum(1 for it in target["items"]
                     if state["items"][it["id"]].get("status")
                     in ("uploaded", "skipped", "partial"))
        for pan in pans:
            if pan.sharer is None:
                continue
            prev = shares.get(pan.name) or {}
            exp_ms = prev.get("expires_at") or 0
            # 分享必须指向同一个网盘目录——换了 --remote-root 还复用旧链接就是张冠李戴
            still_valid = (bool(prev.get("share_url"))
                           and prev.get("path", rdir) == rdir
                           and (not exp_ms or exp_ms > time.time() * 1000))
            if ok_cnt == 0:
                errors.append(f"[{pan.name}] 没有成功上传的文件，跳过分享")
                continue
            if still_valid and not getattr(args, "refresh_share", False):
                # 目录型分享是活的，新增文件自动可见；复用避免刷出一堆重复链接
                prev["share_url_pwd"] = link_with_pwd(prev.get("share_url"),
                                                     prev.get("passcode"))
                shares[pan.name] = prev
                eprint(f"  复用 {pan.name} 已有分享 {prev['share_url_pwd'] or prev['share_url']}")
                continue
            eprint(f"  创建 {pan.name} 分享链接 {rdir}")
            try:
                sh = pan.sharer.share(rdir, days=getattr(args, "days", 0),
                                      passcode=getattr(args, "passcode", True))
                sh.setdefault("provider", pan.name)
                sh["path"] = rdir
                sh["share_url_pwd"] = link_with_pwd(sh.get("share_url"), sh.get("passcode"))
                shares[pan.name] = sh
            except Exception as e:
                errors.append(f"[{pan.name}] 创建分享失败：{e}")

    save_state(state_path, state)

    rep = build_report(repo, target, rdir, state, shares, errors)
    (work / "report.json").write_text(json.dumps(rep, ensure_ascii=False, indent=2),
                                      encoding="utf-8")
    (work / "report.md").write_text(report_markdown(rep), encoding="utf-8")
    rep["_work_dir"] = str(work)
    return rep


def summarize(reps: list[dict], as_json: bool) -> None:
    if as_json:
        print(json.dumps({"ok": True, "results": reps}, ensure_ascii=False, indent=2))
        return
    print("\n" + "=" * 70)
    for r in reps:
        shares = r.get("shares") or {}
        print(f"仓库      {r['repo']['full_name']}")
        print(f"版本      {r['tag']}")
        print(f"网盘目录  {r['remote_dir']}")
        if shares:
            for pan, s in shares.items():
                link = s.get("share_url_pwd") or link_with_pwd(
                    s.get("share_url"), s.get("passcode"))
                print(f"分享      [{pan}] {link or '（未创建）'}")
                if s.get("passcode"):
                    print(f"提取码    [{pan}] {s['passcode']}")
        else:
            print("分享      （未创建）")
        st = r["stats"]
        print(f"文件      {st['ok']}/{st['total']} 个 · {human(st['bytes'])}")
        if r["errors"]:
            print(f"失败      {len(r['errors'])} 项")
            for e in r["errors"][:5]:
                print(f"          - {e}")
        print(f"报告      {r['_work_dir']}/report.md")
        print("-" * 70)


# --------------------------------------------------------------------------
# 子命令
# --------------------------------------------------------------------------

def add_source_args(p: argparse.ArgumentParser) -> None:
    p.add_argument("repo", help="owner/repo 或 https://github.com/owner/repo")
    p.add_argument("--release", default="latest",
                   help="latest（默认）| all | tag:v1.2.3")
    p.add_argument("--asset-glob", action="append", default=[],
                   help="只取匹配的 Release 资产，可多次；如 --asset-glob '*windows*'")
    p.add_argument("--exclude-glob", action="append", default=[], help="排除匹配的资产，可多次")
    p.add_argument("--max-assets", type=int, default=0, help="每个 Release 最多取几个资产（0=不限）")
    p.add_argument("--accelerator", default="doget",
                   help="下载加速通道：doget（默认，doget.nocsdn.com）| none")
    p.add_argument("--workers", type=int, default=6,
                   help="分段下载的并发连接数（默认 6；1=单连接。仅对支持 Range 的文件生效）")
    p.add_argument("--common", dest="common", action="store_true", default=None,
                   help="只留常见产物（默认开）：砍 32 位/armv6/v7/rpm/pkg/ipa，同平台同架构只留一种格式")
    p.add_argument("--all-assets", dest="common", action="store_false",
                   help="不过滤，Release 资产全量归档")
    p.add_argument("--no-readme", action="store_true", help="不把仓库 README 原文放进归档目录")
    p.add_argument("--include-source", action="store_true", help="额外归档源码 zip")
    p.add_argument("--max-links", type=int, default=5, help="README 直链最多补几个（默认 5）")
    p.add_argument("--no-links", action="store_true", help="不解析 README 链接")
    p.add_argument("--link", action="append", default=[], help="手动追加要归档的直链，可多次")
    p.add_argument("--remote-root", default=DEFAULT_ROOT,
                   help=f"网盘根目录（默认 {DEFAULT_ROOT}）")
    p.add_argument("--cache-dir", default=None, help="本地缓存目录")
    p.add_argument("--token", default=None, help="GitHub token（默认读 GITHUB_TOKEN）")
    p.add_argument("--json", action="store_true", help="输出机器可读 JSON")


def add_upload_args(p: argparse.ArgumentParser) -> None:
    p.add_argument("--days", type=int, default=0, help="分享有效期 0=永久(默认) 1/7/30")
    p.add_argument("--passcode", dest="passcode", action="store_true", default=True,
                   help="分享带提取码并把码拼进链接（默认开）")
    p.add_argument("--no-passcode", dest="passcode", action="store_false",
                   help="不要提取码（百度仍会强制给一个）")
    p.add_argument("--kuake", default=None, help="kuake 可执行文件路径")
    p.add_argument("--cookie", default=None, help="夸克 Cookie（默认读 KUAKE_COOKIE 或 .env）")
    p.add_argument("--parallel", type=int, default=0, help="上传并行度 1-16（0=服务端决定）")
    p.add_argument("--on-conflict", choices=["skip", "replace"], default="replace",
                   help="远端同名文件处理：replace（默认，旧文件改名 .bak）| skip")
    p.add_argument("--max-file-mb", type=int, default=0, help="单文件大小上限 MB（0=不限）")
    p.add_argument("--no-share", action="store_true", help="只上传，不创建分享链接")
    p.add_argument("--pan", action="append", default=[],
                   help="目标网盘，可多次：quark / baidu。默认读 GH2PAN_PANS，"
                        "再没有就 quark+baidu 两个都传")
    p.add_argument("--baidupcs", default=None,
                   help="BaiduPCS-Go 可执行文件路径（默认在 tools/ 里找）")
    p.add_argument("--baidu-cookie", default=None,
                   help="百度 Cookie（默认读 BAIDU_COOKIE 或 .env），需含 BDUSS、STOKEN")
    p.add_argument("--force", action="store_true",
                   help="无视 state 里「已上传」的记录，强制重传")
    p.add_argument("--no-download", action="store_true",
                   help="只传本地已下好的文件，缺的不补下载（先出结果、稍后补全用）")
    p.add_argument("--refresh-share", action="store_true",
                   help="强制重新创建分享链接（默认复用未过期的旧链接）")


def cmd_doctor(args) -> int:
    info: dict = {"python": sys.version.split()[0], "checks": []}
    ok = True

    def add(name: str, passed: bool, detail: str) -> None:
        nonlocal ok
        ok = ok and passed
        info["checks"].append({"name": name, "ok": passed, "detail": detail})

    add("Python >= 3.8", sys.version_info >= (3, 8), sys.version.split()[0])

    try:
        kk = Kuake(args.kuake, cookie=args.cookie)
        ver = kk.version()
        add("kuake 可执行文件", True, f"{kk.binary}（{ver}）")
        info["kuake"] = {"path": str(kk.binary), "version": ver}
    except KuakeError as e:
        add("kuake 可执行文件", False, str(e))
        kk = None

    try:
        bp = BaiduPCS(binary=getattr(args, "baidupcs", None))
        ver = bp.version()
        add("BaiduPCS-Go 可执行文件", True, f"{bp.binary}（{ver}）")
        info["baidupcs"] = {"path": str(bp.binary), "version": ver}
    except Exception as e:
        add("BaiduPCS-Go 可执行文件", False, str(e)[:120])
        bp = None

    cookie = args.cookie or os.environ.get("KUAKE_COOKIE") or _dotenv_cookie()
    add("夸克 Cookie", bool(cookie), "已配置" if cookie else
        "未配置：设 KUAKE_COOKIE，或在项目根目录放 .env（见 .env.example）")
    info["cookie_configured"] = bool(cookie)

    if kk and cookie:
        try:
            u = kk.user()
            name = u.get("nickname") or u.get("nick_name") or u.get("name") or "（已登录）"
            add("夸克登录态", True, f"{name} · 容量 {human(u.get('total_capacity'))}")
            info["user"] = {k: v for k, v in u.items() if k in
                            ("nickname", "nick_name", "name", "total_capacity", "use_capacity", "member_type")}
        except KuakeError as e:
            add("夸克登录态", False, f"Cookie 可能已过期：{e}")

    bd_cookie = (getattr(args, "baidu_cookie", None)
                 or os.environ.get("BAIDU_COOKIE") or "").strip()
    add("百度 Cookie", bool(bd_cookie), "已配置" if bd_cookie else
        "未配置：设 BAIDU_COOKIE（整段浏览器 Cookie，至少含 BDUSS、STOKEN）")
    info["baidu_cookie_configured"] = bool(bd_cookie)

    if bp and bd_cookie:
        try:
            bp.cookie = bd_cookie
            u = bp.login()
            add("百度登录态", True,
                f"{u.get('name') or '（已登录）'} · uid {u.get('uid')} · {bp.quota()}")
            info["baidu"] = {"uid": u.get("uid"), "name": u.get("name")}
        except Exception as e:
            add("百度登录态", False, f"Cookie 可能已过期：{str(e)[:150]}")

    try:
        r = ghsource.api_get("/rate_limit", args.token)
        core = (r or {}).get("resources", {}).get("core", {})
        add("GitHub API", True, f"剩余 {core.get('remaining')}/{core.get('limit')} 次")
        info["github_rate"] = core
    except Exception as e:
        add("GitHub API", False, str(e))

    try:
        (HOME).mkdir(parents=True, exist_ok=True)
        probe = HOME / ".write-test"
        probe.write_text("ok", encoding="utf-8")
        probe.unlink()
        add("缓存目录可写", True, str(HOME))
    except Exception as e:
        add("缓存目录可写", False, str(e))

    if args.json:
        print(json.dumps(info, ensure_ascii=False, indent=2))
    else:
        print(f"gh2pan {VERSION} · 环境自检\n")
        for c in info["checks"]:
            print(f"  [{'✓' if c['ok'] else '✗'}] {c['name']}: {c['detail']}")
        print()
    return 0 if ok else 1


def load_dotenv(path: Path | None = None) -> None:
    """把 .env 注入环境变量（不覆盖已有值）。

    先看项目根目录，再看 `~/.gh2pan/.env`——skill 被复制到
    `~/.workbuddy/skills/gh2pan` 之后，凭证就靠后者带过去，
    否则换个工作目录跑就找不到 Cookie。

    Cookie 这类东西只走环境，不进代码、不进日志。
    """
    if path is not None:
        cands = [Path(path)]
    else:
        cands = [Path(__file__).resolve().parent.parent / ".env", HOME / ".env"]
    for env in cands:
        if not env.is_file():
            continue
        for line in env.read_text(encoding="utf-8", errors="replace").splitlines():
            line = line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            k, v = line.split("=", 1)
            k, v = k.strip(), v.strip().strip("'\"")
            if k and k not in os.environ:
                os.environ[k] = v


def _dotenv_cookie() -> str:
    env = PROJECT_ROOT / ".env"
    if not env.is_file():
        return ""
    for line in env.read_text(encoding="utf-8", errors="replace").splitlines():
        line = line.strip()
        if line.startswith("KUAKE_COOKIE=") and not line.startswith("#"):
            return line.split("=", 1)[1].strip().strip("'\"")
    return ""


def source_kwargs(args) -> dict:
    """CLI 参数 → ghsource.discover 的关键字参数。

    --common 默认开；但用户一旦自己给了 --asset-glob，就说明他知道要什么，不再替他筛。
    """
    common = getattr(args, "common", None)
    if common is None:
        common = not bool(getattr(args, "asset_glob", None))
    return dict(
        token=getattr(args, "token", None),
        release=getattr(args, "release", "latest"),
        asset_globs=getattr(args, "asset_glob", None) or [],
        exclude_globs=getattr(args, "exclude_glob", None) or [],
        max_assets=getattr(args, "max_assets", 0),
        include_source=getattr(args, "include_source", False),
        include_links=not getattr(args, "no_links", False),
        max_links=getattr(args, "max_links", 5),
        extra_links=getattr(args, "link", None) or [],
        include_readme=not getattr(args, "no_readme", False),
        common=common,
    )


def cmd_plan(args) -> int:
    disc = ghsource.discover(args.repo, **source_kwargs(args))
    repo = disc["repo"]
    if args.json:
        out = {"repo": repo, "warnings": disc["warnings"], "targets": []}
        for t in disc["targets"]:
            out["targets"].append({
                "tag": t["tag"], "release": t["release"],
                "remote_dir": remote_dir(args.remote_root, repo, t["tag"]),
                "items": t["items"], "links": t["links"],
                "total_size": ghsource.total_size(t["items"]),
            })
        print(json.dumps(out, ensure_ascii=False, indent=2))
        return 0

    print(f"\n{repo['full_name']}  ★{repo['stars']}  {repo.get('license') or '未声明许可证'}")
    if repo.get("description"):
        print(f"{repo['description'][:100]}")
    for w in disc["warnings"]:
        print(f"! {w}")
    for t in disc["targets"]:
        print_plan(t, repo, remote_dir(args.remote_root, repo, t["tag"]),
                   disc.get("filtered"))
    print()
    return 0


def _prepare(args):
    disc = ghsource.discover(args.repo, **source_kwargs(args))
    return (disc["repo"], disc["targets"], disc["warnings"],
            disc.get("filtered") or [])


def _run_common(args, do_download: bool, do_upload: bool, do_share: bool) -> int:
    repo, targets, warnings, filtered = _prepare(args)
    for w in warnings:
        eprint(f"! {w}")

    if getattr(args, "dry_run", False):
        if args.json:
            print(json.dumps({"ok": True, "dry_run": True, "repo": repo["full_name"],
                              "targets": [{"tag": t["tag"], "items": t["items"]}
                                          for t in targets]}, ensure_ascii=False, indent=2))
        else:
            print(f"{repo['full_name']}（dry-run，不下载不上传）")
            for t in targets:
                print_plan(t, repo, remote_dir(args.remote_root, repo, t["tag"]),
                           filtered)
        return 0

    pans: list[Pan] = []
    if do_upload or do_share:
        pans = build_pans(args)
        if not pans:
            eprint("! 没有可用的网盘目标，只下载不上传")
        else:
            desc = "、".join(f"{p.name}({p.backend})" for p in pans)
            eprint(f"  目标网盘：{desc}")
            no_share = [p.name for p in pans if p.sharer is None]
            if do_share and no_share:
                eprint(f"  ! 这些网盘只能传不能分享：{', '.join(no_share)}")

    reps = []
    for t in targets:
        rep = process_target(args, repo, t, do_download, do_upload, do_share,
                             filtered, pans)
        reps.append(rep)

    summarize(reps, args.json)
    failed = sum(len(r["errors"]) for r in reps)
    return 2 if failed else 0


def cmd_fetch(args) -> int:
    return _run_common(args, True, False, False)


def cmd_push(args) -> int:
    return _run_common(args, False, True, not args.no_share)


def cmd_run(args) -> int:
    return _run_common(args, True, True, not args.no_share)


def cmd_status(args) -> int:
    base = cache_root(args)
    if not base.is_dir():
        print("还没有任何归档记录。")
        return 0
    rows = []
    for st in sorted(base.glob("*/*/state.json")):
        try:
            s = json.loads(st.read_text(encoding="utf-8"))
        except Exception:
            continue
        items = s.get("items") or {}
        ok = sum(1 for v in items.values()
                 if v.get("status") in ("uploaded", "skipped", "partial"))
        shares = s.get("shares") or {}
        if not shares and s.get("share"):
            shares = {"quark": s["share"]}
        rows.append({
            "repo": s.get("repo", "?"), "tag": s.get("tag", "?"),
            "items": f"{ok}/{len(items)}",
            "shares": {k: (v or {}).get("share_url_pwd")
                       or link_with_pwd((v or {}).get("share_url"), (v or {}).get("passcode"))
                       or "—" for k, v in shares.items()},
            "updated": s.get("updated_at", "")[:19],
        })
    if args.json:
        print(json.dumps(rows, ensure_ascii=False, indent=2))
        return 0
    if not rows:
        print("还没有任何归档记录。")
        return 0
    print(f"{'仓库':<38} {'版本':<14} {'文件':<8} {'更新时间':<20} 分享链接")
    for r in rows:
        sh = list(r["shares"].items())
        first = f"[{sh[0][0]}] {sh[0][1]}" if sh else "—"
        print(f"{r['repo']:<38} {r['tag']:<14} {r['items']:<8} {r['updated']:<20} {first}")
        for k, v in sh[1:]:
            print(f"{'':<38} {'':<14} {'':<8} {'':<20} [{k}] {v}")
    return 0


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        prog="gh2pan",
        description="把 GitHub 仓库的 Release 资产 / 源码归档 / README 直链存进夸克网盘，并生成分享链接。",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="""示例:
  python scripts/gh2pan.py doctor
  python scripts/gh2pan.py plan guohuiyuan/go-music-dl
  python scripts/gh2pan.py run  guohuiyuan/go-music-dl --asset-glob '*windows*'
  python scripts/gh2pan.py run  eternity4719/HowToLiveBetter --days 0
""",
    )
    p.add_argument("-v", "--version", action="version", version=f"gh2pan {VERSION}")
    sub = p.add_subparsers(dest="cmd", required=True)

    sp = sub.add_parser("doctor", help="检查 Python / kuake / Cookie / GitHub API 是否就绪")
    sp.add_argument("--kuake", default=None)
    sp.add_argument("--cookie", default=None)
    sp.add_argument("--token", default=None)
    sp.add_argument("--json", action="store_true")
    sp.set_defaults(func=cmd_doctor)

    sp = sub.add_parser("plan", help="只列出会被归档的资源，不下载不上传")
    add_source_args(sp)
    sp.set_defaults(func=cmd_plan)

    sp = sub.add_parser("fetch", help="只下载到本地缓存")
    add_source_args(sp)
    sp.set_defaults(func=cmd_fetch)

    sp = sub.add_parser("push", help="只上传+分享（复用已下载文件）")
    add_source_args(sp)
    add_upload_args(sp)
    sp.add_argument("--dry-run", action="store_true")
    sp.set_defaults(func=cmd_push)

    sp = sub.add_parser("run", help="全流程：发现 → 下载 → 上传 → 分享")
    add_source_args(sp)
    add_upload_args(sp)
    sp.add_argument("--dry-run", action="store_true", help="只发现并打印计划")
    sp.set_defaults(func=cmd_run)

    sp = sub.add_parser("status", help="查看本地归档进度与已生成的分享链接")
    sp.add_argument("--cache-dir", default=None)
    sp.add_argument("--json", action="store_true")
    sp.set_defaults(func=cmd_status)

    return p


def main(argv: list[str] | None = None) -> int:
    load_dotenv()
    args = build_parser().parse_args(argv)
    try:
        return args.func(args)
    except (ghsource.GitHubError, KuakeError, downloader.DownloadError, ValueError) as e:
        if getattr(args, "json", False):
            print(json.dumps({"ok": False, "error": str(e)}, ensure_ascii=False, indent=2))
        eprint(f"\n错误：{e}")
        return 1
    except KeyboardInterrupt:
        eprint("\n已中断。已下载的分片保留，下次运行会续传。")
        return 130


if __name__ == "__main__":
    sys.exit(main())
