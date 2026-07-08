# 🚗 科目一QQ Bot刷题机器人

## 📋 项目简介

这是一个面向科目一刷题场景的 QQ Bot 机器人系统，核心目标很直接：把题库刷题、错题回顾、断点续答、定时抽考这些重复动作，稳定地交给机器人处理，让你只负责点按钮、看反馈、复盘错题。

这个项目是为 Hermes Agent 的工作流设计的，但它并不依赖 Hermes 才能运行。只要你有 **Python 3.11+**、QQ Bot 开放平台账号、可用题库数据，就可以作为一个独立的科目一刷题脚本运行。接入 Hermes 之后，它更适合做成自动化任务、定时任务和消息回传任务，由 Hermes 统一调度、续答和同步记录。

系统采用 QQ Bot 的 **C2C 私聊消息 + 内联按钮** 交互方式，答题过程严格遵循“**发一题，等一题，答完再出下一题**”的串行模式。这样做的好处是交互清晰、反馈明确，也更符合刷题记忆的节奏，不会一次性把 50 题全部塞给用户。

---

## ✨ 功能特性

- 每日自动两场，默认早 7 点、晚 7 点各一场
- 每场 50 题，适合稳定推进刷题节奏
- 串行答题：发一题等一题，答完立刻给反馈
- 支持单选、多选、判断题三种题型
- 多选题使用 Toggle + Submit 交互模式，降低误触
- 断点续答：超时自动保存进度，下次 cron 继续
- 错题自动记录，后续抽考优先抽出
- 图片题支持自动下载、上传并嵌入 QQ 消息
- 完成后自动发送总结报告和错题讲解
- 支持每日最多 2 场，避免重复开场
- 支持地域题库过滤（region filter），减少外地题混入
- 答题记录支持 Git 同步，便于留档和回溯
- 可作为 Hermes Agent 集成任务，也可单独运行

---

## 🏗 系统架构

```text
Cron / Hermes Agent
        |
        v
scripts/driving-quiz.py
        |
        +------------------------------+
        |                              |
        v                              v
button_answer.json                quiz_state.json
        |                              |
        v                              v
QQ Bot Gateway / Adapter ------> QQ Bot API
        |                              |
        v                              v
   内联按钮回调                  QQ 用户（私聊）
        |
        v
User 点击按钮 -> 写入 button_answer.json -> 脚本读取 -> 判题 -> 反馈 -> 下一题

串行流程：
题目 -> 发送 -> 等待 -> 答案 -> 判题 -> 反馈 -> 下一题

状态文件：
- quiz_state.json
- wrong_questions.json
- correct_questions.json
- button_answer.json
```

这个系统的关键不在于“发题”，而在于 **状态驱动**：

1. 当前题目和答题进度保存在 `quiz_state.json`
2. 用户点击按钮后，网关或适配层把结果写入 `button_answer.json`
3. 主脚本轮询或接管这个结果，完成判题
4. 判题结果会同步更新到错题本和正确记录
5. 答完后输出报告，并可触发 Git 同步

这种设计使得脚本可以在超时后退出，不会因为一次中断丢失整场进度。

---

## 🔧 环境准备

1. **QQ Bot 开放平台注册**
   - 前往 QQ 开放平台创建机器人应用
   - 获取 `AppID` 和 `ClientSecret`
   - 配置机器人可发送私聊消息的权限
   - 确保目标用户 OpenID 可用

2. **题库数据获取说明**
   - 准备 `questions.json`
   - 建议使用带题目、选项、正确答案、解析、地域编码的题库数据
   - 题库应至少包含单选、多选、判断题
   - 如果你有地域题库，建议保留 `regionCode` 方便过滤

3. **Python 3.11+ 环境**
   - 项目使用 Python 标准库即可运行
   - 不依赖第三方包，便于部署到 Hermes 环境或普通 Linux 服务器
   - 建议使用独立虚拟环境或 Hermes 运行环境中的 Python

---

## ⚙️ 配置说明

项目提供了 `env.example` 作为环境变量模板。运行前复制为 `.env`，并填入真实值。

### `env.example` 中的变量

| 变量 | 说明 |
|------|------|
| `QQ_APP_ID` | QQ 机器人应用 ID，用于申请 QQ Bot Access Token |
| `QQ_CLIENT_SECRET` | QQ Bot 密钥，用于换取访问令牌 |
| `QQ_USER_OPENID` | 接收消息的用户 OpenID，私聊目标对象 |
| `QUESTIONS_FILE` | 题库文件路径，默认指向 `./data/questions.json` |
| `STATE_FILE` | 答题状态文件，记录当前场次和进度 |
| `WRONG_FILE` | 错题本文件，记录错题和错误次数 |
| `CORRECT_FILE` | 已答对题记录文件，用于去重和统计 |
| `BUTTON_ANSWER_FILE` | 按钮答案 IPC 文件，供脚本和网关传递答案 |
| `QUIZ_COUNT` | 每场抽题数量，默认 50 |
| `POLL_TIMEOUT` | 单题等待超时时间，默认 1800 秒 |

### 配置建议

- `.env` 用于放密钥和本地运行参数
- 题库数据放在 `./data/questions.json`
- 运行状态文件、错题本、正确记录建议和代码分离，避免手工误删
- 如果你是接入 Hermes Agent，建议把 cron、gateway、脚本路径统一纳入同一工作区管理

### 题库字段建议

脚本当前会读取这些常见字段：

- `id`
- `type`：`1` 单选，`2` 多选，`3` 判断
- `question`
- `answer`
- `itemsTitleArray`
- `itemsDescArray`
- `url`
- `coverUrl`
- `difficulty`
- `errorRate`
- `regionCode`
- `answerSkillExplain`
- `remark`

---

## 📦 快速开始

1. 克隆仓库

```bash
git clone https://github.com/wyp1157/driving-quiz-bot.git
cd driving-quiz-bot
```

2. 复制环境变量模板并填写

```bash
cp env.example .env
```

把 `.env` 里的 QQ Bot 凭证、用户 OpenID、路径参数补全。

3. 放入题库文件

```bash
mkdir -p data
# 将 questions.json 放到 ./data/questions.json
```

4. 启动刷题

```bash
python3 scripts/driving-quiz.py quiz 50
```

如果你只是想看今日状态，也可以先执行：

```bash
python3 scripts/driving-quiz.py status
```

---

## 🤖 Hermes Agent 集成

这个项目适合和 Hermes Agent 组合成一个可调度的自动刷题任务。

### 1. Skill 定义

可以把科目一刷题流程抽成一个 Hermes skill，让 Hermes 知道：

- 什么时候创建新一场刷题
- 什么时候续答
- 什么时候查看错题本
- 什么时候触发 Git 同步
- 什么时候调用 QQ Bot 网关适配层

这样做的好处是，后续只要一句“开始今天的科目一刷题”，Hermes 就能直接按既定流程执行。

### 2. Cron Job 设定

建议把刷题任务放到 Hermes cron 里，按每天两次触发：

- 07:00 自动开早场
- 19:00 自动开晚场

cron 的职责不是做题本身，而是负责：

- 触发脚本
- 检查是否已达每日上限
- 发现超时后下次继续续答
- 把完成结果推送到 QQ

### 3. Gateway Adapter

QQ Bot 的按钮交互需要一个网关适配层来接收回调并写入 `button_answer.json`。

适配层要做的事情很简单：

- 接收单选按钮点击
- 维护多选题的 Toggle 状态
- 在点击 Submit 时输出最终答案
- 保证按钮回调不会把中间状态当成最终答案
- 将题号与答案写入文件，供主脚本读取

如果没有这个适配层，按钮点了也无法形成稳定的“答案输入”链路。

---

## 📂 数据文件结构

| File | Purpose |
|------|---------|
| `data/questions.json` | 题库数据源 |
| `data/quiz_state.json` | 当前答题状态、题号、正确数、总题数 |
| `data/wrong_questions.json` | 错题本，包含错误次数与最近错题时间 |
| `data/correct_questions.json` | 已答对题记录，用于统计和去重 |
| `data/button_answer.json` | 按钮回调写入的临时答案文件 |
| `data/wrong_questions.txt` | 错题本导出的纯文本文件 |

### 状态文件说明

- `quiz_state.json` 负责保存“这场刷到哪了”
- `wrong_questions.json` 负责保存“哪些题总是错”
- `correct_questions.json` 负责保存“哪些题已经答对过”
- `button_answer.json` 负责保存“刚刚点了哪个按钮”

---

## 🧠 答题流程详解

### 单选题

单选题的逻辑最简单：

1. QQ Bot 发送一题
2. 用户点击 A / B / C / D 中的一个按钮
3. 网关把最终答案写入 `button_answer.json`
4. 脚本读取后立即判题
5. 如果正确，发送“✅ 正确”反馈
6. 如果错误，发送“❌ 答错了”并附解析
7. 进入下一题

这个过程是即时反馈型的，适合强化记忆。

### 多选题

多选题采用 **Toggle + Submit**：

1. 用户先点 A、C、D 等选项按钮
2. 每次点击只是切换勾选状态，不代表最终提交
3. 用户确认后点击“提交答案”按钮
4. 网关输出最终组合答案，例如 `ACD`
5. 脚本判题并反馈

这个设计的目的是降低误触概率，避免用户手滑把多选题直接提交成半成品答案。

### 判断题

判断题直接提供两个按钮：

- A. 正确
- B. 错误

用户点击后直接进入判题流程，和单选题的处理方式相同，只是题型和按钮标签更简洁。

---

## ⏰ 断点续答机制

断点续答是这个系统最重要的工程特性之一。

### 工作方式

- 每题都有等待超时上限
- 如果用户在超时时间内没有答题，脚本会保存当前进度并退出
- 下次 cron 再触发时，会从 `quiz_state.json` 记录的位置接着答
- 如果按钮答案晚到，只要题号仍匹配当前题目，就可以继续处理

### 跨日支持

系统允许“进行中的答题”跨天继续，不会因为日期变化强制清空进度。这样做是为了避免用户晚上没答完，第二天早上还得从头来。

### 超时处理建议

- 超时不是失败，而是正常保存进度
- 如果网络不稳定或临时离开，这是预期行为
- 下一次 cron 会接续未完成的题目

---

## 📊 错题本机制

错题本不是简单的错误日志，而是下一轮抽考的优先来源。

### 记录规则

当用户答错时，系统会记录：

- 题目 ID
- 题目原文
- 正确答案
- 正确答案文本解释
- 错误次数
- 最近一次答错时间

### 优先抽考

每次新一场刷题时，系统会优先从错题本中抽取题目，保证薄弱点被反复出现。

### 答对后清除

当某道错题后续被答对时，这道题会从错题本中移除。这样错题本只保留真正需要继续巩固的内容。

### 讲解推送

答题完成后，系统会把高频错题和简要讲解推送到 QQ，方便趁热复盘。

---

## 🐛 常见问题排查

### 点了按钮没反应

先检查：

- 主脚本是否还在运行
- `button_answer.json` 是否有有效内容
- 网关是否正确写入了题号和答案
- 是否是旧答案残留，题号和当前题目不一致

### 多选提交被吞

常见原因是：

- Toggle 的中间状态覆盖了 Submit 结果
- 网关没有把 Submit 识别为最终答案
- `button_answer.json` 被旧的 Toggle 状态写回

排查时重点看：

- 是否只在 Submit 时写最终答案
- 是否误把 Toggle 当成答题结果
- 多选答案是否被标准化为无空格、无逗号的字符串

### 误判（选对了判错）

重点检查：

- 多选答案格式是否一致，例如 `A,C` 和 `AC`
- `check_answer()` 是否把空格和逗号都清理掉了
- 题库中的正确答案格式是否统一

### Cron 没触发

建议检查 Hermes cron 列表和最近运行状态：

- 任务是否存在
- 触发时间是否正确
- worker 是否在线
- gateway 是否稳定

### 每日两场限制

系统默认每天最多两场：早场和晚场。

如果当天已经完成两场，脚本会跳过，不再重复抽题。若要手动重置，可执行：

```bash
python3 scripts/driving-quiz.py reset
```

如果要连错题本和正确记录一起清空：

```bash
python3 scripts/driving-quiz.py reset all
```

---

## 📜 命令参考

| 命令 | 说明 |
|------|------|
| `python3 scripts/driving-quiz.py status` | 查看今日答题状态 |
| `python3 scripts/driving-quiz.py quiz [N] [timeout]` | 全自动刷题，默认 N=50 |
| `python3 scripts/driving-quiz.py start [N]` | 兼容入口，内部转发到 `quiz` |
| `python3 scripts/driving-quiz.py answer <答案>` | 调试入口，手工提交答案 |
| `python3 scripts/driving-quiz.py process-answer <题号> <答案>` | 处理单个按钮答案 |
| `python3 scripts/driving-quiz.py reset` | 重置今日答题状态 |
| `python3 scripts/driving-quiz.py reset all` | 清空今日状态、错题本和正确记录 |
| `python3 scripts/driving-quiz.py wrong` | 查看错题本 |
| `python3 scripts/driving-quiz.py correct` | 查看累计答对进度 |
| `python3 scripts/driving-quiz.py bypass` | cron 前置检查使用 |
| `python3 scripts/driving-quiz.py send` | 发送当前题目到 QQ |
| `python3 scripts/driving-quiz.py check-button` | 检查是否有按钮答题结果 |
| `python3 scripts/driving-quiz.py poll [timeout]` | 轮询按钮答案 |

---

## 🔒 安全说明

- 敏感信息全部通过环境变量读取，不要把 QQ Bot 凭证硬编码进代码仓库
- `.env` 属于本地运行配置，不建议提交到 Git
- 题库数据可能涉及第三方版权或平台条款，使用前应确认来源是否合法、授权是否清晰
- 自动同步 Git 时，建议只同步自己允许公开的答题记录和脱敏后的数据
- 如果要给多人使用，建议把用户 OpenID、题库来源和同步策略分开管理

---

## 📄 License

MIT
