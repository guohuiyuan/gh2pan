---
name: gh2quark
description: |
  把一个 GitHub 仓库的产物归档进夸克网盘并生成分享链接。优先取 Release 资产（可按平台/文件名过滤），
  没有 Release 就归档默认分支源码 zip，README 里的直链文件一并抓取；网盘按 /GitHub/{owner}/{repo}/{tag}/
  组织，上传后创建分享链接（默认永久、无提取码），产出 JSON + Markdown 报告。
  上传与分享由 kuake_cli（Go，AGPL-3.0，Windows 原生可用）执行，凭证走 KUAKE_COOKIE / .env。
  触发词：GitHub 存网盘、把仓库放夸克、Release 备份到夸克、生成夸克分享链接、归档 GitHub 项目、gh2quark。
---

# gh2quark · GitHub → 夸克网盘

给一个仓库地址，产出**网盘目录 + 分享链接 + 归档报告**。

```
发现(Release/源码/直链) ──▶ 下载(断点续传) ──▶ 上传 /GitHub/owner/repo/tag ──▶ 分享链接
```

脚本在 `<skill>/scripts/`，Python 3.8+，只用标准库；上传/分享调 `kuake` 二进制（`scripts/install.py` 自动装）。

## 动手前：先自检

```bash
python <skill>/scripts/gh2quark.py doctor
```

- `kuake 可执行文件` ✗ → 跑 `python <skill>/scripts/install.py`
- `夸克 Cookie` ✗ → 按 `references/auth.md` 取 Cookie 写进项目根目录 `.env`
- `夸克登录态` ✗ 且提示过期 → Cookie 失效，重新取

## 标准流程（三步，别跳）

**1. 先 plan，看清体积**

```bash
python <skill>/scripts/gh2quark.py plan <owner/repo> [--asset-glob "*windows*"]
```

必须看两件事：**条目数**与**合计体积**。一个仓库几十个资产、合计上 GB 很常见（如 go-music-dl 单个 Release 有 49 个资产）。

默认已经帮你筛过一遍（`--common`，无需手动加）：

- 砍掉冷门架构：32 位 x86、ARMv6/v7、Windows ARM64
- 砍掉冷门格式：`.rpm`、`.pkg`、iOS `.ipa`、安卓 x86 模拟器包
- 同一「变体 × 平台 × 架构」只留一种最省事的格式（macOS 留 dmg、Linux 留 AppImage/deb、Windows 留 zip）
- 主文件被砍时，它的 `.sha256` 校验文件一起砍，不留孤儿

49 个 → 17 个是常态。**目录里文件数最好控制在 20 个以内**，超过就说明该用 `--asset-glob` 再收窄。
要全量才加 `--all-assets`；一旦你自己给了 `--asset-glob`，自动筛选会关掉（你说了算）。

> 每个归档目录都会放一份**原仓库 README 原文**（`README.md`，37 KB 那种），下载的人不用回 GitHub 才知道怎么装。
> 不要它用 `--no-readme`。

> 没有 Release 的仓库会退化为源码 zip。这种包走 codeload 动态打包，**没有 Content-Length、也不支持 Range 断点续传**，
> `plan` 里的体积是用 Git tree 统计出来的量级（略小于 zip 实际大小）。看到"1.5 GB"就别闷头下——先问用户。

**2. 再 run，一次跑完**

```bash
python <skill>/scripts/gh2quark.py run <owner/repo> [参数]
```

常用组合：

| 场景 | 命令 |
|---|---|
| 默认（常见产物 + README） | `run owner/repo` |
| 只要 Windows 包 | `run owner/repo --asset-glob "*windows*"` |
| 指定历史版本 | `run owner/repo --release tag:v1.1.8` |
| 全部版本都存 | `run owner/repo --release all` |
| 要全量、不过滤 | `run owner/repo --all-assets` |
| 连源码一起存 | `run owner/repo --include-source` |
| 7 天有效 + 提取码 | `run owner/repo --days 7 --passcode` |
| 换网络后续跑 | `push owner/repo`（复用已下载文件） |
| 只下载不上传 | `fetch owner/repo` |
| 不想真跑 | `run owner/repo --dry-run` |

**3. 交付：把链接给用户，别只报"成功"**

`run` 结束会打印并写入 `report.md`：

```
仓库      guohuiyuan/go-music-dl
版本      v1.1.9
网盘目录  /GitHub/guohuiyuan/go-music-dl/v1.1.9
分享链接  https://pan.quark.cn/s/xxxxxxxx
文件      6/6 个 · 67.2 MB
报告      ~/.gh2quark/cache/guohuiyuan__go-music-dl/v1.1.9/report.md
```

回复用户时必须包含：**分享链接**（有提取码就连提取码）、**网盘目录**、**文件数与体积**、**失败项（如果有）**。
需要机读结果加 `--json`。

## 参数速查

| 参数 | 说明 |
|---|---|
| `--release latest\|all\|tag:X` | 默认 `latest`（含 pre-release 的仓库会退到列表第一条） |
| `--asset-glob` / `--exclude-glob` | 按文件名 glob 过滤，可多次 |
| `--common` / `--all-assets` | 只留常见产物（默认开）/ 全量归档 |
| `--no-readme` | 不把仓库 README 原文放进归档目录 |
| `--max-assets N` | 每个 Release 最多取 N 个 |
| `--include-source` | 额外归档源码 zip |
| `--max-links N` / `--no-links` | README 直链最多补几个（默认 5） |
| `--link URL` | 手动追加要归档的直链，可多次 |
| `--remote-root` | 网盘根目录，默认 `/GitHub` |
| `--days` / `--passcode` | 分享有效期（0=永久）/ 是否要提取码 |
| `--max-file-mb N` | 单文件上限，超了跳过并记入失败项 |
| `--on-conflict skip\|replace` | 远端同名文件：跳过，或旧文件改名 `.bak-时间戳`（默认） |
| `--refresh-share` | 强制新建分享链接（默认复用未过期的旧链接） |
| `--dry-run` / `--json` | 只看计划 / 机读输出 |

## 铁律

1. **不删网盘文件。** 本项目不调用任何删除接口；冲突只改名备份。用户要求删除时，让他自己到夸克 App 里操作。
2. **不打印 Cookie。** 不写进日志、报告、命令行回显；`.env` 已在 `.gitignore` 里。
3. **不谎报。** 失败项、跳过的超大文件、只记录未归档的链接，都要如实出现在报告和回复里。
4. **先看体积再动手。** 大仓库先 `plan`，跟用户确认范围；`--release all` 容易一次拉几个 GB。
5. **Cookie 过期就停下来问。** 不要反复重试登录态错误——那只会刷风控。
6. **分享默认永久无码**，用户明确要有效期/提取码时才加参数。

## 产出物长什么样

网盘目录：

```
/GitHub/guohuiyuan/go-music-dl/v1.1.9/
├── README.md                          ← 原仓库 README 原文，怎么装看这里
├── go-music-dl_checksums.txt
├── go-music-dl_windows_amd64.zip      ← CLI 版
├── go-music-dl_darwin_arm64.dmg
├── go-music-dl_linux_amd64.deb
├── music-dl-desktop-go_windows_amd64.zip     ← 桌面版（Go）
├── music-dl-desktop-rust-windows-amd64.zip   ← 桌面版（Rust）
├── music-dl_arm64-v8a.apk                    ← 安卓
└── _归档说明.md          ← 原仓库 / 许可证 / 文件清单 / README 链接索引
```

两个 md 分工：`README.md` 是**原仓库原文**（作者写的安装说明），`_归档说明.md` 是**归档元信息**（谁在什么时候从哪个仓库哪个版本抓的、每个文件多大、哪些链接只记录没归档）。

本地缓存（可断点续跑）：

```
~/.gh2quark/cache/guohuiyuan__go-music-dl/v1.1.9/
├── files/                ← 下载的文件
├── state.json            ← 每个条目的状态、远端路径
├── report.json           ← 机读报告
└── report.md             ← 人读报告
```

## 出问题时

先看 `references/troubleshooting.md`：Cookie 过期、目录冲突、上传中断、代理、Windows 编码都有对应条目。
自检永远从 `doctor` 开始。
