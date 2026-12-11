#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""离线单元测试：不联网、不碰网盘，只测纯函数。"""

from __future__ import annotations

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "scripts"))

import ghsource  # noqa: E402
import gh2quark  # noqa: E402


class TestParseRepo(unittest.TestCase):
    def test_forms(self):
        cases = {
            "guohuiyuan/go-music-dl": ("guohuiyuan", "go-music-dl"),
            "https://github.com/lmy414/ai-chan-sheets": ("lmy414", "ai-chan-sheets"),
            "https://github.com/lmy414/ai-chan-sheets/": ("lmy414", "ai-chan-sheets"),
            "https://github.com/lmy414/ai-chan-sheets.git": ("lmy414", "ai-chan-sheets"),
            "git@github.com:owner/repo.git": ("owner", "repo"),
            "https://github.com/owner/repo?tab=readme": ("owner", "repo"),
        }
        for raw, want in cases.items():
            self.assertEqual(ghsource.parse_repo(raw), want, raw)

    def test_invalid(self):
        for bad in ("", "just-a-name", "https://gitlab.com/a/b"):
            with self.assertRaises(ValueError):
                ghsource.parse_repo(bad)


class TestClassifyLink(unittest.TestCase):
    def c(self, url):
        return ghsource.classify_link(url, "lmy414", "ai-chan-sheets")[0]

    def test_file(self):
        self.assertEqual(self.c("https://example.com/a/b/model.zip"), "file")
        self.assertEqual(self.c("https://example.com/x.tar.gz"), "file")
        self.assertEqual(self.c("https://example.com/x.pdf"), "file")

    def test_netdisk(self):
        self.assertEqual(self.c("https://pan.quark.cn/s/abc123"), "netdisk")
        self.assertEqual(self.c("https://pan.baidu.com/s/1xyz"), "netdisk")

    def test_reference(self):
        self.assertEqual(self.c("https://www.infistar.cc/register?aff=x"), "reference")
        self.assertEqual(self.c("https://blue-fat-fish.com/blog"), "reference")

    def test_skip(self):
        self.assertEqual(self.c("https://img.shields.io/github/stars/a/b"), "skip")
        self.assertEqual(self.c("https://github.com/lmy414/ai-chan-sheets"), "skip")
        self.assertEqual(self.c("https://github.com/lmy414/ai-chan-sheets/blob/main/x.png"), "skip")
        self.assertEqual(self.c("https://example.com/logo.png"), "skip")


class TestPaths(unittest.TestCase):
    def test_safe_seg(self):
        self.assertEqual(gh2quark.safe_seg("v1.1.9"), "v1.1.9")
        self.assertEqual(gh2quark.safe_seg("release/1.0"), "release_1.0")
        self.assertEqual(gh2quark.safe_seg(""), "unknown")

    def test_remote_dir(self):
        meta = {"owner": "guohuiyuan", "name": "go-music-dl"}
        self.assertEqual(gh2quark.remote_dir("/GitHub", meta, "v1.1.9"),
                         "/GitHub/guohuiyuan/go-music-dl/v1.1.9")
        self.assertEqual(gh2quark.remote_dir("GitHub/", meta, "v1"),
                         "/GitHub/guohuiyuan/go-music-dl/v1")

    def test_slug(self):
        self.assertEqual(gh2quark.slug({"owner": "a", "name": "b"}), "a__b")


class TestSourceItem(unittest.TestCase):
    def test_tag_archive(self):
        meta = {"owner": "o", "name": "r"}
        it = ghsource.source_item(meta, "tags/v1.0", "源码")
        self.assertEqual(it["url"], "https://github.com/o/r/archive/refs/tags/v1.0.zip")
        self.assertEqual(it["name"], "r-v1.0-source.zip")

    def test_branch_archive(self):
        meta = {"owner": "o", "name": "r"}
        it = ghsource.source_item(meta, "heads/main", "源码")
        self.assertEqual(it["url"], "https://github.com/o/r/archive/refs/heads/main.zip")
        self.assertEqual(it["name"], "r-main-source.zip")


class TestDedupe(unittest.TestCase):
    def test_dupe_names(self):
        items = [{"name": "a.zip"}, {"name": "a.zip"}, {"name": "a.zip"}]
        ghsource._dedupe_names(items)
        self.assertEqual([i["name"] for i in items], ["a.zip", "a-2.zip", "a-3.zip"])


class TestHuman(unittest.TestCase):
    def test_human(self):
        from downloader import human
        self.assertEqual(human(0), "0 B")
        self.assertEqual(human(1024), "1.0 KB")
        self.assertEqual(human(1536 * 1024), "1.5 MB")


if __name__ == "__main__":
    unittest.main(verbosity=2)
