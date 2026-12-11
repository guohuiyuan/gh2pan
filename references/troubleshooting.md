# 故障排查

永远从自检开始：

```bash
python scripts/gh2pan.py doctor
```

---

## 1. 找不到 kuake 可执行文件

```
KuakeError: 找不到 kuake 可执行文件。
```

按顺序找：`--kuake` 参数 → `KUAKE_BIN` → `<项目>/tools/kuake[.exe]` → `~/.gh2pan/bin/kuake[.exe]` → `PATH`。

```bash
python scripts/install.py                 # 自动下当前平台的二进制
python scripts/install.py --force         # 重装
python scripts/install.py --version v1.6.0
```

平台支持：Windows amd64、Linux amd64/arm64、macOS amd64/arm64。**Windows 原生可用**（这也是选 kuake 而不是官方 WSL-only CLI 的原因）。

## 2. Cookie 失效

`doctor` 里 `[✗] 夸克登录态: Cookie 可能已过期` 或 `[✗] 百度登录态: Cookie 可能已过期`。

- 重新取 Cookie（见 `auth.md`），覆盖 `.env` 的 `KUAKE_COOKIE` / `BAIDU_COOKIE`。
- 夸克别用 `__puus` 单值凑：上传/分享需要完整 Cookie 段。
- 百度必须同时有 `BDUSS` 和 `STOKEN`；`who` 里 `uid: 0` 就是没登上。
- 频繁失效 → 换 `kuake auth save` 持久化，或确认没在别处重复登录。

## 2b. 找不到 BaiduPCS-Go 可执行文件

```
BaiduError: 找不到 BaiduPCS-Go 可执行文件。
```

按顺序找：`--baidupcs` 参数 → `BAIDUPCS_BIN` → `<项目>/tools/BaiduPCS-Go[.exe]`
→ `<项目>/tools/BaiduPCS-Go*/BaiduPCS-Go[.exe]` → `~/.gh2pan/bin/` → `PATH`。

从 <https://github.com/qjfoidnh/BaiduPCS-Go/releases> 下 `BaiduPCS-Go-v4.0.2-windows-x64.zip`，
解压到 `<项目>/tools/`（目录名带版本号也没关系，会自动找到）。

## 2c. 百度上传/分享报错

| 现象 | 原因 | 处理 |
|---|---|---|
| `上传未见成功提示` | 目标目录不存在，或文件被风控拦 | 先 `ensure_dir`；换个文件名/目录重试 |
| `没解析出分享链接` | 分享被拒（大文件、敏感内容、当日上限） | 看 `raw` 字段里的原文，必要时人工在网页端建 |
| 分享链接没有 `?pwd=` | 百度某些账号建分享不带码 | 用 `share list` 里的「提取密码」列 |
| 上传很慢（几百 KB/s） | 非会员被限速 | 正常，百度对第三方客户端一律限速 |

`ls -l` 是文本表格，`baiducli.list_dir()` 按列宽解析。如果某行名字里有连续两个空格，
这一行会被丢掉——表现是「远端已存在」判断失效、重跑会重传一次。不会丢数据。

## 3. GitHub API 配额用尽

```
GitHub API 配额用尽（20:31:07 重置）。设置 GITHUB_TOKEN 可提到 5000 次/小时。
```

未认证 60 次/小时。`plan` 一次大约 3 次调用（仓库、Release、README），跑几十个仓库就会撞线。

```bash
export GITHUB_TOKEN=ghp_xxx      # 只读 public_repo 即可
```

注意：**资产下载不占 API 配额**（走 objects.githubusercontent.com），只有元数据查询占。

## 4. 下载很慢 / 下到一半断了

**先分清是哪类资源**：

| 资源 | 实际地址 | Range 续传 |
|---|---|---|
| Release 资产 | `objects.githubusercontent.com` | 支持，重试会从断点续 |
| 源码归档 zip | `codeload.github.com`（动态打包） | **不支持**，实测带 `Range` 仍返回 `200` 全量，断了只能重下 |

本机实测同一时刻：走沙箱代理 880 KB/s，Clash 7897 177 KB/s，直连 118 KB/s。但 `api.github.com` 反而直连更快（0.34 s vs 0.43 s）——**元数据直连、大文件走代理**是最优组合：

```bash
export NO_PROXY="127.0.0.1,localhost,api.github.com"
```

- 中断了不要重来：Release 资产的 `.part` 残片会 HTTP Range 续传。
- 源码 zip 没有续传能力：**上 GB 的仓库别硬下**，先 `plan` 看体积，用 `--max-file-mb` 设闸，或者干脆只归档 Release。
- **超大仓库的源码包会被源头限速**：实测 1.53 GB 的仓库（1784 个文件），codeload 空载也只有 **80 KB/s**——因为它在服务端边打包边流式输出，瓶颈不在本地带宽。这种仓库下完要几小时，建议改用 `--release tag:X` 归档具体版本，或只归档它真正的产物。
- 代理抖动会以 `Tunnel connection failed: 502`、`Remote end closed connection`、`handshake operation timed out` 的形式出现，下载器会自动重试 3 次（2/4/8 s 退避），仍失败才记为失败项，重跑即续。

## 5. 目录已存在 / 同名冲突

- 建目录是幂等的：`已存在`、`exist`、`同名冲突`、`doloading` 都被当作成功。
- 远端已有同名但大小不同的文件：默认 `--on-conflict replace`，把旧文件 `rename` 成 `{原名}.bak-{时间戳}` 再上传；`--on-conflict skip` 则保留旧文件、跳过上传。
- 本项目**没有删除能力**，旧文件只能自己到夸克 App 里清。

## 6. 上传中途断掉

重跑同一条命令：

```bash
python scripts/gh2pan.py push owner/repo
```

已 `uploaded` 的条目会通过远端 `list` 比对大小直接跳过，只补没传完的。
如果整段网络都不可用，`fetch` 阶段可以离线完成，等网络恢复再 `push`。

## 7. 分享失败

- `没有成功上传的文件，跳过分享`：先看 `report.md` 的失败项。
- 目录刚建好、文件还在服务端处理时分享可能失败，等几秒重跑 `push`。
- 分享接口对频率敏感：`--release all` 一次建几十个分享容易触发限流，建议分批。

## 8. Windows 中文乱码 / 输出截断

脚本启动时把 stdout/stderr 强制成 UTF-8；若在 GBK 控制台里仍乱码：

```bash
chcp 65001
```

或在 PowerShell 里 `$OutputEncoding = [Console]::OutputEncoding = [Text.UTF8Encoding]::new()`。

## 9. 代理导致的 TLS 错误

`SSL: CERTIFICATE_VERIFY_FAILED` / `Connection reset`：

- 确认 `HTTPS_PROXY` 指向的代理还活着（本机常见 `127.0.0.1:62868` / `7897`，端口会变）。
- 公司网络拦截时，给 Python 配 `REQUESTS_CA_BUNDLE` 不管用（本工具用 urllib），改设 `SSL_CERT_FILE` 指向企业根证书。

## 10. `plan` 里出现一堆没用的链接

README 里的徽章、localhost 示例、star-history 图已被过滤。若还有噪声：

- `--no-links` 整体关掉；
- `--max-links 0` 只保留索引不补直链；
- 或直接把该链接从归档范围里排除——索引区只是记录，不会下载。

## 11. 想知道上次跑到哪了

```bash
python scripts/gh2pan.py status
```

或看 `~/.gh2pan/cache/{owner}__{repo}/{tag}/state.json` 里每个条目的 `status` 与 `error`。
