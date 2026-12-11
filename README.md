# gh2pan

[![License: AGPL-3.0](https://img.shields.io/badge/license-AGPL--3.0-blue.svg)](LICENSE)
[![Python](https://img.shields.io/badge/python-3.8%2B-3776AB.svg)](https://www.python.org/)
[![Platform](https://img.shields.io/badge/platform-Windows%20%7C%20macOS%20%7C%20Linux-lightgrey.svg)](#安装)

**把一个 GitHub 仓库的产物存进你的网盘，并给出网盘原生的分享链接。**

给它一个仓库地址，它会：

1. **发现**——优先取 Release 资产（默认只留常见平台/架构）；没有 Release 就归档默认分支源码 zip；README 原文和里面的直链文件也一并抓取。
2. **下载**——多连接分段 + 断点续传 + 失败重试，默认走 GitHub 加速通道。
3. **上传**——夸克走 [kuake_cli](https://github.com/zhangjingwei/kuake_cli)，百度走 [BaiduPCS-Go](https://github.com/qjfoidnh/BaiduPCS-Go) v4.0.2。
4. **分享**——调用网盘自己的接口生成原生链接（`pan.quark.cn/s/xxx` / `pan.baidu.com/s/xxx`）。

```
GitHub repo ─▶ 发现 ─▶ 下载(加速/分段) ─▶ kuake_cli ──▶ 夸克原生分享
                                    └──▶ BaiduPCS-Go ─▶ 百度原生分享
```

> **为什么不用 AList 中转**：AList 的 `shareURL()` 返回的是 `{你的AList地址}/s/{id}`
> （见 `server/handles/share.go`），依赖你自己的机器一直在线；它的 Driver 接口里
> 也根本没有 Share 方法。要能长期发给别人的原生链接，就得让各家客户端自己去传、去分享。
> 所以 v2.0 起彻底移除了 AList 通道。

## 安装

```bash
git clone https://github.com/guohuiyuan/gh2pan.git
cd gh2pan
python scripts/install.py --with-baidu   # 自动下 kuake + BaiduPCS-Go 到 ~/.gh2pan/bin
cp .env.example .env                     # 填 KUAKE_COOKIE / BAIDU_COOKIE（见 references/auth.md）
```

只传夸克的话 `--with-baidu` 可以省掉。两个客户端都装在 `~/.gh2pan/bin`，不污染系统 PATH。

不用手动 `login`——gh2pan 每次跑都会用 `.env` 里的 `BAIDU_COOKIE` 自动登录，
登录态存在 `~/.gh2pan/baidupcs/`，跟你本机其它百度账号互不干扰。

```bash
python scripts/gh2pan.py doctor      # 自检：Python / kuake / BaiduPCS-Go / 两个 Cookie / GitHub API
```

要求：Python 3.8+，至少一个网盘账号。`install.py --skill` 会把 skill 复制进 `~/.workbuddy/skills/gh2pan`，
并把 `.env` 同步到 `~/.gh2pan/.env`，换个工作目录也能跑。

## 快速开始

```bash
# 只看会归档什么，不下载不上传
python scripts/gh2pan.py plan guohuiyuan/go-music-dl

# 全流程：下载 → 上传 → 分享（默认只归档常见产物 + 仓库 README）
python scripts/gh2pan.py run guohuiyuan/go-music-dl

# 夸克 + 百度同时归档，各出各的链接
python scripts/gh2pan.py run ERRRC/xingcezhenti

# 指定版本、7 天有效（默认就是永久 + 带提取码）
python scripts/gh2pan.py run owner/repo --release tag:v1.2.3 --days 7

# 只上传已下载的文件（换网络后续跑）
python scripts/gh2pan.py push owner/repo

# 看历史归档与已生成的链接
python scripts/gh2pan.py status
```

## 命令

| 命令 | 作用 |
|---|---|
| `doctor` | 检查 Python / kuake / BaiduPCS-Go / Cookie / GitHub API |
| `plan <repo>` | 只发现并打印清单（含体积合计；源码包体积由 Git tree 统计估算） |
| `fetch <repo>` | 只下载到本地缓存 |
| `push <repo>` | 只上传 + 分享（复用已下载文件） |
| `run <repo>` | 全流程 |
| `status` | 本地归档进度与分享链接 |

常用参数：`--pan quark\|baidu`（可多次，默认读 `GH2PAN_PANS`，再没有就两个都传）、
`--accelerator doget\|none`（下载加速）、`--release latest\|all\|tag:X`、
`--common`/`--all-assets`（常见产物，默认开）、`--no-readme`、`--asset-glob`、
`--exclude-glob`、`--max-assets`、`--workers`、`--include-source`、`--max-links`、
`--no-links`、`--link`、`--remote-root`、`--days`、`--no-passcode`、`--max-file-mb`、
`--on-conflict skip\|replace`、`--force`、`--refresh-share`、`--json`。

完整说明见 [references/workflow.md](references/workflow.md)。

## 产物

- 网盘：`/b站分享/{owner}/{repo}/{tag}/` 下是资产 + 一份 `_归档说明.md`（含原仓库、许可证、文件清单、README 链接索引）。
- 本地：`~/.gh2pan/cache/{owner}__{repo}/{tag}/` 下有 `report.json`、`report.md`、`state.json`（可断点续跑）。

## 设计取舍

- **只做增量**：已下载且大小一致的文件不再下载；`state.json` 里记着哪个网盘传过，就不重复传（`--force` 可强传）。
- **不删网盘文件**：冲突时默认把旧文件改名加 `.bak-时间戳`，绝不删除。本项目不调用任何删除接口。
- **链接分三类**：能直接下载的文件才归档；网盘分享页、普通网页只写进 `_归档说明.md` 做索引——把打不开的链接伪装成"已存档"是欺骗。
- **Cookie 只在本地**：只从环境变量 / `.env` / 命令行读，不写进日志、不写进报告、不进 Git。
- **默认带提取码，且拼进链接**：`https://pan.quark.cn/s/xxxx?pwd=abcd`、`https://pan.baidu.com/s/yyyy?pwd=abcd`，点开自动填。夸克的 H5 会读 `pwd` 参数（share-h5 里直接当 passcode 用），百度本来就是这形态。
- **百度一定有提取码**：这是百度自己的规矩，`--no-passcode` 只是让它随机生成，不是没有。

## 许可证

[AGPL-3.0](LICENSE)。依赖的 [kuake_cli](https://github.com/zhangjingwei/kuake_cli) 同为 AGPL-3.0，
[BaiduPCS-Go](https://github.com/qjfoidnh/BaiduPCS-Go) 为 Apache-2.0。

## 免责

非官方工具，与夸克网盘、百度网盘、GitHub 均无关联。Cookie 等同于账号登录态，请自行保管；
批量上传请遵守平台条款，风险自负。
