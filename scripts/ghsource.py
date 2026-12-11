#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""ghsource —— 把 GitHub 仓库解析成「可归档资源」清单。

只做发现，不下载、不上传。网络请求全部走 api.github.com，
可用 GITHUB_TOKEN / GH_TOKEN 提升配额（未认证 60 次/小时，够用但容易踩线）。
"""

from __future__ import annotations

import base64
import hashlib
import json
import os
import pathlib
import re
import time
import urllib.error
import urllib.parse
import urllib.request

API = "https://api.github.com"
UA = "gh2quark/1.0"

# 能直接下载成文件的扩展名（按 URL path 判断，长的放前面）
FILE_EXTS = (
    ".tar.gz", ".tar.xz", ".tar.bz2", ".tar.zst",
    ".tgz", ".txz", ".tbz2",
    ".zip", ".7z", ".rar", ".gz", ".xz", ".bz2", ".zst",
    ".pdf", ".epub", ".mobi", ".azw3", ".djvu",
    ".apk", ".ipa", ".exe", ".msi", ".msix", ".dmg", ".pkg", ".deb", ".rpm",
    ".appimage", ".app", ".iso", ".img", ".bin", ".jar", ".whl",
    ".mp4", ".mkv", ".webm", ".mp3", ".flac", ".wav", ".m4a",
    ".csv", ".tsv", ".xlsx", ".xls", ".docx", ".doc", ".pptx", ".ppt",
    ".txt", ".md", ".json", ".yaml", ".yml", ".sqlite", ".db",
)

# 图片类一律当噪声（徽章、截图）
IMAGE_EXTS = (".png", ".jpg", ".jpeg", ".gif", ".svg", ".webp", ".ico", ".bmp")

# 网盘类：能识别，但无法直接下载归档，只做记录
NETDISK_HOSTS = (
    "pan.quark.cn", "pan.baidu.com", "aliyundrive.com", "alipan.com",
    "123pan.com", "123684.com", "lanzou.com", "lanzoui.com", "lanzoux.com",
    "lanzouw.com", "lanzn.com", "cowtransfer.com", "wetransfer.com",
    "drive.google.com", "mega.nz", "dropbox.com", "1drv.ms", "onedrive.live.com",
    "ctfile.com", "115.com", "cloud.189.cn", "jianguoyun.com",
)

# 纯装饰/统计类链接
NOISE_HOSTS = (
    "img.shields.io", "shields.io", "badgen.net", "badge.fury.io",
    "travis-ci.org", "travis-ci.com", "circleci.com", "codecov.io",
    "gitter.im", "discord.gg", "discord.com", "twitter.com", "x.com",
    "star-history.com", "api.star-history.com", "visitor-badge.laobi.icu",
    "komarev.com", "profile-counter.glitch.me", "hits.seeyoufarm.com",
    "github.com",  # 下面再放行 release/archive 之外的 github 链接同样丢弃
)


class GitHubError(RuntimeError):
    """GitHub API 调用失败。"""


# --------------------------------------------------------------------------
# 仓库标识解析
# --------------------------------------------------------------------------

def parse_repo(spec: str) -> tuple[str, str]:
    """把 `owner/repo`、完整 URL、SSH 地址统一成 (owner, repo)。"""
    s = (spec or "").strip()
    if not s:
        raise ValueError("仓库不能为空")

    s = s.split("#", 1)[0].split("?", 1)[0]
    s = s.rstrip("/")
    if s.endswith(".git"):
        s = s[:-4]

    m = re.match(r"^(?:https?://)?(?:www\.)?github\.com/([^/]+)/([^/]+)$", s, re.I)
    if m:
        return m.group(1), m.group(2)

    m = re.match(r"^git@github\.com:([^/]+)/([^/]+)$", s, re.I)
    if m:
        return m.group(1), m.group(2)

    m = re.match(r"^([A-Za-z0-9_.-]+)/([A-Za-z0-9_.-]+)$", s)
    if m:
        return m.group(1), m.group(2)

    raise ValueError(f"看不懂的仓库标识：{spec!r}（要 owner/repo 或 GitHub 链接）")


# --------------------------------------------------------------------------
# HTTP
# --------------------------------------------------------------------------

def _headers(token: str | None, accept: str | None = None) -> dict:
    h = {
        "User-Agent": UA,
        "Accept": accept or "application/vnd.github+json",
        "X-GitHub-Api-Version": "2022-11-28",
    }
    if token:
        h["Authorization"] = f"Bearer {token}"
    return h


def _open(url: str, token: str | None, accept: str | None = None, timeout: int = 40):
    req = urllib.request.Request(url, headers=_headers(token, accept))
    return urllib.request.urlopen(req, timeout=timeout)


_API_CACHE_TTL = 600          # 秒；仓库元数据十分钟内基本不变
_API_CACHE_DIR = pathlib.Path.home() / ".gh2quark" / "apicache"


def _cache_path(url: str) -> pathlib.Path:
    h = hashlib.sha256(url.encode("utf-8")).hexdigest()[:24]
    return _API_CACHE_DIR / f"{h}.json"


def _cache_read(url: str):
    p = _cache_path(url)
    try:
        if not p.is_file() or time.time() - p.stat().st_mtime > _API_CACHE_TTL:
            return None
        return json.loads(p.read_text(encoding="utf-8"))["v"]
    except Exception:
        return None


def _cache_write(url: str, value) -> None:
    try:
        _API_CACHE_DIR.mkdir(parents=True, exist_ok=True)
        _cache_path(url).write_text(
            json.dumps({"url": url, "v": value}, ensure_ascii=False), encoding="utf-8")
    except Exception:
        pass


def api_get(path: str, token: str | None = None, params: dict | None = None,
            raw: bool = False, retries: int = 3):
    """GET api.github.com/{path}。404 直接返回 None，其余错误抛 GitHubError。

    未认证只有 60 次/小时，而一次 plan 要打 4~5 个接口，所以成功响应落一份
    十分钟的本地缓存——同一仓库反复 plan 不会再消耗配额。
    """
    url = API + path
    if params:
        url += "?" + urllib.parse.urlencode(params)

    cached = _cache_read(url)
    if cached is not None:
        return cached

    last = None
    for attempt in range(retries):
        try:
            with _open(url, token, "application/vnd.github.raw" if raw else None) as r:
                body = r.read()
            if raw:
                value = body.decode("utf-8", "replace")
            else:
                value = json.loads(body.decode("utf-8"))
            _cache_write(url, value)
            return value
        except urllib.error.HTTPError as e:
            if e.code == 404:
                return None
            if e.code in (403, 429):
                remaining = e.headers.get("X-RateLimit-Remaining")
                reset = e.headers.get("X-RateLimit-Reset")
                if remaining == "0" and reset:
                    when = time.strftime("%H:%M:%S", time.localtime(int(reset)))
                    raise GitHubError(
                        f"GitHub API 配额用尽（{when} 重置）。设置 GITHUB_TOKEN 可提到 5000 次/小时。"
                    ) from e
                raise GitHubError(f"GitHub 拒绝请求（HTTP {e.code}）：{_err_body(e)}") from e
            last = e
            if e.code < 500:
                raise GitHubError(f"GitHub 返回 HTTP {e.code}：{_err_body(e)}") from e
        except (urllib.error.URLError, TimeoutError) as e:
            last = e
        if attempt < retries - 1:
            time.sleep(1.5 * (attempt + 1))

    raise GitHubError(f"访问 GitHub 失败：{last}")


def _err_body(e: urllib.error.HTTPError) -> str:
    try:
        data = json.loads(e.read().decode("utf-8", "replace"))
        return str(data.get("message") or "")[:300]
    except Exception:
        return ""


# --------------------------------------------------------------------------
# 仓库 / Release
# --------------------------------------------------------------------------

def repo_meta(owner: str, repo: str, token: str | None = None) -> dict:
    data = api_get(f"/repos/{owner}/{repo}", token)
    if data is None:
        raise GitHubError(f"仓库不存在或无权访问：{owner}/{repo}")
    lic = data.get("license") or {}
    return {
        "owner": data["owner"]["login"],
        "name": data["name"],
        "full_name": data["full_name"],
        "url": data["html_url"],
        "description": (data.get("description") or "").strip(),
        "default_branch": data.get("default_branch") or "main",
        "license": lic.get("spdx_id") or "",
        "license_name": lic.get("name") or "",
        "stars": data.get("stargazers_count") or 0,
        "size_kb": data.get("size") or 0,
        "homepage": (data.get("homepage") or "").strip(),
        "archived": bool(data.get("archived")),
        "language": data.get("language") or "",
    }


def list_releases(owner: str, repo: str, token: str | None = None, limit: int = 30) -> list[dict]:
    data = api_get(f"/repos/{owner}/{repo}/releases", token, {"per_page": limit})
    if not data:
        return []
    return [r for r in data if not r.get("draft")]


def get_release_by_tag(owner: str, repo: str, tag: str, token: str | None = None) -> dict | None:
    return api_get(f"/repos/{owner}/{repo}/releases/tags/{urllib.parse.quote(tag)}", token)


def select_releases(owner: str, repo: str, selector: str, token: str | None = None) -> list[dict]:
    """selector: latest | all | tag:<t>。返回 release 列表（可能为空）。"""
    sel = (selector or "latest").strip()

    if sel == "all":
        rels = list_releases(owner, repo, token)
        return rels

    if sel.startswith("tag:"):
        tag = sel[4:].strip()
        rel = get_release_by_tag(owner, repo, tag, token)
        if rel is None:
            raise GitHubError(f"找不到 tag 为 {tag} 的 Release")
        return [rel]

    # latest：优先 /releases/latest（它忽略 prerelease/draft），失败退到列表第一条
    rel = api_get(f"/repos/{owner}/{repo}/releases/latest", token)
    if rel:
        return [rel]
    rels = list_releases(owner, repo, token, limit=10)
    return rels[:1]


def _rel_summary(rel: dict) -> dict:
    return {
        "tag": rel.get("tag_name") or "",
        "name": rel.get("name") or rel.get("tag_name") or "",
        "published_at": rel.get("published_at") or "",
        "prerelease": bool(rel.get("prerelease")),
        "url": rel.get("html_url") or "",
        "body": rel.get("body") or "",
    }


# --------------------------------------------------------------------------
# README 链接
# --------------------------------------------------------------------------

_MD_LINK = re.compile(r"\[([^\]\n]{0,120})\]\((https?://[^)\s]+)\)")
_BARE_URL = re.compile(r"(?<![\w(\[<])(https?://[^\s)\]<>\"'，。；]+)")


def _ext_of(url: str) -> str:
    path = urllib.parse.urlparse(url).path.lower()
    for ext in FILE_EXTS:
        if path.endswith(ext):
            return ext
    return ""


def classify_link(url: str, owner: str, repo: str) -> tuple[str, str]:
    """返回 (kind, reason)。kind ∈ file / netdisk / reference / skip。"""
    try:
        p = urllib.parse.urlparse(url)
    except Exception:
        return "skip", "URL 解析失败"

    host = (p.hostname or "").lower()
    if not host:
        return "skip", "无主机名"

    # 文档里的本地示例地址（localhost:8080 之类）没有归档价值
    if host in ("localhost", "127.0.0.1", "0.0.0.0", "::1") or host.endswith(".local"):
        return "skip", "本地示例地址"
    if host.startswith("star-history.") or host.startswith("api.star-history."):
        return "skip", "Star 历史图"

    if host in NOISE_HOSTS:
        # github.com 下只丢弃「同仓库」与「仓库内文件」链接，release/archive 保留
        if host == "github.com":
            seg = [s for s in p.path.split("/") if s]
            if len(seg) >= 2 and seg[0].lower() == owner.lower() and seg[1].lower() == repo.lower():
                return "skip", "指向仓库自身"
            if len(seg) >= 4 and seg[2] in ("blob", "tree", "issues", "pull"):
                return "skip", "仓库内页面"
            return "skip", "GitHub 页面（不是可下载资源）"
        return "skip", f"装饰/统计链接（{host}）"

    if any(host == h or host.endswith("." + h) for h in NETDISK_HOSTS):
        return "netdisk", "网盘链接，无法直接归档"

    path = p.path.lower()
    if path.endswith(IMAGE_EXTS):
        return "skip", "图片"

    if _ext_of(url):
        return "file", "直链文件"

    return "reference", "普通网页"


def readme_links(owner: str, repo: str, token: str | None = None) -> list[dict]:
    """抓 README，抽出外链并分类。返回 [{url,text,kind,reason}]。"""
    text = api_get(f"/repos/{owner}/{repo}/readme", token, raw=True)
    if not text:
        return []

    found: list[dict] = []
    seen: set[str] = set()

    def push(url: str, label: str) -> None:
        url = url.strip().rstrip(".,;:)]}'\"")
        if not url or url in seen:
            return
        seen.add(url)
        kind, reason = classify_link(url, owner, repo)
        if kind == "skip":
            return
        found.append({"url": url, "text": (label or "").strip()[:120], "kind": kind, "reason": reason})

    for m in _MD_LINK.finditer(text):
        push(m.group(2), m.group(1))
    for m in _BARE_URL.finditer(text):
        push(m.group(1), "")

    return found


# --------------------------------------------------------------------------
# 组装清单
# --------------------------------------------------------------------------

def _safe_name(name: str) -> str:
    name = re.sub(r"[\\/:*?\"<>|\r\n\t]", "_", name).strip()
    name = name.strip(". ")
    return name[:180] or "unnamed"


def _dedupe_names(items: list[dict]) -> None:
    used: dict[str, int] = {}
    for it in items:
        base = it["name"]
        if base not in used:
            used[base] = 1
            continue
        stem, dot, ext = base.rpartition(".")
        for n in range(2, 1000):
            cand = f"{stem}-{n}.{ext}" if dot else f"{base}-{n}"
            if cand not in used:
                used[cand] = 1
                it["name"] = cand
                break


def _match_any(name: str, patterns: list[str]) -> bool:
    import fnmatch
    return any(fnmatch.fnmatch(name, p) for p in patterns)


# --------------------------------------------------------------------------
# 常见产物筛选（--common）
# --------------------------------------------------------------------------
# 一个 Release 挂 40+ 个资产是常态，但真正有人下的就那么十来个。
# 冷门架构（32 位 x86、armv6/v7）和冷门格式（rpm、pkg、ipa）先砍掉，
# 同一「变体 × 平台 × 架构」再只留一种最省事的格式。

_EXTS = (".tar.gz", ".appimage", ".zip", ".dmg", ".pkg", ".deb", ".rpm",
         ".apk", ".ipa", ".exe", ".msi", ".sha256", ".sig", ".txt", ".asc")

# 小体积校验文件一律保留：它们本来就是给人核对用的
_KEEP_ALWAYS = (".sha256", ".sha512", ".md5", ".sig", ".asc", "checksums")

_COLD_ARCH = (
    (re.compile(r"(^|[_\-.])386($|[_\-.])"), "32 位 x86"),
    (re.compile(r"armv6"), "ARMv6"),
    (re.compile(r"armv7"), "ARMv7"),
    (re.compile(r"(^|[_\-.])arm($|[_\-.])"), "32 位 ARM"),
)

_FORMAT_PRIORITY = {
    "windows": [".zip", ".exe", ".msi"],
    "macos": [".dmg", ".pkg", ".tar.gz", ".zip"],
    "linux": [".appimage", ".deb", ".tar.gz", ".rpm"],
    "android": [".apk"],
}


def _plat_arch(name: str) -> tuple[str, str]:
    n = name.lower()
    if n.endswith(".apk"):
        plat = "android"
    elif n.endswith(".ipa") or "-ios-" in n:
        plat = "ios"
    elif "windows" in n or n.endswith((".exe", ".msi")):
        plat = "windows"
    elif "darwin" in n or "macos" in n or "osx" in n:
        plat = "macos"
    elif "linux" in n:
        plat = "linux"
    else:
        plat = "other"

    arch = "any"
    for kw, val in (("arm64", "arm64"), ("aarch64", "arm64"),
                    ("amd64", "amd64"), ("x86_64", "amd64"),
                    ("386", "386"), ("armv7", "armv7"), ("armv6", "armv6"),
                    ("universal", "universal")):
        if kw in n:
            arch = val
            break
    return plat, arch


def _variant_of(name: str) -> str:
    n = name.lower()
    for ext in _EXTS:
        if n.endswith(ext):
            n = n[: -len(ext)]
            break
    for w in ("windows", "darwin", "macos", "linux", "android", "amd64",
              "arm64", "aarch64", "x86_64", "386", "armv6", "armv7",
              "universal", "unsigned"):
        n = n.replace(w, "")
    n = re.sub(r"[_\-.]{2,}", "-", n).strip("_-.")
    return n or "main"


def _fmt_rank(name: str, plat: str) -> int:
    n = name.lower()
    order = _FORMAT_PRIORITY.get(plat) or []
    for i, ext in enumerate(order):
        if n.endswith(ext):
            return i
    return len(order) + 1


def common_filter(items: list[dict]) -> tuple[list[dict], list[dict]]:
    """挑出常见产物。返回 (保留, 被丢弃的[{name, reason}])。"""
    dropped: list[dict] = []
    kept: list[dict] = []

    # 第一轮：砍冷门架构与冷门格式
    stage1: list[dict] = []
    for it in items:
        name = it["name"]
        low = name.lower()
        if it.get("kind") in ("repo-readme",) or any(k in low for k in _KEEP_ALWAYS):
            stage1.append(it)
            continue
        if low.endswith(".ipa") or "-ios-" in low:
            dropped.append({"name": name, "reason": "iOS 侧载包"})
            continue
        if low.endswith(".apk") and "x86" in low:
            dropped.append({"name": name, "reason": "安卓模拟器专用"})
            continue
        # Windows on ARM 桌面版装机量极小，留着只会让清单变长
        if "windows" in low and "arm64" in low:
            dropped.append({"name": name, "reason": "Windows ARM64"})
            continue
        cold = next((why for pat, why in _COLD_ARCH if pat.search(low)), None)
        if cold:
            dropped.append({"name": name, "reason": cold})
            continue
        if low.endswith((".rpm", ".pkg")):
            dropped.append({"name": name, "reason": "冷门安装格式"})
            continue
        stage1.append(it)

    # 第二轮：同一「变体 × 平台 × 架构」只留一种格式
    groups: dict[tuple, list[dict]] = {}
    for it in stage1:
        low = it["name"].lower()
        if it.get("kind") == "repo-readme" or any(k in low for k in _KEEP_ALWAYS):
            kept.append(it)
            continue
        plat, arch = _plat_arch(it["name"])
        key = (_variant_of(it["name"]), plat, arch)
        groups.setdefault(key, []).append(it)

    for (variant, plat, arch), group in groups.items():
        if len(group) == 1:
            kept.append(group[0])
            continue
        group = sorted(group, key=lambda x: _fmt_rank(x["name"], plat))
        kept.append(group[0])
        for it in group[1:]:
            dropped.append({"name": it["name"], "reason": f"同平台已有更优格式（{group[0]['name']}）"})

    # 第三轮：主文件被砍掉的校验文件（.sha256 之类）也一并砍，别留孤儿
    kept_names = {it["name"].lower() for it in kept}
    for it in list(kept):
        low = it["name"].lower()
        for suf in (".sha256", ".sha512", ".md5", ".sig", ".asc"):
            if low.endswith(suf):
                stem = it["name"][: -len(suf)]
                if stem.lower() not in kept_names:
                    kept.remove(it)
                    dropped.append({"name": it["name"], "reason": f"对应主文件未归档（{stem}）"})
                break

    # 保持原有顺序
    order = {it["id"]: i for i, it in enumerate(items)}
    kept.sort(key=lambda x: order.get(x["id"], 999))
    return kept, dropped



def _build_items(rel: dict | None, meta: dict, asset_globs: list[str],
                 exclude_globs: list[str], max_assets: int) -> list[dict]:
    items: list[dict] = []
    if not rel:
        return items

    for a in rel.get("assets") or []:
        name = a.get("name") or ""
        if not name:
            continue
        if asset_globs and not _match_any(name, asset_globs):
            continue
        if exclude_globs and _match_any(name, exclude_globs):
            continue
        items.append({
            "id": f"asset:{name}",
            "kind": "release-asset",
            "name": _safe_name(name),
            "url": a.get("browser_download_url") or "",
            "size": a.get("size"),
            "note": a.get("content_type") or "",
        })
        if max_assets and len(items) >= max_assets:
            break

    return items


def readme_item(meta: dict, ref: str | None = None,
                token: str | None = None) -> dict | None:
    """仓库 README 原文，作为归档目录里的说明书一起存。

    用 /readme 接口而不是拼 raw 地址：仓库可能用 README_zh.md、readme.rst，
    接口会返回真实文件名和大小，省得猜。
    """
    params = {"ref": ref} if ref else None
    data = api_get(f"/repos/{meta['owner']}/{meta['name']}/readme", token, params)
    if not data or not isinstance(data, dict):
        return None
    url = data.get("download_url") or ""
    if not url:
        return None
    return {
        "id": "readme",
        "kind": "repo-readme",
        "name": _safe_name(data.get("name") or "README.md"),
        "url": url,
        "size": data.get("size"),
        "note": "仓库 README 原文",
    }


def source_item(meta: dict, ref: str, kind_label: str) -> dict:
    """源码归档 zip（tag 或分支）。"""
    owner, name = meta["owner"], meta["name"]
    if ref.startswith("heads/"):
        url = f"https://github.com/{owner}/{name}/archive/refs/heads/{ref[6:]}.zip"
        tag = ref[6:]
        fname = f"{name}-{_safe_name(tag)}-source.zip"
    else:
        tag = ref[5:] if ref.startswith("tags/") else ref
        url = f"https://github.com/{owner}/{name}/archive/refs/tags/{urllib.parse.quote(tag)}.zip"
        fname = f"{name}-{_safe_name(tag)}-source.zip"
    return {
        "id": "source:zip",
        "kind": "source-archive",
        "name": fname,
        "url": url,
        "size": None,
        "note": kind_label,
    }


def discover(repo_spec: str, token: str | None = None, release: str = "latest",
             asset_globs: list[str] | None = None, exclude_globs: list[str] | None = None,
             max_assets: int = 0, include_source: bool = False,
             include_links: bool = False, max_links: int = 10,
             extra_links: list[str] | None = None,
             with_links: bool = True, include_readme: bool = True,
             common: bool = True) -> dict:
    """主入口：返回 {repo, targets:[{tag, release, items, links}], warnings}。"""
    owner, name = parse_repo(repo_spec)
    token = token or os.environ.get("GITHUB_TOKEN") or os.environ.get("GH_TOKEN")
    meta = repo_meta(owner, name, token)
    warnings: list[str] = []

    asset_globs = asset_globs or []
    exclude_globs = exclude_globs or []

    targets: list[dict] = []
    rels = select_releases(meta["owner"], meta["name"], release, token)

    if rels:
        for rel in rels:
            items = _build_items(rel, meta, asset_globs, exclude_globs, max_assets)
            tag = _rel_summary(rel)["tag"] or "release"
            if include_source or not items:
                items.append(source_item(meta, "tags/" + tag, f"源码归档（{tag}）"))
            targets.append({"tag": tag, "release": _rel_summary(rel), "items": items,
                            "links": [], "ref": tag})
    else:
        # 没有任何 Release：退化为归档默认分支源码
        br = meta["default_branch"]
        warnings.append(f"{meta['full_name']} 没有 Release，改为归档默认分支 {br} 的源码。")
        targets.append({
            "tag": f"branch-{_safe_name(br)}",
            "release": None,
            "items": [source_item(meta, "heads/" + br, f"源码归档（分支 {br}）")],
            "links": [],
            "ref": br,
        })

    # README 外链：直链文件补进 items，其余只记录
    if with_links:
        links = readme_links(meta["owner"], meta["name"], token)
        for u in extra_links or []:
            kind, reason = classify_link(u, meta["owner"], meta["name"])
            if kind != "skip":
                links.append({"url": u, "text": "", "kind": kind, "reason": reason})

        file_links = [l for l in links if l["kind"] == "file"][:max_links]
        rest = [l for l in links if l["kind"] != "file"]

        if include_links and file_links and targets:
            existing = {t["items"][0]["url"] for t in targets if t["items"]}
            for i, l in enumerate(file_links, 1):
                if l["url"] in existing:
                    continue
                base = urllib.parse.unquote(urllib.parse.urlparse(l["url"]).path.rsplit("/", 1)[-1])
                targets[0]["items"].append({
                    "id": f"link:{i}",
                    "kind": "readme-file",
                    "name": _safe_name(base or f"readme-link-{i}"),
                    "url": l["url"],
                    "size": None,
                    "note": "README 直链",
                })

        for t in targets:
            t["links"] = rest

    # 每个归档目标都放一份 README 原文：下载的人不用回 GitHub 才知道这是什么、怎么装
    if include_readme:
        cache: dict[str, dict | None] = {}
        got = 0
        for t in targets:
            ref = t.get("ref") or ""
            if ref not in cache:
                cache[ref] = readme_item(meta, ref or None, token)
            rd = cache[ref]
            if rd:
                t["items"].insert(0, dict(rd))
                got += 1
        if not got:
            warnings.append("仓库没有可归档的 README（接口未返回）。")

    # 常见产物筛选：一个 Release 挂 40+ 个资产是常态，全量拉既慢又没人下
    filtered: list[dict] = []
    if common:
        for t in targets:
            kept, dropped = common_filter(t["items"])
            if dropped:
                filtered += dropped
                t["items"] = kept

    for t in targets:
        _dedupe_names(t["items"])
        # 源码 zip 没有 Content-Length，用树统计补一个量级，避免"以为是 15MB 其实是 1.5GB"
        for it in t["items"]:
            if it["kind"] == "source-archive" and not it.get("size") and t.get("ref"):
                est = estimate_tree_size(meta["owner"], meta["name"], t["ref"], token)
                if est:
                    it["size"] = est
                    it["note"] = f"{it.get('note') or ''}· 树统计".strip("· ")

    return {"repo": meta, "targets": targets, "warnings": warnings,
            "filtered": filtered}


def total_size(items: list[dict]) -> int:
    return sum(int(i.get("size") or 0) for i in items)


def estimate_tree_size(owner: str, repo: str, ref: str, token: str | None = None) -> int | None:
    """用 Git tree API 估算某个 ref 的文件总字节数。

    源码 zip 走 codeload 动态打包，响应是 chunked、没有 Content-Length，
    只能靠树统计给个量级——足够让人在下载前知道"这是 1.5 GB 还是 15 MB"。
    """
    data = api_get(f"/repos/{owner}/{repo}/git/trees/{urllib.parse.quote(ref)}",
                   token, {"recursive": "1"})
    if not data or "tree" not in data:
        return None
    total = sum(int(b.get("size") or 0) for b in data["tree"] if b.get("type") == "blob")
    return total or None


def head_size(url: str, token: str | None = None, timeout: int = 30) -> int | None:
    """HEAD 拿 content-length（跟随重定向）。拿不到返回 None。"""
    try:
        req = urllib.request.Request(url, method="HEAD", headers=_headers(token))
        with urllib.request.urlopen(req, timeout=timeout) as r:
            n = r.headers.get("Content-Length")
            return int(n) if n and n.isdigit() else None
    except Exception:
        return None
