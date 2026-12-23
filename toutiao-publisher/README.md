# toutiao-publisher

今日头条（长文图文 + 微头条）自动化发布，以及百家号官方 API 发布工具。

| 平台 | 方式 | 说明 |
|------|------|------|
| 今日头条 | 本机 Chrome 操控创作者后台 | 个人号无图文官方发布 API |
| 百家号 | 开放平台 `app_id` + `app_token` | 官方接口；默认校验头条已满 72 小时 |

**一篇内容一个文件夹。** 支持「长文 + 微头条」合包，也支持**只有微头条**的包。正式发布后会写时间标记与长文链接文件，方便微头条评论区导流，以及满 72 小时后再发百家号（头条首发规则）。

---

## 目录

1. [安装](#安装)
2. [文章文件夹结构](#文章文件夹结构)
3. [草稿 vs 正式发布](#草稿-vs-正式发布)
4. [快速开始](#快速开始)
5. [命令详解](#命令详解)
6. [发布后延时自动评论](#发布后延时自动评论)
7. [推荐发布流程](#推荐发布流程)
8. [配置说明](#配置说明)
9. [发布记录文件](#发布记录文件)
10. [调试与排错](#调试与排错)
11. [百家号注意](#百家号注意)
12. [本地数据与安全](#本地数据与安全)

---

## 安装

```powershell
cd D:\Project\python\toutiao-publisher
pip install -e .
playwright install chrome
```

要求：已安装本机 **Google Chrome**（工具通过 Playwright 的 `channel="chrome"` 启动持久化配置）。

可选初始化配置：

```powershell
toutiao config init
toutiao config show
```

---

## 文章文件夹结构

### 标准包（长文 + 微头条）

```text
TT-001｜选题名/
  长文/
    title.txt                 # 主标题（优先）
    titles.txt / 标题备选.txt # 备选标题
    正文.md / article.md      # 长文正文
    封面-3比2.jpg             # 文件名含「封面」即可
    images/                   # 正文插图
      01.jpg
      02.jpg
    sources.md                # 核验备忘（不上传）
    preview.html              # 本地预览（不上传）
    long_publish.json         # 正式发布后自动生成（链接+时间）
  微头条/
    正文.txt                  # 或：微头条正文.txt / 微头条.txt
    images/                   # 配图（也支持直接放在微头条目录下）
      配图01.jpg
      配图02.jpg
      配图03.jpg
    核验与发布备注.txt         # 不上传
  publish_status.json         # 根目录时间标记（百家号 72 小时用）
```

说明：

- 长文正文支持 Markdown / HTML / TXT；插图用 `![图片描述](images/01.jpg)`，描述会写入编辑器「图片描述」。
- 封面走「展示封面」；正文图走编辑器插图，二者分开。
- 长文发布时会**强制取消**「同时发布至微头条」（平台自动同步质量差，建议另发独立微头条导流）。
- 微头条配图会扫描：`微头条/` 根下散落图片，以及 `images/`、`配图/`、`img/`、`pics/`、`图片/` 子目录（最多 9 张）。

### 纯微头条包（无长文）

```text
TT-028｜选题名/
  微头条/
    正文.txt
    images/
      配图01.jpg
      ...
```

```powershell
toutiao wtt draft   ".\TT-028｜选题名"
toutiao wtt publish -y ".\TT-028｜选题名"
```

无长文时不会做评论区绑定；日志会提示「纯微头条包，无长文可绑定」。

### 旧版扁平结构（兼容）

根目录直接放 `article.md` + `cover.jpg` 等也可识别（无「长文」子目录时，以包根为内容目录）。

### 标题如何解析

优先级大致为：

1. 命令行 `-t / --title`
2. `title.txt` / `标题.txt` / `标题备选.txt` / `titles.txt`
3. Markdown 一级标题 `# …`
4. 文件夹名（去掉 `TT-数字｜` 与打包时间戳后缀）

---

## 草稿 vs 正式发布

| 命令 | 是否真正发出 | 说明 |
|------|--------------|------|
| `long draft` / `wtt draft` | **否** | 只填表单；微头条会尽量点「存草稿」 |
| `long publish -y` / `wtt publish -y` / `both publish -y` | **是** | 必须加 `-y/--yes`，否则拒绝执行 |

示例：`toutiao wtt draft …` 成功时日志为 `"mode": "draft"`、`已点存草稿`——内容还在草稿箱，**没有发布**。

正式发布请用：

```powershell
toutiao wtt publish -y ".\文章包路径"
```

---

## 快速开始

```powershell
# （可选）只登录一次，登录态保存在 .toutiao-data/chrome-profile/
toutiao login
toutiao status

# 一键：长文 → 写链接 → 微头条 → 评论区尝试绑定长文
toutiao both publish -y ".\TT-001｜选题名"

# 或分步
toutiao long publish -y ".\TT-001｜选题名"
toutiao wtt publish -y ".\TT-001｜选题名"
```

行为说明：

- **自动登录检测**：`long` / `wtt` / `both` 未登录时会弹出 Chrome 引导扫码/账密，终端按回车后继续。
- **`--keep-open`**：发完先不关浏览器，便于人工核对；默认按配置 `keep_open`（一般为自动关）。
- **发布时不抓前台链接**：避免审核中误抓到别人的作品链；`long_publish.json` 只记标题。需要绑微头条时再 `long mark --url` + `wtt bind`。
- **提交前自动核对**：与本地素材包比对标题/正文片段、插图或配图数量、「头条首发」；不一致会先自动修复一次，仍不对则**中止发布**并截图 `verify_fail`，避免错发。
- **发布后延时自动评论（默认开启）**：正式发布成功后再等约 8 分钟定位作品并发运营评论（可置顶）：长文按标题，微头条按正文指纹。详见 [发布后延时自动评论](#发布后延时自动评论)。`draft` 不会触发。
- **任务账本**：正式提交会写入仓库根目录 `publisher_store`。异常中断后先核对，再用 `python main.py resolve`；不要直接重跑同一篇。

---

## 命令详解

### 登录与状态

```powershell
toutiao login          # 打开后台，完成登录后终端回车
toutiao status         # 查看是否已登录、配置目录
```

### 长文 `toutiao long`

```powershell
# 只填草稿（不写发布记录）
toutiao long draft ".\文章包"

# 正式发布（写入 长文/long_publish.json + 根目录 publish_status.json）
toutiao long publish -y ".\文章包"
toutiao long publish -y ".\文章包" -t "覆盖标题" --keep-open

# 正式发布后默认会延时自动评论；单次关闭 / 改等待分钟数：
toutiao long publish -y ".\文章包" --no-comment-after
toutiao long publish -y ".\文章包" --comment-after-minutes 6

# 长文已在网页手动发过：补写链接，供微头条绑定
toutiao long mark ".\文章包" --url "https://www.toutiao.com/item/xxxx/"

# 查看长文发布记录
toutiao long show ".\文章包"
```

兼容旧命令：`toutiao draft` / `toutiao publish` 等同于 `long draft` / `long publish`。

长文发布流程要点：

1. 填标题、正文、插图与图片描述、封面、广告/首发/作品声明等。
2. 取消「同步微头条」。
3. 点击底栏「发布」或「预览并发布」；若有确认弹层会自动点确认；失败会自动重试（适配页面改版）。
4. 等待约 66 秒后尽量解析前台可分享链接（`www.toutiao.com/...`，拒绝 mp 预览页）。

### 微头条 `toutiao wtt`

```powershell
# 只填草稿（不发布）
toutiao wtt draft ".\文章包"

# 正式发布；若存在 long_publish.json，会尝试在评论区绑定长文链接
toutiao wtt publish -y ".\文章包"

# 明确不绑定长文（仍可能触发「发布后延时运营评论」）
toutiao wtt publish -y ".\文章包" --no-bind

# 指定长文链接覆盖
toutiao wtt publish -y ".\文章包" --bind-url "https://www.toutiao.com/item/xxxx/"

# 关闭 / 调整发布后延时运营评论
toutiao wtt publish -y ".\文章包" --no-comment-after
toutiao wtt publish -y ".\文章包" --comment-after-minutes 8

# 微头条已发出但「绑定长文」失败：审核通过后补绑（不会再发一条微头条）
toutiao wtt bind ".\文章包" --wtt-url "https://www.toutiao.com/...."
```

说明：

- 支持**只有「微头条」目录**的文章包。
- `draft` ≠ `publish`：draft 只存草稿，也不触发延时运营评论。
- 「头条首发」跟随配置 `toutiao_first`（`toutiao config set --toutiao-first false` 可关闭）。
- **两种「评论」不要混淆**：
  - `--no-bind` / `wtt bind`：在微头条评论区贴**长文导流链接**（绑定用）。
  - `--comment-after`：发布后再发一条**运营默认文案**（关注/点赞引导等），见下文专节。
- `bind` 必须在微头条**前台详情页**操作，**禁止**在「发布微头条」页乱点发布。强烈建议传入 `--wtt-url`。
- 若发布后立刻绑定失败（审核中、列表里还找不到），等审核通过再 `wtt bind`。

### 一键 `toutiao both`

```powershell
toutiao both publish -y ".\文章包"
toutiao both publish -y ".\文章包" --no-comment-after
toutiao both publish -y ".\文章包" --comment-after-minutes 6
```

顺序：

1. 发长文并写 `long_publish.json`
2. 发微头条，并（默认）在微头条评论区尝试**绑定长文链接**
3. 整包发完后，再按配置**延时**发运营评论（长文前台链、微头条前台链**各一条**，有链才评；只等一轮，不会 long/wtt 各等一次）

### 批量定时 `toutiao batch`

按输入顺序排队；**每个文章包后跟完整日期时间**（必须带日期）：

```powershell
toutiao batch publish -y --mode both `
  "C:\...\TT-037｜选题A" "2026-12-09 14:30" `
  "C:\...\TT-038｜选题B" "2026-12-09 15:00" `
  "C:\...\TT-039｜选题C" "2026-12-10 09:00"
```

常用参数：

| 参数 | 含义 |
|------|------|
| `--mode both\|long\|wtt` | 发布模式；默认 `both` |
| `--comment-after` / `--no-comment-after` | 覆盖配置：是否在每包发布成功后延时运营评论 |
| `--comment-after-minutes N` | 覆盖配置：延时分钟数（建议 6～8） |

行为细节：

- **`both` 自适应**：包里只有微头条 → 只发微头条；只有长文 → 只发长文；两者都有 → 先长后微。预检不再因「无长文」整批失败。
- **发布后延时评论（默认开）**：该包发布成功后等待约 8 分钟，再对拿到的前台链接发默认运营评论；然后再进入下一包的定时等待。因此排期时请给相邻包留出「发文耗时 + 延时评论」的空隙。
- 日期时间格式：`YYYY-MM-DD HH:MM` / `YYYY-MM-DDTHH:MM` / `YYYY/MM/DD HH:MM`（含空格请加引号）。
- 到点才发；若轮到时计划已过，警告并**立即发布**该包。
- 批量强制不保持浏览器打开（避免卡住队列）。
- **命令一输入就立即预检全部包**；**全部预检通过**后才检查登录并进入定时；任一预检失败则直接退出、不开始等待。
- 结束后写 `.toutiao-data/batch_last_report.json`（结果里可含 `comment_after` 字段）。

**错误策略：**

| 类型 | 行为 | 例 |
|------|------|----|
| 预检失败（输入后立刻） | **不进入定时**，整批退出 | 缺长文/微头条、路径无效、无法加载素材 |
| 系统/环境 | **整批停止** | 未登录、打开超时、浏览器/Chrome 失败 |
| 到点后单包内容问题 | **跳过该包**，禁止发出问题内容，继续后续包 | 发布前核对失败、标题/配图不一致 |
| `both` 长文成功、微头条内容失败 | 长文保留，微头条 skipped（partial），继续下一包 | — |
| `both` 微头条系统失败 | 整批停止 | — |
| 延时运营评论失败 | **不影响发文成功判定**；记入结果后继续下一包 | 无前台链接、评论框未出、前台未登录 |

**退出码：** `0` 全成功；`1` 有跳过/部分成功；`2` 系统错误停止。

### 评论置顶 `toutiao comment`（手动）

在**已发布**作品的前台详情页发一条评论，并默认尝试置顶（需作者身份）。这与「发布后自动延时评论」用的是同一套评论能力；区别是这里由你**立刻手动指定链接**。

```powershell
# 推荐：文案写在配置/默认文件里，命令只需给链接
toutiao comment post --url "https://www.toutiao.com/w/xxxx/"

# 临时覆盖文案
toutiao comment post --url "https://www.toutiao.com/item/xxxx/" --text "补充说明：……"
toutiao comment post --url "https://www.toutiao.com/item/xxxx/" -f .\评论.txt

# 从文章包读取 long_publish.json 里的长文链接（同样可省略 --text）
toutiao comment post ".\TT-041｜选题"

# 只发评论、不置顶
toutiao comment post --url "https://www.toutiao.com/w/xxxx/" --no-pin
```

**批量多作品评论**（同一条文案；**默认按链接字符串排序**后依次执行；共用一次浏览器登录）：

```powershell
# 多个 --url
toutiao comment batch --url "https://www.toutiao.com/w/111/" --url "https://www.toutiao.com/w/222/"

# 位置参数
toutiao comment batch "https://www.toutiao.com/w/111/" "https://www.toutiao.com/w/222/"

# 从文件读链接列表（每行一个；# 开头为注释）
toutiao comment batch --url-file .\urls.txt

# 保持输入顺序、不按链接排序
toutiao comment batch --no-sort --url-file .\urls.txt

# 批量不置顶
toutiao comment batch --url-file .\urls.txt --no-pin
```

结束后写 `.toutiao-data/comment_batch_last_report.json`。单条内容失败会继续下一条；登录/浏览器类错误整批停止（退出码 `2`）。

默认评论文案来源（可同时配置；优先级从高到低）：

| 优先级 | 来源 | 说明 |
|--------|------|------|
| 1 | `--text` / `-t` | 命令行临时文案 |
| 2 | `--text-file` / `-f` | 从文件读 UTF-8 文案 |
| 3 | `comment_text_file` | 如项目根 `comment-default.txt`，**每次命令重新读文件** |
| 4 | `comment_text` | 写在 `toutiao.config.toml` 里的内嵌文案 |

```powershell
toutiao config set --comment-text-file "comment-default.txt"
toutiao config set --comment-text "欢迎关注，每日分享热点"
```

注意：

- 必须用 `www.toutiao.com` 前台链接；不要用 `mp.toutiao.com` 发布页。
- **去重优先于成功**：若本账号已有相同评论，**绝不发送第二条**；已存在时若开了 `--pin` 仍会尝试置顶。
- **成功以评论区真正出现为准**；仅填入输入框或点了灰色按钮不算成功。
- **前台登录**：评论走 `www.toutiao.com`，发文走 `mp.toutiao.com`。同一账号也可能是两套 cookie；缺前台登录时会停下来让你在自动化 Chrome 里再登一次。
- 作品仍在审核、或前台评论框未出来时可能失败；手动评论可加 `--keep-open` 核对。

### 时间标记与百家号

自动发布仅记录提交时间。确认文章已公开后再执行 `toutiao mark`，可用 `--published-at "2026-12-14T10:00:00+08:00"` 指定实际公开时间。旧版自动写入的标记也需要确认。审核中不开始计时。相同目录已有百家号提交记录时，即使传入 `--force` 也不会重发。

```powershell
# 手动标记头条已发（无链接时只写时间；有 --url 时同步 long_publish）
toutiao mark ".\文章包"
toutiao mark ".\文章包" --url "https://www.toutiao.com/item/xxxx/"

# 查看是否已满 72 小时（小时数见配置 first_publish_wait_hours）
toutiao wait-status ".\文章包"
toutiao bjh check ".\文章包"

# 百家号发布（默认未满等待时间则拒绝）
toutiao bjh publish ".\文章包"
toutiao bjh publish ".\文章包" --force   # 跳过等待（会破坏首发规则，慎用）
```

### 配置命令

见下文 [配置说明](#配置说明)。常用：

```powershell
toutiao config show
toutiao config init
toutiao config init --force
toutiao config set --cover-mode auto --ad true --toutiao-first true
toutiao config set --comment-after-publish true --comment-after-publish-minutes 8
toutiao config set --bjh-app-id 你的ID --bjh-app-token 你的TOKEN --bjh-wait-hours 72
```

---

## 发布后延时自动评论

正式发布（`long` / `wtt` / `both` / `batch` 的 `-y`）成功后，工具可以**自动再等一段时间**，用默认运营文案到前台作品下发评论并尝试置顶。这是为了躲开刚发布时审核未完成、评论框未就绪的情况。

### 它做什么 / 不做什么

| | 延时运营评论（comment_after） | 微头条绑定长文（bind） |
|--|------------------------------|------------------------|
| 触发 | 正式发布成功后，再等 N 分钟 | 发微头条流程内（约等 66 秒后） |
| 文案 | `comment_text_file` / `comment_text`（如「帮忙点关注」） | 固定导流格式：引导打开长文链接 |
| 目标页 | 长文前台链、和/或微头条前台链 | 仅微头条前台详情 |
| 关闭方式 | `--no-comment-after` 或配置 `comment_after_publish=false` | `--no-bind` |
| 失败影响 | **不否定发文成功**；写进结果里的 `comment_after` | 发文仍算成功，可稍后 `wtt bind` |

`draft`（草稿）**不会**触发延时运营评论。

### 默认行为

配置默认（见 `toutiao.config.toml`）：

```toml
comment_after_publish = true
comment_after_publish_minutes = 8   # 建议 6～8
comment_text_file = "comment-default.txt"
```

流程概要：

1. 发布成功（**不抓前台链接**）：长文记标题；微头条写入 `微头条/wtt_publish.json` 正文指纹（头/中/尾，无标题）。
2. 等待 `comment_after_publish_minutes` 分钟（已过则立刻评）。
3. 打开作品管理定位作品：长文**按标题**；微头条**按正文指纹**（打开页再校验正文片段），再发默认运营评论。
4. 仍在审核或匹配不到则跳过/失败，可稍后再试或手动 `toutiao comment post --url ...`。

`both` / `batch --mode both`：整包发完后**只等待一轮**；有长文按标题评，有微头条再按指纹评。

### 如何开关与改时间

```powershell
# 永久改配置
toutiao config set --comment-after-publish true
toutiao config set --comment-after-publish-minutes 6
toutiao config set --comment-after-publish false

# 单次命令覆盖（不改配置文件）
toutiao long publish -y ".\文章包" --no-comment-after
toutiao wtt publish -y ".\文章包" --comment-after-minutes 8
toutiao both publish -y ".\文章包" --comment-after-minutes 6
toutiao batch publish -y --mode both --comment-after-minutes 8 `
  ".\包A" "2026-12-12 18:00" `
  ".\包B" "2026-12-12 19:00"
toutiao batch publish -y --no-comment-after --mode wtt ".\包A" "2026-12-12 18:00"
```

### 批量排期注意

若开启延时评论，每一包大约会多占用「发文时间 + N 分钟等待 + 评论时间」。相邻两包的计划时间请留足空隙，例如 8 分钟延时时，不要把两包排成只差 5 分钟。

---

## 推荐发布流程

### 方案 A：一键（日常首选）

```powershell
toutiao both publish -y ".\TT-xxx｜选题名"
# 发完后默认再等约 8 分钟自动发运营评论；不需要则加 --no-comment-after
```

### 方案 B：分步（便于单独核对）

```powershell
toutiao long publish -y ".\TT-xxx｜选题名"
# 浏览器/后台确认长文无误后
toutiao wtt publish -y ".\TT-xxx｜选题名"
# 若「绑定长文」失败，审核通过后：
toutiao wtt bind ".\TT-xxx｜选题名" --wtt-url "微头条前台链接"
# 若自动运营评论失败或缺链接，可手动：
toutiao comment post --url "https://www.toutiao.com/w/xxxx/"
```

### 方案 C：只有微头条

```powershell
toutiao wtt publish -y ".\TT-xxx｜选题名"
```

### 方案 D：多包定时 + 延时评论

```powershell
toutiao batch publish -y --mode both --comment-after-minutes 8 `
  ".\TT-046｜选题A" "2026-12-12 18:00" `
  ".\TT-047｜选题B" "2026-12-12 19:00"
```

### 满 72 小时后发百家号

```powershell
toutiao wait-status ".\TT-xxx｜选题名"
toutiao bjh publish ".\TT-xxx｜选题名"
```

---

## 配置说明

配置文件：项目根目录 [`toutiao.config.toml`](toutiao.config.toml)

查看 / 修改：

```powershell
toutiao config show
toutiao config init
toutiao config set --toutiao-first true --comment-after-publish true --comment-after-publish-minutes 8
toutiao config set --comment-text-file "comment-default.txt"
toutiao config set --browser-proxy direct
toutiao config set --bjh-app-id 你的ID --bjh-app-token 你的TOKEN --bjh-wait-hours 72
```

### 头条相关

| 项 | 含义 |
|----|------|
| `cover_mode` | `auto`：按封面数量自动（0→无图，1～2→单图，≥3→三图）；也可写死 `单图` / `三图` / `无图` |
| `ad` | 是否投放广告收益 |
| `toutiao_first` | 「头条首发」：`true` 勾选 / `false` 不勾选（长文与微头条相同；改配置后才会生效，不是只改网页勾选） |
| `sync_weitoutiao` | 长文页「同时发布至微头条」。**建议 `false`**，另用 `wtt` 发独立微头条 |
| `work_claims` | 作品声明多选，文案须与后台选项一致（如 `个人观点，仅供参考`） |
| `keep_open` | 发完是否默认保持浏览器打开 |
| `browser_proxy` | `direct`=强制不走代理（默认）；`system`=跟系统；或 `http://host:port` |
| `content_format` | 默认正文格式：`markdown` / `html` / `text` |
| `content_names` | 长文正文候选文件名列表 |
| `cover_names` | 封面候选文件名列表 |

### 评论相关

| 项 | 含义 |
|----|------|
| `comment_text_file` | 默认评论文件（相对项目根）；**每次发评都会重新读取** |
| `comment_text` | 内嵌默认评论文案（文件优先于本项） |
| `comment_after_publish` | 正式发布成功后是否延时自动发运营评论（默认 `true`） |
| `comment_after_publish_minutes` | 延时分钟数（默认 `7`，允许 1～120；建议 6～8） |

### 百家号 `[baijiahao]`

| 项 | 含义 |
|----|------|
| `app_id` / `app_token` | 后台「开发 → 基本配置」获取（部分新号可能无入口） |
| `is_original` | 是否原创 |
| `origin_url_template` | 原文地址模板，可用 `{slug}`（文件夹名）；接口必填、用于去重 |
| `first_publish_wait_hours` | 默认 `72`，相对 `publish_status.json` 里头条发布时间 |

---

## 发布记录文件

### 根目录 `publish_status.json`

头条 `publish` / `mark` 成功后写入，供百家号等待校验：

```json
{
  "toutiao": {
    "published_at": "2026-12-08T11:50:00+08:00",
    "mode": "publish",
    "title": "示例标题"
  },
  "baijiahao": {
    "published_at": null,
    "article_id": null
  }
}
```

### 长文目录 `long_publish.json`

```json
{
  "title": "示例长文标题",
  "url": "https://www.toutiao.com/item/xxxx/",
  "published_at": "2026-12-08T11:50:00+08:00",
  "mode": "publish"
}
```

微头条发布时读取此文件，在评论区写入引导阅读长文的链接。同目录通常还有便于查看的 `long_publish.txt`。

---

## 调试与排错

### 调试图位置

失败或关键步骤会截图到：

```text
.toutiao-data/debug/
```

常见文件名：

| 文件名片段 | 含义 |
|------------|------|
| `publish_page` / `wtt_publish_page` | 刚打开发布页 |
| `body_filled` / `wtt_filled` | 正文（及配图）填完 |
| `before_publish_click` / `after_publish_click_*` | 点击发布前后 |
| `confirm_publish_fail` | 确认发布按钮未找到 |
| `published` / `wtt_published` | 提交后页面 |
| `verify_ok` / `verify_fail` | 与本地素材核对通过 / 失败（微头条带 `wtt_` 前缀） |
| `wtt_editor_cleared` | 微头条清空恢复草稿之后 |
| `caption_fill_fail_N` | 第 N 张正文图描述未写入 |
| `wtt_before_comment` | 尝试评论绑定前 |
| `cmt_before` / `cmt_after_fill` / `cmt_after_send` | 前台发评论各阶段 |
| `cmt_fail_*` / `cmt_need_front_login` | 评论失败 / 前台未登录 |

该目录已 gitignore（含 Cookie 的 Chrome 配置也不要提交）。

### 延时运营评论没发出去

常见原因：

1. **仍在审核 / 对不上**：长文标题或微头条正文指纹在作品管理匹配不到 → 结果失败/跳过，稍后再试或手动 `toutiao comment post --url ...`。
2. **前台未登录**：`www.toutiao.com` 与创作者后台是两套登录态 → 在自动化 Chrome 登录前台后再手动评论，或重跑发布（会再等一轮）。
3. **配置关了**：`comment_after_publish = false` 或命令加了 `--no-comment-after`。
4. **文案为空**：未配置 `comment_text_file` / `comment_text`，也未传 `--text`。

看终端 `[延时评论]` 日志，以及结果 JSON 中的 `comment_after` 字段。

### 微头条「多了几张图 / 图文不对」

创作者后台打开「发布微头条」时，常会提示 **「已恢复上次编辑未保存的内容」**，把上一篇未发完的正文和配图带回来。

工具在填写前会自动：

1. 若出现恢复横幅，点击 **「撤销」**
2. 清空编辑区旧正文
3. 删除页面上已有配图缩略图  
然后再写入本包正文并上传本包配图。

相关调试图：`wtt_editor_cleared.png`（清空后）、`wtt_filled.png`（填写后）。若仍异常，用 `--keep-open` 人工核对后再发。

### 长文「未找到确认发布按钮」

页面可能是底栏「发布」，也可能是「预览并发布 → 确认弹层」。工具会优先点「发布」，轮询确认弹层，并自动重试。仍失败时看 `confirm_publish_fail` 截图与终端里的「可见操作文案 / 页面提示」。

### 长文链接没抓到 / 微头条绑定失败

常见原因：仍在「审核中」、列表尚未刷新。可：

```powershell
toutiao long mark ".\文章包" --url "https://www.toutiao.com/item/xxxx/"
toutiao wtt bind ".\文章包" --wtt-url "微头条前台链接"
```

### 登录昵称显示「未读到昵称」

不影响发布；以能否打开发布页、是否跳出登录墙为准。用 `toutiao status` 可再确认。

---

## 百家号注意

- 标题长度大约 **8～40** 字符（以后台规则为准）
- 正文富文本，接口上限约 2 万字
- **封面必须是公网 URL**（例如写在 `cover_urls.txt`）；仅有本地封面时可能只进草稿
- 接口返回 `errno=0` 表示**受理成功**，审核入库是异步的
- 凭证勿提交公开仓库；`app_token` 泄露请立即在后台重置
- 勾选了头条首发时，未满 `first_publish_wait_hours`（默认 72）不要用 `--force` 强行发其它平台

---

## 本地数据与安全

| 路径 | 内容 |
|------|------|
| `.toutiao-data/chrome-profile/` | Chrome 登录态（Cookie），**勿提交** |
| `.toutiao-data/debug/` | 调试截图 |
| `toutiao.config.toml` | 项目配置；写入真实 `app_token` 后勿公开推送 |

`.gitignore` 已忽略 `.toutiao-data/`、`.env` 等。

---

## 命令一览

| 命令 | 作用 |
|------|------|
| `toutiao login` / `status` | 登录 / 查看登录态 |
| `toutiao long draft` | 长文填草稿（不发） |
| `toutiao long publish -y` | 正式发长文；默认可延时运营评论 |
| `toutiao long mark --url` | 补写长文前台链接 |
| `toutiao long show` | 查看 `long_publish` |
| `toutiao wtt draft` | 微头条填草稿（**不发**） |
| `toutiao wtt publish -y` | 正式发微头条；可绑长文；默认可延时运营评论 |
| `toutiao wtt bind` | 仅补「绑定长文」评论，不新发微头条 |
| `toutiao both publish -y` | 先长文后微头条并尝试绑定；整包后再延时运营评论 |
| `toutiao batch publish -y` | 多包定时排队；`--mode both\|long\|wtt`；每包成功后可延时评论 |
| `toutiao comment post` | 手动对已发布作品前台发评论并可置顶 |
| `toutiao comment batch` | 多作品同一评论；`--url-file` / `--sort` |
| `toutiao draft` / `publish` | 兼容旧命令 → `long …` |
| `toutiao mark [--url]` | 写 `publish_status`；有 url 时同步 long_publish |
| `toutiao wait-status` | 是否满配置等待小时数 |
| `toutiao bjh check` / `publish` | 百家号检查 / 发布 |
| `toutiao config show/init/set` | 配置 |

常用开关：

| 参数 | 作用 |
|------|------|
| `-y` / `--yes` | 正式发布确认（draft 不需要） |
| `--keep-open` / `--no-keep-open` | 发完是否保持浏览器 |
| `--no-bind` | 微头条不绑定长文导流评论 |
| `--comment-after` / `--no-comment-after` | 是否在正式发布成功后延时发运营评论 |
| `--comment-after-minutes N` | 延时分钟数（覆盖配置） |
| `--pin` / `--no-pin` | 手动 `comment` 是否尝试置顶 |

---

## 许可

MIT
