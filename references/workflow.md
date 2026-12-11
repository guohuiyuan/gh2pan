# 工作流与参数细节

## 资源发现规则

按 `--release` 选择版本：

| 值 | 行为 |
|---|---|
| `latest`（默认） | 先打 `/releases/latest`（自动跳过 draft/prerelease）；404 时退到 Release 列表第一条 |
| `all` | 取最近 30 个 Release，逐个建目录、逐个分享 |
| `tag:v1.2.3` | 精确取该 tag |

**没有任何 Release 时**，自动退化为归档默认分支源码 zip，tag 目录名记为 `branch-{默认分支}`，并在输出里给出提示。
`--include-source` 可以强制额外加一份源码 zip。

资产过滤顺序：`--asset-glob` 命中 → `--exclude-glob` 排除 → `--max-assets` 截断。

## README 链接分三类

`--no-links` 可整体关闭；`--max-links N`（默认 5）限制直链最多补几个。

| 类型 | 判据 | 处理 |
|---|---|---|
| `file` | 路径后缀是 `.zip/.tar.gz/.7z/.pdf/.exe/.apk/.epub/...` | 下载并上传 |
| `netdisk` | 域名命中 quark/baidu/aliyun/123pan/lanzou/gdrive/mega... | **不下载**，写进 `_归档说明.md` 索引 |
| `reference` | 其余网页 | **不下载**，写进 `_归档说明.md` 索引 |
| （skip） | shields.io 徽章、仓库自身链接、图片、localhost 示例、star-history | 直接丢弃 |

理由：把打不开的网盘分享页写成"已存档"是欺骗。索引里明确写"未归档"。

手动补链接：`--link https://example.com/xxx.zip`（可多次），会走同样的分类逻辑。

## 网盘目录布局

```
{remote_root}/{owner}/{repo}/{tag}/
```

- `--remote-root` 默认 `/GitHub`
- tag 里的 `/`、`:`、空格等会替换成 `_`（如 `release/1.0` → `release_1_0`）
- 每个目录额外上传一份 `_归档说明.md`：原仓库、版本、许可证、简介、文件清单、README 链接索引

## 幂等与续跑

状态文件：`~/.gh2quark/cache/{owner}__{repo}/{tag}/state.json`，按条目 `id` 记录 `status`：

```
downloaded → uploaded
          ↘ skipped（远端同名同大小 / 超过 --max-file-mb / 远端同名目录）
          ↘ failed（记录 error，下次重跑会重试）
```

- **下载**：本地文件存在且大小与远端一致 → 跳过；`.part` 残片用 HTTP Range 续传。
- **上传**：先 `list` 远端目录，同名且字节数相同 → `skipped`；大小不同按 `--on-conflict` 处理。
- **分享**：已有 `share` 记录时仍会重新创建一次（避免旧链接失效）；`--no-share` 可跳过。

任何阶段中断，直接重跑同一条命令即可，不会重复下载/上传。

## 分享参数

`kuake share <path> <days> <passcode>`

| 参数 | 值 |
|---|---|
| `--days` | `0`=永久（默认），`1`/`7`/`30` |
| `--passcode` | 加了就要提取码（服务端生成），结果里的 `passcode` 要一并告诉用户 |

分享的是**整个 tag 目录**，一个链接覆盖该版本全部文件。

**分享复用**：目录型分享是「活」的——往目录里补文件，旧链接照样能看到新文件。所以重复 `push`/`run` 时默认复用 `state.json` 里未过期的旧链接，不新建，避免分享列表堆满重复链接。需要换一条新链接时加 `--refresh-share`。

## 输出

`--json` 输出结构：

```json
{
  "ok": true,
  "results": [
    {
      "repo": {"full_name": "owner/repo", "url": "...", "license": "MIT"},
      "tag": "v1.1.9",
      "remote_dir": "/GitHub/owner/repo/v1.1.9",
      "share": {"share_url": "https://pan.quark.cn/s/xxx", "passcode": null},
      "items": [{"name": "...", "size": 123, "status": "uploaded", "remote_path": "..."}],
      "stats": {"total": 6, "ok": 6, "failed": 0, "bytes": 70464307},
      "errors": []
    }
  ]
}
```

退出码：`0` 全成功，`1` 致命错误（仓库不存在、Cookie 失效、找不到 kuake），`2` 部分条目失败。

## 体积控制建议

- 一个 Release 常带十几到几十个平台包。先 `plan` 看合计，再决定 `--asset-glob`。
- `--release all` 会按版本数成倍放大，务必配 glob 与 `--max-assets`。
- `--max-file-mb` 是最后一道闸：超过的文件不下载，记为失败项而不是静默丢弃。
