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

资产过滤顺序：`--asset-glob` 命中 → `--exclude-glob` 排除 → **常见产物筛选（`--common`，默认开）** → `--max-assets` 截断。

### 常见产物筛选（--common，默认开）

一个 Release 挂 40+ 个资产是常态，但真正有人下的只有十来个。默认三轮：

1. **砍冷门架构**：32 位 x86（`386`）、ARMv6/v7、Windows ARM64、iOS `.ipa`、安卓 x86 模拟器包
2. **砍冷门格式**：`.rpm`、`.pkg`
3. **同平台同架构只留一种格式**，按优先级：

| 平台 | 优先顺序 |
|---|---|
| Windows | `.zip` > `.exe` > `.msi` |
| macOS | `.dmg` > `.pkg` > `.tar.gz` > `.zip` |
| Linux | `.AppImage` > `.deb` > `.tar.gz` > `.rpm` |
| Android | `.apk`（通用包与 arm64 分属不同架构，各留一个） |

分组键是「变体 × 平台 × 架构」，所以 CLI 版和桌面版会各自保留，不会互相顶掉。

收尾还会砍**孤儿校验文件**：主文件被砍了，它的 `.sha256` 也一起走（留着没人能核对）。
`_归档说明.md` 与 `README.md` 永远保留。

实测 `go-music-dl`：49 个 → 17 个，986 MB → 540 MB。要全量加 `--all-assets`；
一旦显式给了 `--asset-glob`，自动筛选会关掉——你指定了范围，就不该再替你砍。

## 仓库 README 一起归档

每个归档目录开头都会放一份**原仓库 README 原文**（走 `/repos/{o}/{r}/readme`，保留真实文件名，
比如 `README.md`、`README_zh.md`）。理由很实际：光有一堆 zip，下载的人不知道哪个是 CLI、哪个是桌面版。

README 里的相对路径图片不会跟着下来（只归档 md 本体），正文里的绝对外链照常进索引。
不要它用 `--no-readme`。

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

- `--remote-root` 默认 `/b站分享`（两个网盘同名顶层目录，App 里一眼能找到）
- tag 里的 `/`、`:`、空格等会替换成 `_`（如 `release/1.0` → `release_1_0`）
- 每个目录额外上传两份 md，分工不同：
  - `README.md` —— 原仓库 README 原文（作者写的安装说明），`--no-readme` 可关
  - `_归档说明.md` —— 归档元信息：原仓库、版本、许可证、简介、文件清单、README 链接索引、哪些产物被筛掉了

## 幂等与续跑

状态文件：`~/.gh2pan/cache/{owner}__{repo}/{tag}/state.json`，按条目 `id` 记录 `status`：

```
downloaded → uploaded
          ↘ skipped（远端同名同大小 / 超过 --max-file-mb / 远端同名目录）
          ↘ failed（记录 error，下次重跑会重试）
```

- **下载**：本地文件存在且大小与远端一致 → 跳过；`.part` 残片用 HTTP Range 续传。
- **上传**：`state.json` 里记着「这个网盘传过」→ 直接跳过（`--force` 可强传）；否则先 `list` 远端目录，同名且字节数相同 → `skipped`；大小不同按 `--on-conflict` 处理。
- **分享**：已有未过期的 `shares[pan]` 记录时复用；`--refresh-share` 强制新建，`--no-share` 跳过。

任何阶段中断，直接重跑同一条命令即可，不会重复下载/上传。

## 分享参数

| 网盘 | 执行 | 链接形态 |
|---|---|---|
| 夸克 | `kuake share <path> <days> <passcode>` | `https://pan.quark.cn/s/xxx`（可无提取码） |
| 百度 | `BaiduPCS-Go share set <path> --period <days> [-p 码] -f` | `https://pan.baidu.com/s/xxx?pwd=xxxx`（**必有码**） |

| 参数 | 值 |
|---|---|
| `--days` | `0`=永久（默认），`1`/`7`/`30` |
| `--no-passcode` | 默认带码；加这个才不要（百度仍会随机给一个） |

结果里的 `passcode` 要一并告诉用户。

分享的是**整个 tag 目录**，一个链接覆盖该版本全部文件。

**分享复用**：目录型分享是「活」的——往目录里补文件，旧链接照样能看到新文件。所以重复 `push`/`run` 时默认复用 `state.json` 里未过期的旧链接，不新建，避免分享列表堆满重复链接。需要换一条新链接时加 `--refresh-share`。

**多网盘各出各的**：`--pan quark --pan baidu` 时，上传和分享都是逐盘独立进行的；
某一家失败不影响另一家，`shares` 里按网盘名分开记，报告里也分开列。

## 输出

`--json` 输出结构：

```json
{
  "ok": true,
  "results": [
    {
      "repo": {"full_name": "owner/repo", "url": "...", "license": "MIT"},
      "tag": "v1.1.9",
      "remote_dir": "/b站分享/owner/repo/v1.1.9",
      "shares": {
        "quark": {"share_url": "https://pan.quark.cn/s/xxx", "passcode": "1oXX",
                   "share_url_pwd": "https://pan.quark.cn/s/xxx?pwd=1oXX"},
        "baidu": {"share_url": "https://pan.baidu.com/s/1yyy", "passcode": "os5l",
                   "share_url_pwd": "https://pan.baidu.com/s/1yyy?pwd=os5l"}
      },
      "items": [{"name": "...", "size": 123, "status": "uploaded", "remote_path": "..."}],
      "stats": {"total": 6, "ok": 6, "failed": 0, "bytes": 70464307},
      "errors": []
    }
  ]
}
```

退出码：`0` 全成功，`1` 致命错误（仓库不存在、Cookie 失效、找不到 kuake / BaiduPCS-Go），`2` 部分条目失败。

## 体积控制建议

- 一个 Release 常带十几到几十个平台包。先 `plan` 看合计，再决定 `--asset-glob`。
- `--release all` 会按版本数成倍放大，务必配 glob 与 `--max-assets`。
- `--max-file-mb` 是最后一道闸：超过的文件不下载，记为失败项而不是静默丢弃。
