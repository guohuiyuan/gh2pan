"""百度网盘原生分享客户端。

只做一件事：给一个网盘路径，生成 `pan.baidu.com/s/xxx` 这种原生分享链接。

为什么不用 AList 分享：AList 的分享链接是 `{你的AList地址}/s/{id}`，
机器一关就失效，不能长期发给别人。要能长期用的链接必须调百度自己的接口。

凭据：浏览器里 `pan.baidu.com` 的整段 Cookie（至少要 BDUSS、STOKEN）。
上传走的不是这里——上传由 AList 的 BaiduNetdisk 驱动负责（需要 refresh_token），
两套凭据是百度自己分开设计的，无法互相替代。
"""

from __future__ import annotations

import json
import os
import random
import string
import sys
import time
import urllib.error
import urllib.parse
import urllib.request

BASE = "https://pan.baidu.com"

UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/122.0.0.0 Safari/537.36")

# 常见 errno → 人话。百度错误码没有官方完整文档，这里只收实战里高频的几个。
ERRNO_HINT = {
    -6: "Cookie 无效或已过期，请重新从浏览器复制",
    -7: "Cookie 里缺少 BDUSS，不是登录态",
    2: "参数错误",
    109: "分享内容未通过审查（大文件/敏感内容），需人工处理",
    112: "分享已达到今日上限",
    115: "该目录下文件过多，无法整体分享",
    118: "目录不存在或无权限",
    31066: "分享创建过快，被限流，稍等重试",
}


class BaiduError(RuntimeError):
    pass


def _err(errno, extra: str = "") -> BaiduError:
    hint = ERRNO_HINT.get(errno)
    if hint:
        return BaiduError(f"百度返回 errno={errno}：{hint}{('（' + extra + '）') if extra else ''}")
    return BaiduError(f"百度返回 errno={errno}{('：' + extra) if extra else ''}")


def _rand_pwd(n: int = 4) -> str:
    """百度要求 4 位提取码，实测数字+小写字母最稳。"""
    pool = string.digits + string.ascii_lowercase
    return "".join(random.choice(pool) for _ in range(n))


class BaiduPan:
    """百度网盘 Web API 的最小封装（只需要分享能力）。"""

    def __init__(self, cookie: str | None = None, timeout: int = 20):
        self.cookie = (cookie or os.environ.get("BAIDU_COOKIE")
                       or os.environ.get("BAIDU_BDUSS") or "").strip()
        self.timeout = timeout
        self.bdstoken = ""
        self.uk = ""
        self._fs_cache: dict[str, dict] = {}

    # ---------------- 底层 ----------------

    def _headers(self) -> dict:
        return {
            "User-Agent": UA,
            "Cookie": self.cookie,
            "Referer": BASE + "/disk/home",
            "Accept": "application/json, text/plain, */*",
        }

    def _request(self, method: str, path: str, params: dict | None = None,
                 data: dict | None = None) -> dict:
        url = BASE + path
        if params:
            url += "?" + urllib.parse.urlencode(params)
        body = urllib.parse.urlencode(data).encode() if data else None
        req = urllib.request.Request(url, data=body, headers=self._headers(),
                                     method=method)
        if body:
            req.add_header("Content-Type", "application/x-www-form-urlencoded")
        try:
            with urllib.request.urlopen(req, timeout=self.timeout) as r:
                raw = r.read().decode("utf-8", "replace")
        except urllib.error.HTTPError as e:
            raise BaiduError(f"HTTP {e.code}：{e.read().decode('utf-8', 'replace')[:160]}")
        except Exception as e:
            raise BaiduError(f"请求失败：{e}")
        try:
            return json.loads(raw)
        except Exception:
            raise BaiduError(f"返回非 JSON：{raw[:160]}")

    # ---------------- 登录态 ----------------

    def login(self) -> dict:
        """校验 Cookie 并取 bdstoken / uk。失败抛 BaiduError。"""
        if not self.cookie:
            raise BaiduError("没有百度 Cookie（设 BAIDU_COOKIE 或写进 .env）")
        if "BDUSS=" not in self.cookie:
            raise BaiduError("Cookie 里没有 BDUSS，这不是登录态；"
                             "请在 pan.baidu.com 已登录的情况下复制整段 Cookie")
        d = self._request("GET", "/api/gettemplatevariable", params={
            "clienttype": "0", "app_id": "38824127", "web": "1",
            "fields": '["bdstoken","token","uk","isdocuser","servertime"]',
        })
        if d.get("errno") != 0:
            raise _err(d.get("errno", -1))
        res = d.get("result") or {}
        self.bdstoken = res.get("bdstoken") or ""
        self.uk = str(res.get("uk") or "")
        if not self.bdstoken:
            raise BaiduError("拿到了响应但没有 bdstoken，Cookie 可能只读")
        return res

    def whoami(self) -> str:
        d = self._request("GET", "/api/quota", params={
            "checkfree": "1", "checkexpire": "1", "bdstoken": self.bdstoken,
        })
        if d.get("errno") != 0:
            raise _err(d.get("errno", -1))
        total = d.get("total") or 0
        used = d.get("used") or 0
        return f"容量 {total / 1024 ** 3:.1f} GB，已用 {used / 1024 ** 3:.1f} GB"

    # ---------------- 目录 ----------------

    def list_raw(self, path: str) -> list[dict]:
        """列目录，返回百度原始条目（含 fs_id、isdir、size）。"""
        d = self._request("GET", "/api/list", params={
            "order": "name", "desc": "0", "showempty": "0", "web": "1",
            "page": "1", "num": "1000", "dir": path,
            "bdstoken": self.bdstoken,
        })
        if d.get("errno") != 0:
            raise _err(d.get("errno", -1), f"目录 {path}")
        return d.get("list") or []

    def list_dir(self, path: str) -> dict:
        """与 Kuake.list_dir 同形状：{名字: 字节数}（目录记 -1）。"""
        out = {}
        for it in self.list_raw(path):
            name = it.get("server_filename") or it.get("filename") or ""
            out[name] = -1 if it.get("isdir") else int(it.get("size") or 0)
        return out

    def fs_id_of(self, path: str) -> int:
        """取某个路径的 fs_id。分享接口只认 fs_id，不认路径。"""
        path = "/" + path.strip("/")
        if path in self._fs_cache:
            return self._fs_cache[path]["fs_id"]
        if path == "/":
            raise BaiduError("不能分享根目录，请指定具体目录")
        parent, _, name = path.rpartition("/")
        parent = parent or "/"
        for it in self.list_raw(parent):
            fn = it.get("server_filename") or it.get("filename") or ""
            if fn == name:
                self._fs_cache[path] = it
                return int(it.get("fs_id") or 0)
        raise BaiduError(f"百度网盘里找不到 {path}（可能还没同步，稍后重试）")

    # ---------------- 分享 ----------------

    def share(self, path: str, days: int = 0, passcode: bool = False,
              password: str = "") -> dict:
        """对 path 创建分享链接。

        返回 {share_url, passcode, share_id, expires_at, expires_at_formatted, provider}。
        注意：百度强制要求 4 位提取码，`passcode=False` 也照样有码——
        这是百度的限制，不是本工具的取舍。
        """
        if not self.bdstoken:
            self.login()
        fs_id = self.fs_id_of(path)

        pwd = password or _rand_pwd(4)
        period = str(days if days and days > 0 else 0)

        d = self._request("POST", "/share/set", params={
            "channel": "chunlei", "bdstoken": self.bdstoken,
            "clienttype": "0", "app_id": "250528", "web": "1",
        }, data={
            "period": period,
            "pwd": pwd,
            "eflag_disable": "true",
            "channel_list": "[]",
            "schannel": "4",
            "fid_list": f"[{fs_id}]",
        })
        if d.get("errno") != 0:
            raise _err(d.get("errno", -1), f"分享 {path}")

        link = d.get("link") or ""
        shareid = d.get("shareid") or d.get("share_id") or ""
        # 百度偶尔返回不带 pwd 的 link，补上方便直接发人
        if link and "pwd=" not in link:
            link = f"{link}?pwd={pwd}"

        expires_at = 0
        if days and days > 0:
            expires_at = int((time.time() + days * 86400) * 1000)

        return {
            "provider": "baidu",
            "share_url": link,
            "passcode": pwd,
            "share_id": str(shareid),
            "fs_id": fs_id,
            "expires_at": expires_at,
            "expires_at_formatted": (time.strftime("%Y-%m-%d", time.localtime(expires_at / 1000))
                                     if expires_at else "永久"),
            "remote_dir": path,
        }


def from_env() -> BaiduPan | None:
    """有凭据就返回实例，没有返回 None（调用方据此决定是否跳过百度）。"""
    p = BaiduPan()
    if not p.cookie or "BDUSS=" not in p.cookie:
        return None
    return p


if __name__ == "__main__":  # 手动自检：python scripts/baidupan.py [路径]
    pan = BaiduPan()
    try:
        info = pan.login()
        print("登录成功，uk =", pan.uk, "bdstoken =", pan.bdstoken[:8] + "...")
        print(pan.whoami())
        target = sys.argv[1] if len(sys.argv) > 1 else ""
        if target:
            print("目录内容：")
            for n, s in sorted(pan.list_dir(target).items()):
                print(f"  {'[目录]' if s < 0 else f'{s:>12,}'}  {n}")
            print("fs_id =", pan.fs_id_of(target))
    except BaiduError as e:
        print("失败：", e)
        sys.exit(1)
