# gh2pan

**把一个 GitHub 仓库的产物存进你的网盘，并给出网盘原生的分享链接。**

给它一个仓库地址，它会：

1. **发现**——优先取 Release 资产（默认只留常见平台/架构）；没有 Release 就归档默认分支源码 zip；README 原文和里面的直链文件也一并抓取。
2. **下载**——多连接分段 + 断点续传 + 失败重试，默认走 GitHub 加速通道。
3. **上传**——经 [AList](https://github.com/AlistGo/alist) 转发到挂载的网盘，一个通道可同时挂夸克、百度等多个盘。
4. **分享**——调用**网盘自己的**接口生成原生链接（`pan.quark.cn/s/xxx`），不是 AList 的 `/s/` 页。

```
GitHub repo ──▶ 发现 ──▶ 下载(加速/分段) ──▶ AList ──▶ 夸克 / 百度 / …
                                                          │
                                                  各网盘原生分享链接 + report.md
```

> 为什么不直接用 AList 的分享功能：AList 的 `shareURL()` 返回的是 `{你的AList地址}/s/{id}`，
> 依赖你自己的机器一直在线。要能长期发给别人的 `pan.quark.cn` / `pan.baidu.com` 链接，
> 必须走各家原生接口——所以本项目是「AList 管上传、各家管分享」。

## 安装

```bash
git clone https://github.com/guohuiyuan/gh2pan.git
cd gh2pan
python scripts/install.py            # 下载当前平台的 kuake（夸克分享用）
cp .env.example .env                 # 填 KUAKE_COOKIE，以及 AList 账号（见 references/auth.md）
```

**装 AList**（上传通道）：

```bash
cd tools
# 从 https://github.com/AlistGo/alist/releases 下 alist-windows-amd64.zip 解压到这里
./alist.exe admin set 你的密码
./alist.exe server                   # 默认 http://127.0.0.1:5244
```

启动后在 AList 网页里「管理 → 存储 → 添加」把夸克/百度挂上去，挂载路径要和 `--alist-mount` 对上（默认 `/quark`）。

```bash
python scripts/gh2pan.py doctor      # 自检（含 AList 连通性）
```

要求：Python 3.8+，一个 AList 实例，至少一个网盘账号。`install.py --skill` 会把 skill 复制进 `~/.workbuddy/skills/gh2pan`。

## 快速开始

```bash
# 只看会归档什么，不下载不上传
python scripts/gh2pan.py plan guohuiyuan/go-music-dl

# 全流程：下载 → 上传 → 分享（默认只归档常见产物 + 仓库 README）
python scripts/gh2pan.py run guohuiyuan/go-music-dl

# 指定版本、7 天有效、需要提取码
python scripts/gh2pan.py run owner/repo --release tag:v1.2.3 --days 7 --passcode

# 只上传已下载的文件（换网络后续跑）
python scripts/gh2pan.py push owner/repo

# 看历史归档与已生成的链接
python scripts/gh2pan.py status
```

## 命令

| 命令 | 作用 |
|---|---|
| `doctor` | 检查 Python / kuake / Cookie / GitHub API |
| `plan <repo>` | 只发现并打印清单（含体积合计；源码包体积由 Git tree 统计估算） |
| `fetch <repo>` | 只下载到本地缓存 |
| `push <repo>` | 只上传 + 分享（复用已下载文件） |
| `run <repo>` | 全流程 |
| `status` | 本地归档进度与分享链接 |

常用参数：`--backend alist\|kuake`（上传通道）、`--accelerator doget\|none`（下载加速）、`--alist-mount`、`--release latest\|all\|tag:X`、`--common`/`--all-assets`（常见产物，默认开）、`--no-readme`、`--asset-glob`、`--exclude-glob`、`--max-assets`、`--workers`、`--include-source`、`--max-links`、`--no-links`、`--link`、`--remote-root`、`--days`、`--passcode`、`--max-file-mb`、`--on-conflict skip\|replace`、`--dry-run`、`--json`。

完整说明见 [references/workflow.md](references/workflow.md)。

## 产物

- 网盘：`/GitHub/{owner}/{repo}/{tag}/` 下是资产 + 一份 `_归档说明.md`（含原仓库、许可证、文件清单、README 链接索引）。
- 本地：`~/.gh2pan/cache/{owner}__{repo}/{tag}/` 下有 `report.json`、`report.md`、`state.json`（可断点续跑）。

## 设计取舍

- **只做增量**：已下载且大小一致的文件不再下载；网盘上同名同大小的文件不再上传。
- **不删网盘文件**：冲突时默认把旧文件改名加 `.bak-时间戳`，绝不删除。本项目不调用任何删除接口。
- **链接分三类**：能直接下载的文件才归档；网盘分享页、普通网页只写进 `_归档说明.md` 做索引——把打不开的链接伪装成"已存档"是欺骗。
- **Cookie 只在本地**：只从环境变量 / `.env` / `--cookie` 读，不写进日志、不写进报告、不进 Git。

## 许可证

[AGPL-3.0](LICENSE)。依赖的 [kuake_cli](https://github.com/zhangjingwei/kuake_cli) 同样是 AGPL-3.0。

## 免责

非官方工具，与夸克网盘、GitHub 均无关联。Cookie 等同于账号登录态，请自行保管；批量上传请遵守平台条款，风险自负。
