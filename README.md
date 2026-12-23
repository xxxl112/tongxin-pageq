# 页面取数（同心共育）· 1.9.2

不调接口、不拼 token，直接登录平台进页面，把老师在页面上看到的数字取出来：一张全页截图 + 一份页面文字。

## 安装

**Windows（PowerShell 里粘这一行，不需要 git）**

```powershell
irm https://cdn.jsdelivr.net/gh/xxxl112/tongxin-pageq@main/install-windows.ps1 -OutFile "$env:TEMP\ip.ps1"; powershell -NoProfile -ExecutionPolicy Bypass -File "$env:TEMP\ip.ps1"
```

（不要用 `irm ... | iex`：脚本里有中文，这么粘会因为编码把中文注释当命令。上面这行先存文件再跑，稳定。用 jsDelivr 镜像而不是 raw.githubusercontent.com，国内更通。）

**macOS**

```bash
git clone https://github.com/xxxl112/tongxin-pageq.git ~/tongxin-pageq
cd ~/tongxin-pageq && bash install.sh
```

两边装完都在 `~/.local/share/tongxin-pageq`，并生成 `pageq` 命令（若提示 `pageq: 找不到命令/不是内部或外部命令`，把 `~/.local/bin` 加进 PATH，或重开一个终端）。

macOS 不想用 git 的：下载仓库 zip → 解压 → 双击目录里的 `install.command`（或 `bash install.sh`）。

公司内外网都用同一个地址，不用换。

## 自动更新（装一次，以后不用管）

Windows 安装脚本已经自动注册好：每天 08:30 + 每次开机各查一次，关机/睡过头会在下次开机补跑。macOS 需要跑一次：

```bash
bash install-autoupdate.sh
```

更新只覆盖程序文件，**不动登录态和已取的截图**。日志：`~/.local/share/tongxin-pageq/update.log`。手动更新：Windows 跑 `update-windows.ps1`，macOS 跑 `bash update.sh`。看本机版本：`pageq --version`。

不想等定时任务也行：**平时用的时候就会顺手查**——每次正常跑完自动对一次远端版本（结果缓存 6 小时、查不到缓存 1 小时），有新版本在最后打一行提示 + 更新命令；`--json` 机读模式不提示。想立刻查：`pageq --check-update`（退出码 0 已最新 / 3 有新版本 / 1 网络查不到）。不想被提示：`export PAGEQ_CHECK=0`。

## 用

```bash
pageq --list                        # 看有哪些应用名
pageq --app 值周管理                 # 进页面，出截图 + 文字
pageq --app 值周管理 考勤 宿舍管理    # 多个应用：只登录一次，快很多
pageq --app 点评 --school 某某学校    # 不写 --school 就进账号下第一个机构
pageq --url "wy.html?type=wy#/wy" --name 五育综合评价
pageq --app 值周管理 --json          # 机读结果：状态、行数、学校、文件路径
```

**想更快**（1.9.0 起）：

```bash
pageq --app 考勤 宿舍管理 值周管理      # 多个页面只登录一次，默认串行（稳）
pageq --app 考勤 --no-shot            # 不要截图，只要文字：全页截图最费时，省掉约 15%
pageq --app 考勤 --cache 600          # 10 分钟内取过的页面直接用上次结果，0.1 秒返回
pageq --ask "今日值周数据"             # 常用流程默认缓存 300 秒，5 分钟内重复问直接复用
pageq --app 考勤 --net                # 顺手把这页调用的接口 JSON 存成同名 .json，便于精确核对
pageq --app 考勤 --jobs 3             # 并发（慎用：实测 3 路会有大量页面白屏，别拿它跑全量）
```

串行实测 2 秒/页左右（含首次登录），15 个应用全部读完约 30 秒；单页 1.5~3 秒。并发更快但会白屏，只在明确知道平台吃得消时才用 `--jobs`。

结果在 `~/.local/share/tongxin-pageq/shots/`：
- `应用名-时间.png` 全页截图（核对用）
- `应用名-时间.txt` 页面正文（已去掉左侧菜单和顶栏噪声），开头四行固定写清：应用、学校、时间、地址

**登录态会记住**：第一次登录成功后存到 `~/.local/share/tongxin-pageq/session.json`（带 `--school` 切机构时按机构单独保存 `session-<hash>.json`，再次切回直接复用）（仅本人可读），之后直接复用，不再每次输账号密码；会话过期或被踢会自动退回登录。

想让手机扫码登录（不想在脚本里放密码）：

```bash
pageq --manual --app 值周管理   # 弹出浏览器，扫码/输密码登录，选好学校后自动继续并记住（窗口里二维码看不清就扫 ~/pageq-login-qr.png；缓存登录态还有效时不弹窗、不用重扫，强制重登加 --relogin；token 过期会用续期令牌自动换新，扫一次可长期不扫，定时保活跑 pageq --keepalive）
pageq --relogin --app 值周管理  # 强制重登一次（换账号、换学校时用）
```

`--manual` 不需要账号文件也能跑，扫码进去就行。

跑完会打印每个页面「成功/失败 + 耗时 + 行数 + 学校」，有失败（404、无权限）会单独标出来并以退出码 2 结束，方便脚本判断。

读不到正文（白屏/空壳）的页面会自动重载一次再采样；仍没正文会标 `~~`，多半是页面自己要参数（如缺 appId）、数据在图表里，或者刚才并发调太大把平台打热了——隔一分钟重跑即可。

## 操作指引（1.9.6）

除了查数据，也能回答「这个功能在系统里怎么做」：

```bash
pageq --howto "怎么查看班级考勤"     # 查操作指引：给标题、指引链接、操作路径、正文摘要
pageq --howto-list                   # 看全部 62 条指引
pageq --howto-sync                   # 从平台「教育百问」重新同步（需登录）
pageq --ask "宿舍管理怎么操作"       # 问法带「怎么/如何/在哪/设置/发布…」会自动先查操作指引
```

知识源是平台自带「教育百问」，本地快照 `howto.json`（62 条，其中语雀链接类带正文 `doc_text`），查指引不开浏览器、离线也能用。问法不带操作词时仍走数据流程。

## 常用流程（1.9.2）

不用记应用名，直接问：

```bash
pageq --ask "今日值周数据"       # 命中「今日值周」→ 值周管理
pageq --ask "我的课表"           # 命中「我的课表」→ 调课表脚本，出今天每一节
pageq --ask "宿舍情况"           # 命中「宿舍管理」
pageq --flows                   # 看现在固化了哪些
pageq --stats                   # 看查询记录：最常问什么、哪些没命中、哪步慢
```

流程都写在 `flows.json`，加一条就是加个关键词 + 一个应用名（或一条命令），不用改代码。没命中会直接告诉你「可用流程见 --flows」，并记进日志，方便下次补。


### 本地模型兜底与直接作答（1.9.3）

本机装了 Ollama 就能用，不联网、不外传：

```bash
pageq --ask "今天谁在值班检查卫生"      # 关键词没命中 → 本地模型判断为「今日值周」
pageq --ask "今天值周扣了多少分" --answer  # 取完页面，让模型只依据正文答一句话
pageq --ask "..." --no-llm              # 关掉模型兜底，纯关键词
pageq --ask "..." --llm-model qwen3.8-27b-32k:latest   # 指定模型
```

模型的活儿只干两件：在流程清单里挑一条；把页面正文压成一句结论。前者 0.1~0.8 秒，后者 1~4 秒，都在本机算。`--stats` 里的「命中来源」能看出关键词命中多少、模型救回多少、还漏多少。


### 自检与周期性回归（1.9.4）

```bash
python3 selftest.py --quick          # 1 秒：流程表体检 + 18 条问法路由评分 + 日志体检
python3 selftest.py --full           # 全量取数回归（约 3.5 分钟），出报告
python3 selftest.py --full            # 全量回归，默认自动把返回 404 的失效路由剔出 routes.json
```

报告落在 `reports/selftest-<时间>.md`，每次一行进 `reports/history.jsonl`。退出码 0 正常 / 1 有页面异常 / 2 正文过少超一成 / 3 路由准确率低于 85%，可直接挂定时任务。

路由评分用 18 条固定问法（含 2 条「不该硬答」的负样本），改 flows 或换模型后跑一遍就知道有没有掉分。

已固化 31 条一句话流程（含听评课、循证教研、教师巡课、课堂分析、调代课、智慧课表、作文批改、成绩分析、选课系统、无纸化测评、学生争章、学生荣誉、奖项登记、点评学生、值日巡视、每日食谱、心理健康平台）。

**查询日志**在 `queries.jsonl`：每次 `--ask` 记一行（原话、命中流程、耗时、字数、学校、返回码）。`--stats` 从它算三张表：最常问的原话、没命中的原话、最慢的几步。这是后面调优的依据——补关键词、加流程、或者把慢的步骤换掉。

## 几条规矩

1. **先看结果里的学校名**。同一账号能进多所学校，报数必须说清是哪个学校。txt 第二行就是学校，没识别出来会写「未识别（看截图确认）」。
2. **数字只认页面上的**。页面上有筛选条件（日期、班级、校区），报数要带上这些范围。
3. **19 个应用本域读不到**：16 个是外部平台（资产、场地预约、校长信箱、心理测评、一卡通大屏等），2 个是大屏，1 个只走钉钉客户端。脚本会直接提示，别硬凑数。
4. **要整表对账走平台导出**。页面有分页，截图只到当前页；点餐明细、花名册这类用导出 Excel 更准。

## 环境

- Windows 10/11 或 macOS，Python 3.9+ + playwright（安装脚本会自动装 chromium，首次约 150MB）。
- 账号文件可选：默认找 `~/txgy/chats/2026-11-26/new-chat-1/tongxin/config/account.json`，没有就只用 `--manual` 扫码登录；换位置用 `--acct` 或环境变量 `TXQ_ACCT`。**仓库里不含任何账号密码**。

## 版本

当前见 `VERSION`，变更见 `CHANGELOG.md`。本机装的是哪版：`pageq --version`。