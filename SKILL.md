---
name: gh2pan
description: |
  把一个 GitHub 仓库的产物归档进网盘（夸克 / 百度，可同时）并生成各家原生分享链接。
  优先取 Release 资产（可按平台/文件名过滤），没有 Release 就归档默认分支源码 zip，
  README 里的直链文件一并抓取；网盘按 /b站分享/{owner}/{repo}/{tag}/ 组织，
  上传后创建分享链接（默认永久），产出 JSON + Markdown 报告。
  执行层用现成客户端：夸克走 kuake_cli（AGPL-3.0），百度走 BaiduPCS-Go v4.0.2（Apache-2.0），
  凭证走 KUAKE_COOKIE / BAIDU_COOKIE / .env，Windows 原生可用。
  触发词：GitHub 存网盘、把仓库放夸克、把仓库放百度、Release 备份到网盘、生成网盘分享链接、归档 GitHub 项目、gh2pan。
---

# gh2pan · GitHub → 夸克 / 百度网盘

给一个仓库地址，产出**网盘目录 + 两条分享链接（夸克一条、百度一条，默认永久带码）+ 归档报告**。

每个仓库在网盘里独占一个目录 `/b站分享/{owner}/{repo}/{tag}/`，一期一个目录、两条链接，互不干扰。

```
发现(Release/源码/直链) ─▶ 下载(doget 加速+续传) ─▶ 上传 /b站分享/owner/repo/tag ─▶ 夸克+百度各一条原生链接
```

脚本在 `<skill>/scripts/`，Python 3.8+，只用标准库。上传/分享**不自己造轮子**：
夸克调 `kuake` 二进制（`scripts/install.py` 自动装），百度调 `BaiduPCS-Go` v4.0.2。

## 动手前：先自检

```bash
python <skill>/scripts/gh2pan.py doctor
```

- `kuake 可执行文件` ✗ → 跑 `python <skill>/scripts/install.py`
- `BaiduPCS-Go 可执行文件` ✗ → 从 <https://github.com/qjfoidnh/BaiduPCS-Go/releases> 下
  `BaiduPCS-Go-v4.0.2-windows-x64.zip` 解压到 `<项目>/tools/`
- `夸克 Cookie` ✗ → 按 `references/auth.md` 取 Cookie 写进项目根目录 `.env`
- `夸克登录态` / `百度登录态` ✗ 且提示过期 → Cookie 失效，重新取
- 只用一个网盘时，另一个 ✗ 不影响

## 标准流程（三步，别跳）

**1. 先 plan，看清体积**

```bash
python <skill>/scripts/gh2pan.py plan <owner/repo> [--asset-glob "*windows*"]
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

> **先判断资源在哪**：有 Release 就取资产；一个 Release 都没有（只有代码）就归档默认分支源码 zip。
> 源码包走 `github.com/.../archive/...`，**没有 Content-Length、不支持 Range**，体积是 Git tree 统计出来的量级
> （压缩前字节数，实际 zip 通常小一截，比如 43.7 MB 估 → 30.4 MB 实）。看到"1.5 GB"就别闷头下——先问用户。
> 源码包**不按估算值校验大小**，否则会一直报「大小不符」重试到死。

**2. 再 run，一次跑完**

```bash
python <skill>/scripts/gh2pan.py run <owner/repo> [参数]
```

常用组合：

| 场景 | 命令 |
|---|---|
| 默认（常见产物 + README，**夸克+百度各一条链接**） | `run owner/repo` |
| 只传夸克 | `run owner/repo --pan quark` |
| 只传百度 | `run owner/repo --pan baidu` |
| 只要 Windows 包 | `run owner/repo --asset-glob "*windows*"` |
| 指定历史版本 | `run owner/repo --release tag:v1.1.8` |
| 全部版本都存 | `run owner/repo --release all` |
| 要全量、不过滤 | `run owner/repo --all-assets` |
| 连源码一起存 | `run owner/repo --include-source` |
| 7 天有效（默认永久） | `run owner/repo --days 7` |
| 不要提取码 | `run owner/repo --no-passcode` |
| 换网络后续跑 | `push owner/repo`（复用已下载文件） |
| 只下载不上传 | `fetch owner/repo` |
| 不想真跑 | `run owner/repo --dry-run` |

**3. 交付：把链接给用户，别只报"成功"**

`run` 结束会打印并写入 `report.md`：

```
仓库      guohuiyuan/go-music-dl
版本      v1.1.9
网盘目录  /b站分享/guohuiyuan/go-music-dl/v1.1.9
分享      [quark] https://pan.quark.cn/s/xxxxxxxx?pwd=1oXX
提取码    [quark] 1oXX
分享      [baidu] https://pan.baidu.com/s/1yyyyyyyy?pwd=os5l
提取码    [baidu] os5l
文件      6/6 个 · 67.2 MB
报告      ~/.gh2pan/cache/guohuiyuan__go-music-dl/v1.1.9/report.md
```

回复用户时必须包含：**每个网盘的分享链接**（有提取码就连提取码）、**网盘目录**、**文件数与体积**、**失败项（如果有）**。
需要机读结果加 `--json`。

## 参数速查

| 参数 | 说明 |
|---|---|
| `--pan quark\|baidu` | 目标网盘，可多次；默认读 `GH2PAN_PANS`，再没有就**两个都传**（一个 repo 出两条链接） |
| `--release latest\|all\|tag:X` | 默认 `latest`（含 pre-release 的仓库会退到列表第一条） |
| `--asset-glob` / `--exclude-glob` | 按文件名 glob 过滤，可多次 |
| `--common` / `--all-assets` | 只留常见产物（默认开）/ 全量归档 |
| `--no-readme` | 不把仓库 README 原文放进归档目录 |
| `--max-assets N` | 每个 Release 最多取 N 个 |
| `--include-source` | 额外归档源码 zip |
| `--max-links N` / `--no-links` | README 直链最多补几个（默认 5） |
| `--link URL` | 手动追加要归档的直链，可多次 |
| `--remote-root` | 网盘根目录，默认 `/b站分享` |
| `--days` / `--no-passcode` | 分享有效期（0=永久，默认）/ 关掉提取码（默认带码并把码拼进链接） |
| `--max-file-mb N` | 单文件上限，超了跳过并记入失败项 |
| `--on-conflict skip\|replace` | 远端同名文件：跳过，或旧文件改名 `.bak-时间戳`（默认） |
| `--force` | 无视 state 里「已上传」的记录，强制重传 |
| `--refresh-share` | 强制新建分享链接（默认复用未过期的旧链接） |
| `--dry-run` / `--json` | 只看计划 / 机读输出 |

## 铁律

1. **不删网盘文件。** 本项目不调用任何删除接口；冲突只改名备份。用户要求删除时，让他自己到网盘 App 里操作。
2. **不打印 Cookie。** 不写进日志、报告、命令行回显；`.env` 已在 `.gitignore` 里。
3. **不谎报。** 失败项、跳过的超大文件、只记录未归档的链接，都要如实出现在报告和回复里。
4. **先看体积再动手。** 大仓库先 `plan`，跟用户确认范围；`--release all` 容易一次拉几个 GB。
5. **Cookie 过期就停下来问。** 不要反复重试登录态错误——那只会刷风控。
6. **分享默认永久、带提取码，码拼在链接里**（`?pwd=xxxx`，夸克和百度都认）。用户明确要有效期时才加 `--days`。
7. **百度一定有提取码**，这是百度的规矩，不是 bug；`--no-passcode` 只是让它随机生成，码照样会拼进链接。

## 产出物长什么样

网盘目录：

```
/b站分享/guohuiyuan/go-music-dl/v1.1.9/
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
~/.gh2pan/cache/guohuiyuan__go-music-dl/v1.1.9/
├── files/                ← 下载的文件
├── state.json            ← 每个条目的状态、远端路径
├── report.json           ← 机读报告
└── report.md             ← 人读报告
```

## 出问题时

先看 `references/troubleshooting.md`：Cookie 过期、目录冲突、上传中断、代理、Windows 编码都有对应条目。
自检永远从 `doctor` 开始。
