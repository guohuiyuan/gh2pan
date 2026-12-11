# gh2quark

**把一个 GitHub 仓库的产物存进你的夸克网盘，并给出分享链接。**

给它一个仓库地址，它会：

1. **发现**——优先取 Release 资产（可按平台/文件名过滤）；没有 Release 就归档默认分支源码 zip；README 里的直链文件也一并抓取。
2. **下载**——断点续传、失败重试、按大小校验。
3. **上传**——在网盘里按 `/GitHub/{owner}/{repo}/{tag}/` 建目录，逐个上传，同名同大小自动跳过。
4. **分享**——对该目录创建分享链接（默认永久、无提取码），并把清单写成报告。

上传与分享由 [kuake_cli](https://github.com/zhangjingwei/kuake_cli) 执行（Go 写的跨平台 CLI，Windows 原生可用）。本项目只做编排。

```
GitHub repo ──▶ 发现(Release/源码/直链) ──▶ 下载(续传) ──▶ 夸克网盘 /GitHub/owner/repo/tag
                                                                    │
                                                            分享链接 + report.md/json
```

## 安装

```bash
git clone https://github.com/guohuiyuan/gh2quark.git
cd gh2quark
python scripts/install.py            # 下载当前平台的 kuake 到 ~/.gh2quark/bin
cp .env.example .env                 # 填入 KUAKE_COOKIE（见 references/auth.md）
python scripts/gh2quark.py doctor    # 自检
```

要求：Python 3.8+，一个夸克网盘账号。`install.py --skill` 还会把 skill 复制进 `~/.workbuddy/skills/gh2quark`。

## 快速开始

```bash
# 只看会归档什么，不下载不上传
python scripts/gh2quark.py plan guohuiyuan/go-music-dl

# 全流程：下载 → 上传 → 分享（默认只归档常见产物 + 仓库 README）
python scripts/gh2quark.py run guohuiyuan/go-music-dl

# 指定版本、7 天有效、需要提取码
python scripts/gh2quark.py run owner/repo --release tag:v1.2.3 --days 7 --passcode

# 只上传已下载的文件（换网络后续跑）
python scripts/gh2quark.py push owner/repo

# 看历史归档与已生成的链接
python scripts/gh2quark.py status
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

常用参数：`--release latest\|all\|tag:X`、`--common`/`--all-assets`（常见产物，默认开）、`--no-readme`、`--asset-glob`、`--exclude-glob`、`--max-assets`、`--include-source`、`--max-links`、`--no-links`、`--link`、`--remote-root`、`--days`、`--passcode`、`--max-file-mb`、`--on-conflict skip\|replace`、`--dry-run`、`--json`。

完整说明见 [references/workflow.md](references/workflow.md)。

## 产物

- 网盘：`/GitHub/{owner}/{repo}/{tag}/` 下是资产 + 一份 `_归档说明.md`（含原仓库、许可证、文件清单、README 链接索引）。
- 本地：`~/.gh2quark/cache/{owner}__{repo}/{tag}/` 下有 `report.json`、`report.md`、`state.json`（可断点续跑）。

## 设计取舍

- **只做增量**：已下载且大小一致的文件不再下载；网盘上同名同大小的文件不再上传。
- **不删网盘文件**：冲突时默认把旧文件改名加 `.bak-时间戳`，绝不删除。本项目不调用任何删除接口。
- **链接分三类**：能直接下载的文件才归档；网盘分享页、普通网页只写进 `_归档说明.md` 做索引——把打不开的链接伪装成"已存档"是欺骗。
- **Cookie 只在本地**：只从环境变量 / `.env` / `--cookie` 读，不写进日志、不写进报告、不进 Git。

## 许可证

[AGPL-3.0](LICENSE)。依赖的 [kuake_cli](https://github.com/zhangjingwei/kuake_cli) 同样是 AGPL-3.0。

## 免责

非官方工具，与夸克网盘、GitHub 均无关联。Cookie 等同于账号登录态，请自行保管；批量上传请遵守平台条款，风险自负。
