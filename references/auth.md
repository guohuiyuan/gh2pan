# 认证：拿到并保管好网盘 Cookie

本项目不实现登录，只消费浏览器里已经登录的会话。

- **夸克**：整段 Cookie 交给 `kuake`，优先级
  `KUAKE_COOKIE > KUAKE_PUS + KUAKE_PUUS > -cookies 参数 > kuake auth save 持久化的凭证`
- **百度**：整段 Cookie 交给 `BaiduPCS-Go`，只用 `BAIDU_COOKIE`（或 `--baidu-cookie`）

## 夸克：取 Cookie（30 秒）

1. 浏览器打开 <https://pan.quark.cn> 并登录。
2. `F12` → **Network** → 刷新页面 → 点任意一条 `drive-pc.quark.cn` 的请求。
3. 在 **Request Headers** 里找到 `Cookie:`，整段复制（不是只复制 `__puus` 一个值）。

一段完整 Cookie 通常含 `__pus`、`__puus`、`_UP_*`、`tfstk` 等键。**下载、上传、分享都要完整段。**

## 存 Cookie（三选一）

**A. 项目根目录 `.env`（推荐，最省事）**

```bash
cp .env.example .env
# 编辑 .env：KUAKE_COOKIE=<粘贴整段 Cookie>
```

`kuake` 会从**当前工作目录**加载 `.env`；本项目的 `kuakecli.py` 固定以项目根目录为 cwd，所以放在根目录即可。
`.env` 已在 `.gitignore` 中，不会被提交。

**B. 环境变量**

```bash
export KUAKE_COOKIE='__pus=...; __puus=...; ...'     # Linux / macOS / Git Bash
$env:KUAKE_COOKIE = "__pus=...; ..."                  # PowerShell
```

**C. kuake 自带的持久化（v1.6.0+）**

```bash
export KUAKE_COOKIE='...'
python -c "import sys;sys.path.insert(0,'scripts');from kuakecli import Kuake;print(Kuake()._run(['auth','save']))"
```

或在项目根目录直接执行 `tools/kuake.exe auth save`，之后 `auth status` 查看、`auth clear` 清除。
持久化文件在系统配置目录（Windows 为 `%APPDATA%\kuake\credentials.json`，带仅当前用户的 ACL）。

## 百度：取 Cookie（30 秒）

1. 浏览器打开 <https://pan.baidu.com> 并登录。
2. `F12` → **Network** → 刷新页面 → 点任意一条 `pan.baidu.com` 的请求。
3. 在 **Request Headers** 里找到 `Cookie:`，整段复制。

**必须包含 `BDUSS` 和 `STOKEN`**——少了任何一个都登录不了。整段通常还含
`BAIDUID`、`PANPSC`、`BDCLND`、`STOKEN` 等键，一起复制就好，不用挑。

写进 `.env`：

```bash
BAIDU_COOKIE=PANWEB=1; BDUSS=...; STOKEN=...; ...
```

`.env` 里这一行**只按第一个 `=` 切分**，所以值里带 `=`、`;`、`%` 都不影响。

### 登录态存哪儿

`baiducli.py` 每次跑都用 Cookie 重新 `login` 一次，登录态落在
`~/.gh2pan/baidupcs/`（通过 `BAIDUPCS_GO_CONFIG_DIR` 钉死）。
这样不会跟用户本机其它百度账号互相顶掉，也不会往 `%APPDATA%` 里乱写。

## 自检

```bash
python scripts/gh2pan.py doctor
```

看到这两行才算通：

```
[✓] 夸克登录态: <昵称> · 容量 ...
[✓] 百度登录态: <昵称> · uid <数字> · 9.0TB, 已用空间: ...
```

## Cookie 会过期

- **夸克**：`__puus` 大约 3 小时刷新一次；长时间不用、异地登录、改密码都会让它失效。
  典型表现：`kuake user` 返回 `success: false`，message 里带 `登录`、`token`、`401`、`require login`。
- **百度**：`BDUSS` 长期有效，但改密码、踢设备、风控会立刻作废。
  典型表现：`who` 里 `uid: 0`，或 `login` 报"Cookie 无效或已过期"。
- 处理：重新按上面步骤取 Cookie，覆盖 `.env` 里那一行。**不要**反复重试同一个失效 Cookie，会触发风控。

## 安全

- Cookie = 完整登录态，泄露等于把网盘交出去。不要贴进 issue、截图、聊天记录、提交历史。
- 本项目的 `--json` 输出与 `report.*` **不含 Cookie**；`doctor` 只报"已配置/未配置"。
- 多人共用机器时，用 `kuake auth save` 的持久化凭证（带 ACL）比 `.env` 更稳妥。
