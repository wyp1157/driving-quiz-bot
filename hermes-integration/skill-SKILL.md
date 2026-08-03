---
name: driving-exam-coaching
description: 科目一/科目四答题系统 + 错题讲解。涵盖串行答题流程、断点续答、cron调度、数据文件、故障排查，以及标准错题回顾教学
tags:
  - driving-test
  - exam
  - education
  - coaching
---

# 驾考错题讲解技能

> 🔗 **独立开源项目已发布**: https://github.com/wyp1157/driving-quiz-bot
> 完整脚本 + 配置 + 文档 + Hermes 集成指南，MIT 协议免费使用。
> 详见 `references/standalone-open-source-project-20260708.md`。

## ⚡ 当前架构：v4.0 Gateway-Log Bridge → button_answer.json（2026-07-15 实际运行状态）

> **关于 v4.0 Direct-Drive**：`references/direct-drive-migration-20260712.md` 描述的 v4.0（Gateway 侧 `_handle_quiz_button()` 直驱 `process-next`）是**设计文档，未在 Gateway adapter 中实现**。截至 2026-07-14，`_default_interaction_dispatch` 仍然只有 `approve:*` 和 `update_prompt:*` 两个分支，不处理 `quiz:*` 按钮数据。
>
> **v4.0 是 v3.1 的修正版**：v3.1 桥接直接调 `process-next` 处理答案，但 `cmd_quiz`（`quiz` 命令）有自己的轮询循环，它死等 `button_answer.json` 文件。两条路径各走各的，答案处理器冲突：
> - 桥接 v3 调用 `process-next` → 更新 `quiz_state.json` + 发下一题 ✅
> - `cmd_quiz` 不知道，继续轮询 `button_answer.json` → **永远等不到，超时退出** ❌
>
> **修复（v4.0）**：桥接不再调 `process-next`，改为写 `button_answer.json`，让 `cmd_quiz` 自己的轮询循环消费。两条路径合一。

**实际工作流：**\n```\ncron (7:00/19:00)\n  └─ cmd_quiz(50, poll_timeout=1800)\n       │\n       ├── 发第1题 + 按钮（经 QQ Bot API）\n       │     │\n       │     ├─ 用户点按钮 → QQ Bot WebSocket\n       │     │     → Gateway adapter（日志记录, 不处理 quiz:*）\n       │     │     → gateway.log\n       │     │     → quiz-button-gateway-bridge.py（日志监听守护 v4）\n       │     │     → 写入 button_answer.json\n       │     │     → cmd_quiz 轮询（1.5s）读到答案\n       │     │       ├─ 处理答案（判对错、更新状态、记录错题）\n       │     │       ├─ 发送 QQ 反馈（✅正确/❌错误+讲解）\n       │     │       └─ 发送下一题 + 新按钮\n       │     │\n       │     └─ ⏰ 超时(1800s) → 保存进度 → 退出\n       │           下次 cron 或手动 `quiz` 续答\n       │\n       └── ...直到全部答完 → 出报告 + 错题讲解 + GitHub同步\n```

**关键组件：**
| 组件 | 路径 | 说明 |
|------|------|------|
| 答题主脚本 | `~/.hermes/scripts/driving-quiz.py` | `cmd_quiz()` 串行发题+轮询（回退）；`cmd_process_next()` CLI 直驱（主要路径） |
| 按钮桥接 | `~/.hermes/scripts/quiz-button-gateway-bridge.py` | **v4 版**：日志监听守护，写 `button_answer.json` → `cmd_quiz` 轮询消费。避免 v3（直接调 `process-next`）与 `cmd_quiz` 轮询循环的路径冲突 |
| cron推题 | `0 8,19 * * *` | agent模式，cmd_quiz(50, 1800) |
| 状态文件 | `~/.hermes/driving-test/quiz_state.json` | 答题进度 |
| 按钮文件 | `~/.hermes/driving-test/button_answer.json` | ⚠️ 注意路径！在 `driving-test/` 下，**不是** `scripts/driving-quiz/` |
| 错题文件 | `~/.hermes/driving-test/wrong.json` | 错题本 |
| 正确文件 | `~/.hermes/driving-test/correct.json` | 已答对 |
| 独立累计统计 | `~/.hermes/driving-test/quiz_stats.json` | `lifetime_answered_total`：历史累计有效作答次数，独立于正确题集合和当前轮次 |
| 旧累计文件 | `~/.hermes/driving-test/correct_questions_lifetime.json` | 仅兼容迁移，不再作为主统计源 |
| 日志文件 | `~/.hermes/logs/gateway.log` | 桥接进程从中提取 button_data |

### 桥接进化史

| 版本 | 日期 | 策略 | 问题 |
|------|------|------|------|
| v1 | 2026-07-14 | 写 `button_answer.json` → cmd_quiz 轮询 | **竞态**：多个按钮连点（Q1→A 刚写完被 Q2→A 覆盖），脚本读到题号不匹配直接删文件，答案丢失 |
| v2 | 2026-07-14 | 写文件 + CLI `process-answer` 双路回退 | CLI 成功时带 `process-answer`（不自动发下一题），需额外 `cmd_send()` |
| v3 ⛔ | 2026-07-14 | **纯 CLI `process-next`** | **路径冲突（2026-07-15 发现）**：桥接调 `process-next` 推进了 `quiz_state.json` 并发下一题，但 `cmd_quiz` 轮询循环不知道，还在死等 `button_answer.json`，最终超时退出。表现为"题发出去了但点了没反应" |
| v4 ✅ | 2026-07-15 | 写 `button_answer.json` → cmd_quiz 轮询（回归 v1 思路，但桥接没有竞态） | 与 `cmd_quiz` 使用同一条路径，彻底消除双线冲突 |
| v5 ✅ | 2026-07-15 | 写 `button_answer.json` → cmd_quiz 轮询 + **支持多选 toggle+submit 模式** | 匹配三种按钮格式。⚠️ **v5.0 三个 bug：①同题同答去重跳过（§1️⃣3️⃣）；②ButtonState 只存最后 toggle（§1️⃣4️⃣）；③write_answer 非原子写入**。2026-07-15~16 逐一修复 → v5.1 ✅ |
| v6 ✅ | 2026-07-16 | **直调 `process-answer`，彻底废弃写文件模式** | v5 间歇性出现桥接写入文件但 cmd_quiz 吃不到的竞态。v6 改为 subprocess 直调 `process-answer`，桥接不再写 `button_answer.json`。启动时回扫最近 120 秒 toggle 事件（`scan_recent_toggles`）防重启丢状态。添加 `quiz.lock` 进程锁。彻底消除文件竞态 + 多进程冲突。 |

**v5 新增：多选 toggle+submit 拦截模式**

QQ Bot 将多选（type 2）题型按钮渲染为 toggle 模式：
- `quiz:toggle_1:A` → 用户点选项 A 时触发，表示"切换 A 的选中状态"
- `quiz:submit_1` → 用户确认提交时触发

**桥接 v5 策略：**
1. 不将 toggle 事件写入 `button_answer.json`（`mode=toggle` 会被 `cmd_quiz` 拒绝）
2. 在桥接内存中维护 `{q_index: latest_answer}` 映射
3. 收到 `submit_N` 时，pop 出该题最新 toggle 的选项，写入 `button_answer.json`
4. 直接单选（`quiz:1:A`）保持立即写入

```python
# 多选 toggle+submit 处理核心逻辑（桥接 v5.1）
# ⚠️ v5.0 bug: set_toggle 用单字母覆盖，只存最后一个选项
# 修复：改为 Set 存储，支持多选累积
# 详见 references/quiz-multichoice-order-toggle-bug-20260715.md
TOGGLE_PATTERN = re.compile(
    r"button_data='quiz:toggle_(?P<q_index>\\d+):(?P<answer>[A-D])'"
)
SUBMIT_PATTERN = re.compile(
    r"button_data='quiz:submit_(?P<q_index>\\d+)'"
)
button_state = {}  # q_index -> set of selected letters

# toggle: 切换选项状态（已有则移除，没有则添加）
if q_index not in button_state:
    button_state[q_index] = set()
s = button_state[q_index]
if answer in s:
    s.discard(answer)
else:
    s.add(answer)

# submit: 写入累积的所有已选项（排序后）
final_set = button_state.pop(q_index, None)
if final_set and len(final_set) > 0:
    final_answer = ",".join(sorted(final_set))
    write_answer(q_index, final_answer)
```

另外要注意：`cmd_quiz` 发送按钮时，不同题型用不同按钮格式：
- **判断题（type 3）** → 直接单选 `quiz:N:A` / `quiz:N:B`
- **单选题（type 1）** → 直接单选 `quiz:N:A` ~ `quiz:N:D`
- **多选题（type 2）** → toggle+submit 模式 `quiz:toggle_N:A` ~ `quiz:toggle_N:D` + `quiz:submit_N`

排查时先看当前题号在 `quiz_state.json` 中的 `qtype` 字段，就知道搜哪种按钮格式了。

**v4 vs v1 区别**：v1 的竞态是因为多个按钮连点时后一次覆盖前一次写入，且桥接和 `cmd_quiz` 同时操作文件。v4 相比 v1 在桥接侧加了去重（同题同答不重复写），且 `cmd_quiz` 轮询到后立即删除文件，单消费者模式天然不存在竞态。**竞态要么是多个生产者，要么是生产者和消费者同时写——v4 将多个生产者合并成一个线程安全的队列（归功于 Gateway 日志的 FIFO 特性），cmd_quiz 是唯一的消费者。**

**v4 核心设计原则：桥接和 `cmd_quiz` 必须用同一条路径。**

v3 的 `process-next` 调用相当于在 `cmd_quiz` 的旁边另开一条处理线——它更新了 `quiz_state.json` 并发下一题，但 `cmd_quiz` 不知道，还在轮询 `button_answer.json`。结果是两条线各推进各的，最终 `cmd_quiz` 永远等不到文件，超时退出。

回到写 `button_answer.json` 的方案（v4）之所以正确，是因为：
1. **单一消费者**：只有 `cmd_quiz` 轮询并消费（消费后立即删除文件）
2. **去重生产者**：桥接 v4 有去重逻辑（同题同答不重复写），`button_answer.json` 始终只保存"下一个待处理的答案"
3. **FIFO 天然有序**：Gateway 日志按接收顺序写入，桥接顺序处理，写文件（覆盖） = 取最后一条。而最后一条恰好是最新按钮点击，与用户意图一致

所以 v4 看似回到了 v1 的写文件方法，但去重逻辑消除了 v1 的竞态缺陷，而单消费者模式保证了文件永远不会被两个进程同时读写。

### Gateway 日志尾随模式（可复用的技术）

```python
# 核心思想：Gateway 接收并记录了 QQ Bot 的交互事件，
# 但只处理了 approve:* 和 update_prompt:* 两种按钮。
# 自定义按钮类型（如 quiz:*）的交互事件通过日志泄露出来，
# 用 tail -F 监听日志来捕获并处理。
#
# ⚠️ inode 监控（2026-07-21）：必须检测日志轮转。
# gateway.log 被 logrotate 轮转后（gateway.log→gateway.log.1），
# 已打开的 fd 仍指向旧文件 inode，新事件不可见。
# 每次迭代比较 os.stat(path).st_ino，变化则重开文件。

QUIZ_PATTERN = re.compile(
    r"button_data='quiz:(?P<q_index>\d+):(?P<answer>[A-D])'"
)

def follow_log(path):
    """tail -F 风格日志跟随器，自动检测日志轮转"""
    import stat as _stat_mod
    while not os.path.exists(path):
        time.sleep(1)
    last_inode = os.stat(path).st_ino
    with open(path, "r", encoding="utf-8", errors="replace") as f:
        f.seek(0, 2)
        while True:
            # 检测日志轮转：比较当前 inode
            try:
                cur_inode = os.stat(path).st_ino
            except OSError:
                cur_inode = last_inode
            if cur_inode != last_inode:
                # 日志被轮转了，重开文件跳到末尾
                last_inode = cur_inode
                f.close()
                f = open(path, "r", encoding="utf-8", errors="replace")
                f.seek(0, 2)
                continue
            line = f.readline()
            if line:
                yield line
            else:
                time.sleep(POLL_INTERVAL)
```

这个模式适用于任何需要拦截 Gateway 未处理的按钮类型的场景。**inode 监控是必须的**——任何日志尾随模式都可能遇到 logrotate 轮转，不加 inode 检测的 follow_log 是脆弱实现。

## 2026-07-26 重复推题修复：发送职责 + 跨进程幂等

本次实战确认：仅有 `quiz.lock` 不能防止重复推题。`quiz.lock` 只限制多个 `quiz` 主进程，不能限制主进程与 bridge 启动的 `process-next` 子进程之间的并发发送。

**必须遵守的实现规则：**

1. `process-answer` 只负责校验答案、记录结果、推进 `current_index`；不得在函数内部调用 `cmd_send()`。
2. `process-next` 作为 bridge 的入口，处理完答案后只保留一个“发送下一题”的调用。
3. `_run_quiz()` 主循环发送题目必须统一调用带锁的 `cmd_send()`，不得直接调用底层 `_send_qq_c2c_message(text, keyboard)`。
4. `cmd_send()` 必须在同一个跨进程锁临界区内完成：读取状态 → 检查 `last_announced_index` → 发送题目/配图 → 写回 `last_announced_index`。普通的“先检查、后发送、再写回”没有幂等保证。
5. 答案处理也要使用独立跨进程锁，防止 QQ 重试/快速连点同时推进同一题。题号校验必须在锁内完成。
6. 主循环发现 `last_announced_index == current_index` 时，连配图也跳过，避免文字和图片分别走重复路径。
7. 重启/修复前先停止正在运行的 `quiz` 进程，修复后再启动；不要在旧主循环存活时直接重新推送。

8. `process-next` 不能仅凭 `status == in_progress` 就发题：重复回调或过期按钮可能被 `process-answer` 拒绝，但外层随后仍会看到答题进行中并错误发送当前题。`process-answer`/其内部函数必须返回“是否实际推进”的结果（或前后 `current_index` 快照），只有 `advanced == true` 时才允许 `cmd_send()`；如果发现题号不匹配/重复回调，应立即返回且不发任何消息。

 `python3 -m py_compile` 通过；运行进程列表中最多一个 `driving-quiz.py quiz` 和一个 bridge；重复 `quiz:N:A` 回调只能推进一次，下一题只能产生一次题目消息；检查日志时同时核对 gateway 回调次数、bridge 输出、主进程输出和 `quiz_state.json` 的 `current_index/last_announced_index`。

**重要架构提醒：** bridge 直驱 `process-next` 与 `cmd_quiz` 轮询主循环共存仍有复杂状态同步风险。长期方案应选择单一模式：要么 bridge 投递答案、`cmd_quiz` 唯一发送；要么 bridge 直驱、Cron 不再启动会发送题目的轮询主循环。跨进程锁是必要防线，但不是替代单一架构的理由。

详见 `references/duplicate-push-rule-audit-20260726.md`。

## 2026-07-28 桥接可靠性红线：禁止历史按钮回放导致自动连答

本次事故确认了一个高危组合：桥接重启时扫描 `gateway.log` 最近窗口，会把旧 `button_data` 当成新点击，导致用户未回答的 Q20 之后连续被处理并推送。**启动/重启绝不能回放单选按钮，也不能恢复没有 session ID 的旧 toggle 状态。**实时跟踪必须从当前日志文件末尾开始（`f.seek(0, os.SEEK_END)`）；注意 `f.seek(2)` 不是 SEEK_END，而是从绝对字节偏移 2 开始，仍会读历史日志。

当前 v6 直驱架构的强制校验：
- `handle_direct`、`handle_toggle`、`handle_submit` 在调用处理器前读取共享 state；仅接受 `status=in_progress` 且 `question_index == current_index + 1`，旧题、未来题、已结束场次一律丢弃。
- bridge 只负责消费实时新事件；`process-next` 只有在答案实际推进 `current_index` 后才允许发下一题，重复/过期回调不得发任何消息。
- `toggle_state.json` 不跨 session 恢复；新 session 或 bridge 重启后多选必须重新勾选，宁可提示重试也不能混入旧选项。
- 日志跟随器必须处理 inode 轮转和 copytruncate 截断；PID 存活不等于链路健康，需用 heartbeat + `current_index` + bridge 日志联合验证。
- 重启前先停止 quiz 主进程和 bridge，确认旧进程退出；重启脚本必须精确匹配真实 Python 进程，不能用宽泛 `pgrep -f` 误杀自身。

故障证据链必须按顺序保存：网关收到的原始按钮时间 → bridge 是否消费 → `process-next` 输出 → `quiz_state.json` 的前后 `current_index/total_asked` → 实际 QQ 下一题发送。只看到题号变化不能证明用户回答过；若发生自动推进，立即停止本场并标记状态不可信，不要继续让用户答。

详见 `references/bridge-historical-replay-auto-advance-20260728.md`。

## 触发条件
- 用户说「错题讲解」、「讲错题」、「讲解」等关键词
- 用户刚完成每日刷题

## 多选题反选规则（2026-08-03）
- 多选选项支持“点击选中、再次点击取消”，提交前可以随时修改。
- 选项按钮的 `visited_label` 必须与原 `label` 相同，不能用“✅ 已访问”标签；部分 QQ 客户端会因此不再触发第二次回调。
- 后端通过 toggle 状态集维护选项，点击提交后才判题。

## 执行流程

### 1. 获取数据
先查当日答题状态和错题：
```
python3 ~/.hermes/scripts/driving-quiz.py status
python3 ~/.hermes/scripts/driving-quiz.py wrong
```

> ⚠️ **`quiz_state.json` 可靠性警示**：该文件是答题进度的辅助参考，但**曾被手工改写或结构精简过**，不能直接作为本场最终错题清单。历史状态文件可能混入旧题或丢失字段。判定错题务必以**进程输出日志**（`✅ 正确` / `❌ 错误` 标记）为准，或从 `wrong.json` / `correct.json` 读取，不要单独依赖 `quiz_state.json` 的 `isCorrect` 字段做最终判断。

### 2. 分类整理
将错题归入以下类型大类（每类一组）：
- 🚦 信号灯 & 标志类
- 🅿️ 仪表盘 & 灯光
- 🚗 通行规则（左让右等）
- 🧑‍⚖️ 记分 & 处罚
- 🚸 人行横道 / 行人
- ⛰ 特殊路况（山区/高速/大雾）
- 🚗 事故处理
- 👁 身体条件标准
- 📊 数字类（记分梯度/罚款/时速）

### 3. 单题讲解格式
每道题按照 `### N）题型/题名` 格式：

```
### N）简短题目标题
**❌ 你选：xxx → ✅ 正确答案：yyy**
> 题目原文

讲解内容 + 口诀/记忆法
```

**核心要素**：
- 指出现有错误（❌ 你选：xxx）
- 给出正确答案（✅ 正确答案：yyy）
- 引用题目原文（> 引用）
- 提供 **口诀/记忆法**（加粗 + 引号）
- 关键对比用 **表格** 呈现

### 3a. 单题深入分析（用户指定题号时）

当用户说"仔细分析第N题"、"第X题什么意思"等，对单题做 option-by-option 分析：

**如何找到第N题：**
- `quiz_state.json` 的 `questions` 数组是 0-indexed，第N题 = `questions[N-1]`
- 用 `grep -n '"question":' quiz_state.json` 列出所有题目+行号，数到第N个
- 确认选项：`itemsDescArray` 存文字，`itemsTitleArray` 存 A/B/C/D 标签

**分析格式：**

```
### N）简短题目标题
**选项分析：**
| 选项 | 内容 | 分析 |
|:----:|------|------|
| ❌ A | ... | 为什么错 |
| ✅ B | ... | 为什么对 |
| ❌ C | ... | 为什么错 |
| ❌ D | ... | 为什么错 |

**解析：** 正确答案解释 + 场景化应用

**混淆点：** 列出易混淆的选项，逐个说明为什么会被误解

**记忆技巧：** 口诀/类比/联想（加粗引号）
```

**注意：** `quiz_state.json` 不存储用户的选中答案（没有 `userAnswer` 字段），所以只能基于选项内容做分析。如果用户想确认自己选了什么，需要从 gateway 日志或 QQ 对话记录回溯。

### 4. 总结表格
末尾必含**今日错题类型分布**表格，格式：

```
| 薄弱类型 | 题数 | 说明 |
|---------|:---:|------|
```
按类型汇总，给针对性建议。

### 5. 结尾鼓励
末尾一句鼓励语，如「明天争取清零错题💪」

### 6️⃣ 错题讲解时误用 `selectedFlag` 判对错（2026-07-11 踩坑）

**现象：** 做错题讲解时，用 `questions[].selectedFlag == true` 来筛选错题，结果列出的题中有大量用户实际答对的题。

**根因：** `selectedFlag` 是 API 返回的题目元数据字段，含义是「被标记为精选/易错题」，**不是用户答对/答错的标志**！需要判对错必须看两个来源：
1. **进程输出日志**：每题的 `✅ 正确` / `❌ 错误` 标记
2. **`quiz_state.json` 中的 `isCorrect` 字段**（如果脚本写入的话）

**正确做法：**
```bash
# 方法1：看答题时进程的输出日志（最可靠）
grep -E "✅|❌" <日志输出>

# 方法2：从 quiz_state.json 筛选有 userAnswer 且 isCorrect==false 的题
python3 -c "
import json; s=json.load(open('~/.hermes/driving-test/quiz_state.json'))
wrong = [q for q in s['questions'] if q.get('userAnswer') and not q.get('isCorrect')]
# 注意：isCorrect 可能不存在，应优先用日志
"
```

**教训：不要假设字段名的含义。`selectedFlag` → 以为是"被选中的标志=答错了"，实际是"精选题目"。**


## 常见记忆口诀库

| 场景 | 口诀 |
|------|------|
| 记分阶梯 | 假一吊二撤三醉五逃终生 |
| 超载记分 | 三六十二，阶梯跑；五十一百一刀切 |
| 灯光变化 | 近变远→坡底，远变近→坡顶/弯道 |
| 会车灯光 | 150**米外**切近光 |
| 左右变道 | **左让右** |
| 黄灯区分 | 黄灯亮了等一等，黄闪确认再通过 |
| 大雾事故 | 开双闪、人撤离、设警告、即报警 |
| 扣证扣车 | 扣**人证**（驾照），不扣**车证**（行驶证） |
| 人行横道 | 不管有没有人都要减速 |
| 视力标准 | C1=4.9，AB=5.0 |
| C1/C2/C3视力 | 4.9 |

## 陷阱高频区（重点复习）
- 记分数字混淆（3分vs6分vs12分）
- 黄灯**闪烁** vs 黄灯**亮**
- 禁止左转=禁止掉头（除非另有标志）
- 代扣分牟利 = 12分
- 学法减分上限 = 6分

## 🚀 执行模式：background 必选（牛哥铁律）

**规则：** 通过 Hermes terminal 执行 `driving-quiz.py quiz` 时，**必须**使用 `background=true + notify_on_complete=true`，**禁止**使用 foreground + timeout：

```bash
# ✅ 正确
terminal(command="python3 ~/.hermes/scripts/driving-quiz.py quiz 50 3600", background=true, notify_on_complete=true)

# ❌ 错误（脚本可能跑很久，不能前台占用会话）
terminal(command="python3 ~/.hermes/scripts/driving-quiz.py quiz 50 3600", timeout=600)
```

**原因：**
- `driving-quiz.py` 是串行模式（发一题等一题），每道题超时可达 3600 秒
- frontground + timeout 上限 600s，不够一题的超时等待
- 后台跑通过 `process(action='poll')` 或 `notify_on_complete` 获取结果

**Cron 语境下特别说明：** Cron job 没有用户在场交互，脚本通过 QQ Bot 发题+按钮，用户在 QQ 上答题。Hermes cron session 有约30分钟生命周期 → 脚本可能被 SIGTERM（参见 §1️⃣6️⃣），但 `quiz_state.json` 断点续答机制保证下次 cron 接着中断位置继续。

## ⚠️ Quiz系统架构与故障排查

### 当前架构（v3.0 — 串行轮询+断点续答，2026-07-08 上线 — ⚠️ 按钮路径已废弃，见 v4.0）

**发一题→等回答→出讲解→下一题**，脚本自己等，不等了就保存进度退出：

\`\`\`
cron (7:00/19:00)
  └─ cmd_quiz(50, poll_timeout=1800)
       │
       ├── 发第1题 + 按钮 → 等待回答（最多1800秒=30分钟）
       │     ├─ 收到回答 → 判对错 → QQ反馈 → 继续下一题
       │     └─ 超时     → 保存进度 → 退出（下次cron续答）
       ├── 发第2题 + 按钮 → 等待回答...
       │
       └── ...直到全部答完 → 出报告 + 错题讲解 + GitHub同步
\`\`\`

**核心设计**：
- **串行**：每次只发1题，等你答完给了反馈才发下一题
- **断点续答**：超时退出不丢失进度，下次 cron（7:00/19:00）接着中断位置继续
- **冷启动续答**：每次启动时先检查 `button_answer.json` 是否有待处理的答案（用户在上次脚本退出后点的按钮），有则先处理再继续发题
- 每题最多等 **1800秒（30分钟）**，1.5秒轮询一次 `button_answer.json`
- 答完50题（或全部答完）→ 出总结报告 + 推送错题讲解 → 同步GitHub

**状态流转**：
```
空 → 新选题 → status=in_progress → 逐题发送+等待
                                        ├─ 收到回答 → 推进 current_index → 下一题
                                        └─ 超时 → 保存 state → 退出
全部答完 → status=completed → session_count_today+1 → 报告+讲解+同步

下次 cron 进入时的状态流转（v3.1，2026-07-08 起）：
```
state = load_state()

if status==completed AND today==today:
    if session_count_today >= 2:  → 跳过（每日两场已满）
    else:                         → 允许再开一场（从旧 state 继承 session_count_today）

if status==in_progress AND today==today:
    → 续答

else:
    → 新选题（session_count_today=0）
```
**session_count_today 字段**：每日场次计数器，在 state 初始化时从旧 state 继承，答完一场自动 +1。默认上限 2 场/天（早 7:00 + 晚 19:00），由 cron 调度保证。

**相关文件**：
| 组件 | 路径 | 说明 |
|------|------|------|
| 脚本入口 | `~/.hermes/scripts/driving-quiz.py` | `cmd_quiz()` 全部逻辑 |
| cron推题 | job_id=`114af54bf5ec`，schedule=`0 8,19 * * *` | agent模式 |
| 状态文件 | `~/.hermes/driving-test/quiz_state.json` | `{today, status, questions[], current_index, correct_count, total_asked, session_count_today}` |
| 按钮文件 | `~/.hermes/driving-test/button_answer.json` | ⚠️ 实际路径在 driving-test/ 下，不是 scripts/driving-quiz/ |
| 错题文件 | `~/.hermes/driving-test/wrong.json` | 错题本 |
| 正确文件 | `~/.hermes/driving-test/correct.json` | 已答对 |
| 错题导出 | `~/.hermes/driving-test/wrong_questions.txt` | cmd_wrong()导出 |

## 图片题发图可靠性（2026-08-02 补充）

图片题不能只看题目数据里存在 `url` 就认为图片已送达。必须把“题目有图”“图片下载成功”“QQ 上传成功”“用户实际收到图片”分成四个检查点：

1. 读取当前场次 `quiz_state.json` 中对应题目的 `url`，不要凭题目文字猜图片地址。
2. 发送后核对进程日志是否同时出现 `[Image] 检测到配图`、`[Upload OK] file_info=...`、`[Image] ✅ 图片已发到QQ`；只有看到最后一项才可声称已发图。
3. 若 URL 是旧题库的 `http://` 地址，优先尝试同地址 `https://`、去掉重复斜杠、或从 `questions.json`/题目 ID 查找备用 URL；下载失败时不能静默继续发“只有题目”的消息，应在 QQ 明确提示“图片加载失败”。
4. 发图失败后不要擅自推进题号或重置答题状态。若题目已经判完，补图应作为独立消息处理；若题目尚未作答，补发图片和原题按钮时必须先核对 `current_index`、`last_announced_index`，防止重复推题。
5. 视觉工具能成功读取图片，只能证明图片 URL 可被该工具访问，不等于 QQ Bot 的下载/上传链路成功；两条链路必须分别验证。

本次案例：第9题 `url` 指向旧题库静态地址，题目数据确实有图，但 QQ 侧没有看到图片。后续排查应保留原始 URL、尝试规范化 URL，并检查上传日志，而不是直接断言唯一根因。

### 常见故障排查

#### 1️⃣ 点了按钮后没反馈

**原因A：脚本超时退出或进程无声死亡（最常见）**
用户点按钮时，`cmd_quiz()` 可能已经退出。两种可能：
- **超时退出**：等待回答超过 `poll_timeout`（默认1800秒=30分钟），属于预期行为。
- **进程无声死亡**：启动不久后进程消失（`process list` 为空），用户看到题目但点按钮无响应。

判断方法：
```bash
# 看是否有 running quiz 进程
ps aux | grep driving-quiz
# 或用 Hermes 的 process list 看后台进程
```

如果是进程死亡，用 `background=true + notify_on_complete=true` 重启：
- 脚本保存了进度 → 下次 cron 进来先检查 `button_answer.json` → 处理答案 → 继续
- 如果不想等下一场 cron（7:00/19:00），可以手动：
```bash
cd ~/.hermes/scripts && python3 driving-quiz.py quiz 50
```

**原因B：按钮回调格式不匹配（2026-07-08 修复）**

`quiz:submit_5` 这种2段回调（只有 `quiz:` 和 `submit_5`）会被 `len(parts) < 3` 的旧检查静默丢弃。网关 `_handle_quiz_button` 必须先识别 `quiz:` 前缀，再分别处理 submit/toggle 和单题。

**检查：**
```bash
grep "Quiz submit\|Quiz answer\|Quiz toggle" ~/../logs/gateway.log | tail -20
```
如果能看到 `Quiz submit q5:` 的日志，说明回调链路正常。如果没有 → 检查 `_handle_quiz_button` 中的 parts 解析逻辑。

**原因C：多选 Submit/Toggle 竞态**
用户点 Submit 提交多选答案后，网关先写入 `button_answer.json` 的 `mode=submit`。但如果用户在 Submit 后又无意间点了一个 Toggle（或之前排队的 Toggle 回调晚到），Toggle 逻辑会覆盖文件中的 `mode=submit` 为 `mode=toggle`，脚本侧在 `_check_button_answer_file()` 中看到 `mode==toggle` 直接 `return None`，表现为"提交了没反应"。

**已修复（adapter.py）：** Toggle 处理时检查该题是否已有 submit 记录，有则忽略后续 Toggle。

**原因D：多选答案字符串缺少逗号清洗（2026-07-08 修复）**

`check_answer(q, user_answer)` 函数在比较答案时只去掉了空格，但没去掉逗号：
```python
# 错误（2026-07-08 前）
correct = q["answer"].upper().replace(" ", "")   # "A,C" → "A,C"（逗号还在）
user = user_answer.upper().replace(" ", "")        # "AC"（网关已排序）

# 比较结果："A,C" != "AC" → False ❌ 误判为错！
```

**影响范围：所有多选题都会误判。** 用户选对了也被记入错题本。

**已修复：** `check_answer` 加入 `.replace(",", "")` 让 "A,C" → "AC" 正确匹配。

**排查方法：** 如果用户反馈某多选题「明明选对了却判错」，检查 `wrong_questions.json` 中该题的 `answer` 字段是否包含逗号，以及 `check_answer` 函数是否做了逗号清洗。
```bash
# 检查按钮文件内容
cat ~/.hermes/scripts/driving-quiz/button_answer.json
# 期望: {"question_index": N, "answer": "...", "mode": "submit"}
```
如果 `question_index` 和当前 `current_index` 不匹配 → 下一个cron启动时会自动丢弃不和当前题号匹配的旧答案。

**原因E：多选 toggle 状态丢失，submit 返回 empty（2026-07-09/10 两次确认）**

网关的 `_handle_quiz_button` 用 `self._quiz_toggle_state`（内存 dict）跟踪多选的勾选状态。Submit 时从中 pop 出已选项，排序后写入 `button_answer.json`。

**现象：** 用户正常 toggle 了选项（日志 `toggle_30:A`, `toggle_30:B`, `toggle_30:D`），但 submit 时 `Quiz submit q30: (empty)`——toggle 集为空。

**可能根因：** `_quiz_toggle_state` 的 key = `{operator}:q{q_num}`，不匹配可能是 gateway 实例重建、operator id 不一致、或 QQ Bot 异步 callback 的偶发竞争。

**排查：**
```bash
grep "Quiz submit\|Quiz toggle\|Quiz answer" ~/.hermes/logs/gateway.log | grep "q30\|q31"
```
对比 toggle 和 submit 的 operator_openid 是否一致。

**手动恢复（按推荐优先级）：**

**方法1：`process-answer` CLI（首选，最简单）**

```bash
python3 ~/.hermes/scripts/driving-quiz.py process-answer <题号> <答案>
# 题号 = 当前题目编号（1-based，即网关日志中的 q 编号）
# 答案 = 多选去掉逗号和空格（"A,B,D" → "ABD"）
# 例：python3 ~/.hermes/scripts/driving-quiz.py process-answer 18 ABC
```

命令会直接校验答案、更新 `quiz_state.json`、推进 `current_index`、记录错题/正确题，一行搞定。然后重启脚本即可续答。

> ⚠️ **千万不要用 `answer` 子命令（2026-07-12 发现）**：`driving-quiz.py answer <q_num> <answer>` 会**忽略 q_num 参数**，永远处理 `quiz_state.json` 的 `current_index` 指向的那道题。`answer` 是给 gateway adapter 调用的旧接口，`q_num` 只用于日志标记。如果你手误跑了 `python3 driving-quiz.py answer 18 ABC` 而 `current_index=15`，它会用 ABC 去判 Q16，把状态搞得更乱。**恢复只能用 `process-answer`，不要用 `answer`。**

**方法2：手动补写 `button_answer.json`（万能自救）：**

当脚本卡在某题不动、gateway 日志确认 submit 已到但 (empty) 时：

1. 找正确答案 — 从 `quiz_state.json` 的 `questions` 数组中找到该题的 `answer` 字段
2. 写 `button_answer.json`：
   ```bash
   cat > ~/.hermes/scripts/driving-quiz/button_answer.json << 'EOF'
   {
     "question_index": 30,
     "answer": "ABD",
     "mode": "submit",
     "timestamp": 1783565176
   }
   EOF
   ```
   - `question_index` = `current_index + 1`（**1-indexed，不是0-based！**）
   - `answer` = 多选去掉逗号和空格（"A,B,C" → "ABC"）
   - `mode` 必须是 `"submit"`（脚本拒绝 `"toggle"`）
   - **路径必须是 `~/.hermes/driving-test/button_answer.json`**（不是 `~/.hermes/scripts/driving-quiz/`！脚本的 `BUTTON_ANSWER_FILE` 定义在 `driving-test/` 下）
3. 重启脚本：`python3 ~/.hermes/scripts/driving-quiz.py quiz 50 1800`
4. 观察输出应有 `[Qxx] ✅ 正确（来自待处理答案）`

> 不要手动改 `current_index` 来"跳过"题目——会破坏错题本和总题数统计。

**Gateway 侧改进（2026-07-10）：** Toggle 跟踪日志从 `logger.debug` 升到 `logger.info`（`adapter.py:~1254`），下次复现时 gateway 日志会直接显示每次 toggle 后的已选集合，便于判断是 toggle 没写入还是 submit 时 key 不匹配。详见 `references/quiz-toggle-state-loss-20260709.md`。

#### 2️⃣ 发题跑完但没收到任何题目

检查 QQ 消息记录。如果当天已经答过且 `status=completed`，脚本会按 `session_count_today` 判断：
- `session_count_today >= 2` → 跳过（每日两场已满）
- `session_count_today < 2` → 允许再开一场

如果想强制重开：
```bash
cd ~/.hermes/scripts && python3 driving-quiz.py reset
```

#### 3️⃣ Cron worker 未处理会话（cron session 创建但无 assistant 响应）

**现象（2026-07-08 实战）：** cron session 在数据库里创建了（有 user message），但没有 assistant 响应——agent 根本没跑完脚本。

**根因：** Hermes 后台 worker 在处理 cron 任务时可能因 gateway 不稳定、worker 重启、或会话队列积压而跳过处理。这不是脚本问题，是 cron 调度框架的 worker 可用性问题。

**判断方法：**
```bash
hermes cron list | grep 不定期抽查
# 检查 last_run_at 和 next_run_at 是否对应预期时间
# 如果 last_run_at 没更新但 cron 本该在这时间触发 → worker 没处理
```

**补救：** 手动运行一次即可：
```bash
cd ~/.hermes/scripts && python3 driving-quiz.py quiz 50
```

**预防：** 确保 gateway 稳定（见 self-healing skill 的看门狗机制），worker 会自动恢复。

#### 3️⃣ 间隔几小时/第二天再点按钮

支持跨日续答。`load_state()` 保留 `in_progress` 状态不重置。
但注意：`button_answer.json` 中的答案题号必须匹配当前 `current_index+1` 才会被处理。

#### 4️⃣ resume 脚本超时跑过题号，后续按钮答案被静默丢弃（2026-07-12 发现）

**现象：** resume 脚本（`driving-quiz-resume.py`）逐题 900s 超时轮询 `button_answer.json`。用户离开一段时间后回来点按钮，gateway 日志确认收到了 `quiz:N:LETTER` 并写入了文件，但脚本没有任何反应——答案被静默丢弃。

**根因：** resume 脚本的 `check_button_answer(expected_q_index)` 按 `question_index` 匹配当前题目。当 Q2-Q12 连续超时后 `current_index` 已推进到 13，用户此时点的 Q2 答案（`question_index=2`）与 `expected_q_index=13` 不匹配 → `os.remove(BUTTON_ANSWER_FILE)` 直接删除 → `return None`。用户的答案被当作"旧数据"清掉了。

**核心设计缺陷：** 超时轮询 + 异步按钮答案 = 用户答案到达时题号早已不匹配。resume 模型不适合 QQ 异步按钮场景（用户可能随时点任意历史消息中的按钮）。

**判断方法：**
```bash
# 网关日志确认收到了按钮点击
grep "Quiz answer" ~/../logs/gateway.log | tail -10
# resume 日志确认超时跳过
grep "超时" <resume 输出>
# 时间线对比：网关收到答案的时间 vs resume 当前题号的时间
```

**应对：** resume 模式（v2.0 异步）已废弃，v3.0 采用 `cmd_quiz` 内联轮询（1800s/题）。如果用户长时间离开导致超时，下次 cron 进入时会冷启动续答——先检查 `button_answer.json` 是否有该题的待处理答案。

v2.0（已废弃）采用了"异步解耦"架构：一次全发50题+看门狗处理答案。用户反馈体验差、按钮混乱。v3.0已回归串行模式。v4.0已彻底废弃轮询，改为 gateway 直驱。参见 `references/quiz-serial-mode-revert-20260708.md`。

#### 5️⃣ 排查问题先看当前 state 日期，别翻历史日志（2026-07-12 踩坑）

**现象：** 用户说「17题回答了后就没有了」，我翻了一堆 7月11日的历史日志，结论全是错的。用户怒：「我需要的是7月11日22点52分的，不是你随便找一个给我」。实际上 `quiz_state.json` 的 `"today": "2026-07-12"` 明确写了是当天的问题。

**根因：** 我在发现用户提到了「7月11日22点52分」后，就盲目去搜那个时间点的 gateway 日志和会话历史，完全忽略了 **先看一眼 `quiz_state.json` 的第2行 `today` 字段**。

**正确做法（铁律）：**
```
排查 quiz 问题 → 第一步永远是：
  cat ~/.hermes/driving-test/quiz_state.json | python3 -c "import json,sys; s=json.load(sys.stdin); print(f'today={s[\"today\"]}, status={s[\"status\"]}, idx={s[\"current_index\"]}, asked={s[\"total_asked\"]}')"
  
确认当前日期 → 确认当前状态 → 确认当前进度 → 再去看对应日期/时间的日志。
不要因为用户提到某个时间点就跳过去搜那个时间点的历史——用户可能记错日期，但 state 文件不会撒谎。
```

#### 6️⃣ quiz_state.json 被历史污染导致题号跳跃（2026-07-12 发现）

**现象：** `current_index=16`，但 `total_asked=2`。用户只收了 Q1/Q2 两题，但系统以为下一题是 Q17。14 道题的 `selectedFlag=true` 来自上一场或手动修改。

**根因：** `quiz_state.json` 被手动编辑过，或从上一场 session 的 state 文件继承了 `selectedFlag: true`。`cmd_quiz()` 在续答时看到已选题就跳过，导致 index 推进到远远超出发题数的位置。

**检查方法：**
```bash
# 对比 selectedFlag 数量和 total_asked
python3 -c "
import json
with open('~/.hermes/driving-test/quiz_state.json') as f:
    s = json.load(f)
sel = sum(1 for q in s['questions'] if q.get('selectedFlag'))
print(f'selectedFlag={sel}, total_asked={s[\"total_asked\"]}, current_index={s[\"current_index\"]}')
# 如果 selectedFlag >> total_asked → 被污染了
"
```

**修复：**
```bash
python3 -c "
import json
with open('~/.hermes/driving-test/quiz_state.json') as f:
    s = json.load(f)
s['current_index'] = s['total_asked']  # 回退到实际发题数
for i, q in enumerate(s['questions']):
    q['selectedFlag'] = (i < s['total_asked'])
with open('~/.hermes/driving-test/quiz_state.json', 'w') as f:
    json.dump(s, f, ensure_ascii=False, indent=2)
"
```

**教训：不要手动编辑 `quiz_state.json` 的 selectedFlag 或 current_index。** 如果 quiz 卡住了，用 `process-answer` 或 `process-next` 命令推进，不要直接改 JSON。

#### 7️⃣ gateway 重启被 Hermes 安全机制阻塞（2026-07-12 发现）

**现象：** 对 `adapter.py` 打了补丁（改为异步直驱 `process-next`），但按钮点击仍然没有反应。尝试用 `hermes gateway restart` 重启失败，报错提示不能自杀。

**根因：** Hermes 内置安全机制禁止 gateway 进程自己重启自己。`hermes gateway restart` 命令在当前会话中被拦截。

**解法：**
```bash
# 在另一个 SSH 终端执行（或 cron job使用 no_agent 脚本）
kill $(pgrep -f "hermes.*gateway") && sleep 2 && nohup /usr/local/lib/hermes-agent/venv/bin/python -m hermes_cli.main gateway run &
```

**关键检查点：**
- `adapter.py` 补丁后必须**外部重启 gateway** 才能生效
- 检验：`ps -o pid,lstart,etime -p <gateway_pid>` 看运行时间是否在补丁之前
- 如果 etime 显示已运行数天以上 → 补丁未生效

---

#### 9️⃣ `button_answer.json` 文件竞态 — 多按钮连点时答案丢失（2026-07-14 发现）

**现象：** 桥接日志显示 `✅ 已写入 button_answer.json`，但 `cmd_quiz` 轮询始终没读到。最终超时退出。查看 `quiz_state.json` 的 `current_index` 未推进。

**根因：** 用户快速连点多个按钮（Q1→A, Q2→A, Q3→A），桥接每次写入**同一个文件** `button_answer.json`，后一次写入**覆盖**前一次。如果写入顺序是：
1. Q1→A 写入 → 文件内容: `{question_index: 1, answer: "A"}`
2. Q2→A 写入 → 文件被覆盖: `{question_index: 2, answer: "A"}`
3. `cmd_quiz` 轮询读到 → question_index(2) != current_index(0)+1=1 → **不匹配 → 删除文件** → 返回 None

结果：Q1→A 和 Q2→A 都丢了。用户以为点了，脚本以为没收到。

**关键时间线（真实案例，2026-07-14）：**
```
21:59:39  桥接写入 Q1→A
21:59:40  cmd_quiz 轮询 → 此时文件内容可能是 Q1→A（正常）或已被 Q2→A 覆盖（竞态）
21:59:54  桥接写入 Q2→A（覆盖）
22:00:14  桥接写入 Q3→A（覆盖）
22:00:22  桥接写入 Q4→B（覆盖）
~61min   cmd_quiz 超时退出，current_index 仍为 0
```

**修复（v3 桥接）：** 桥接不再写 `button_answer.json`，改为直接调用 `driving-quiz.py process-next <题号> <答案>` CLI 命令。`process-next` 是原子操作（处理答案+更新状态+发下一题在同一进程完成），不存在文件竞态。

**排查方法：**
```bash
# 检查桥接日志看是否有多个按钮被连续处理
process action=poll session_id=<bridge_session_id>
# 看 gateway 日志确认按钮点击时间线
grep "button_data='quiz:" ~/.hermes/logs/gateway.log | tail -10
# 对比 quiz_state.json 的 current_index 与按钮题号
cat ~/.hermes/driving-test/quiz_state.json | python3 -c "import json,sys; s=json.load(sys.stdin); print(f'idx={s[\"current_index\"]}')"
```

#### 🔟 桥接 v3 (process-next) 与 cmd_quiz 路径冲突，题发出去了但脚本超时（2026-07-15 发现）

**现象：** 桥接日志显示 `✅ 处理完成`（process-next 调成功了），`quiz_state.json` 的 `current_index` 也推进了，下一题也发出了。但 `cmd_quiz` 进程依然超时退出，显示 `⏰ [Q1] 等待超时`。用户说"我点了按钮，题也收到了，但系统还是超时"。

**根因：** 桥接 v3 直接调用 `driving-quiz.py process-next <题号> <答案>` 处理答案、更新状态、发下一题。但 `cmd_quiz`（`quiz` 命令）内部有自己的轮询循环，它**只认 `button_answer.json` 文件**。桥接 v3 不写这个文件，所以 `cmd_quiz` 的轮询永远等不到答案，直到超时。

```
┌─ 桥接 v3 ─────────────────────┐
│ button_data → process-next → ✅│   ← 这条路更新了状态，发了下一题
└────────────────────────────────┘
                                   ← 但 cmd_quiz 不知道！
┌─ cmd_quiz ─────────────────────┐
│ 轮询 button_answer.json...     │   ← 死等都等不到，因为没人写这个文件
│ ⏰ 超时退出                     │
└────────────────────────────────┘
```

**判断方法：**
```bash
# 1. 确认桥接版本：看脚本头部 docstring
head -10 ~/.hermes/scripts/quiz-button-gateway-bridge.py

# 2. 确认 bridge 进程在跑
ps aux | grep quiz-button | grep -v grep

# 3. 看 gateway 日志，确认按钮点击已到达
grep "button_data='quiz:" ~/.hermes/logs/gateway.log | tail -5

# 4. 对比 quiz_state.json 的 current_index 与进程输出
python3 -c "import json; s=json.load(open('/root/.hermes/driving-test/quiz_state.json')); print(f'idx={s[\"current_index\"]}, status={s[\"status\"]}')"

# 5. 如果 current_index 已推进但 cmd_quiz 依然超时 → 路径冲突
```

**修复：** 桥接改为写 `button_answer.json`，不调 `process-next`。见 v4 设计。

**教训：** 在一个系统中，**永远不要让两条不同的代码路径处理同一个工作单元**。要么都走文件轮询，要么都走 CLI 直驱，不能混合。`process-next` 看起来是"原子操作"，但它跟 `cmd_quiz` 的轮询循环共享 `quiz_state.json`——一方写对方不知道，就是冲突。

#### 1️⃣1️⃣ 排查问题总是先看 bridge 版本和状态（2026-07-15 经验）

**现象：** 花了很多时间排查为什么按钮点了没反应，最后发现是桥接版本不匹配（v3 vs v4），两套不同的处理路径。

**正确做法（铁律）：**
```bash
# 第一步：看桥接版本
head -3 ~/.hermes/scripts/quiz-button-gateway-bridge.py

# 第二步：看桥接进程
ps aux | grep quiz-button | grep -v grep

# 第三步：看桥接日志（如果它写日志的话）
# 如果是 background 进程，用 process action=log

# 第四步：看 gateway 日志确认按钮到达
grep "button_data='quiz:" ~/.hermes/logs/gateway.log | tail -5

# 第五步：看 quiz_state.json 的 current_index
python3 -c "import json; s=json.load(open('/root/.hermes/driving-test/quiz_state.json')); print(f'idx={s[\"current_index\"]}')"
```

**按这个顺序排查，不要跳步。**

#### 1️⃣2️⃣ 按钮点了但 quiz 没反应 — 时间压缩诊断法（2026-07-15 实战）

**现象：** 用户说"点了按钮但没反应"或者"怎么没有反应了"。你查 gateway 日志发现好多 `button_data='quiz:...'`，但答题进程就是没反应。

**根因：** 不是所有的 button_data 都是当前 session 的有效点击。Gateway 日志是**全局的**——它记录所有按钮回调，包括用户点在**旧消息**上的按钮（因为 QQ 消息不会自己消失，可以翻回前几轮对话点按钮）。

**诊断方法：时间线交叉比对**

```text
# 步骤1：确定答题进程的当前时间窗口
# 进程 output 的前几行会显示启动时间（ps 的 STARTED 列）

# 步骤2：看 gateway 日志中按钮点击的时间
grep "button_data='quiz:" ~/.hermes/logs/gateway.log | tail -20
# 每行都有时间戳：2026-07-15 08:03:57,717

# 步骤3：对比两个时间窗口
# 答题进程启动前几秒/几分钟的按钮 → ❌ 可能是上一场遗留消息
# 答题进程启动后且题号匹配当前进度 → ✅ 当前有效点击
```

**实战案例（2026-07-15）：**
```
答题进程启动时间: ~08:00

Gateway 按钮时间线:
  08:01:31  quiz:3:B    ← 旧消息遗留（08:00 session 还没到 Q3）
  08:02:21  quiz:5:A    ← 旧消息遗留
  ...
  08:15:45  quiz:1:A    ← ✅ 当前 session 有效（Q1 刚发出）
  08:16:05  quiz:2:C    ← ✅
  08:16:24  quiz:3:C    ← ✅
  08:17:15  quiz:7:A    ← ✅
```

**为什么用户会点到旧消息的按钮：**
- QQ 消息不会自动消失，用户翻看聊天记录时可以看到之前发送的带按钮的消息
- 老消息的按钮仍然可以点击，但题号（q_index）和当前 quiz session 的题号体系不对应
- 用户不知道哪个是旧的哪个是新的，凭记忆点的题号可能差了 N 题

**应对：**
- 告诉用户"点最新一条消息里的按钮，不要点上面旧消息的"（治标）
- 在 bridge 侧加题号范围验证：只处理 `[current_index - 10, current_index + 10]` 范围内的旧消息按钮（治本，但首次点 quiz:1:A 可能被误杀——因为冷启动时没法知道"1"是当前题号还是旧消息）
- 更长期的方案：每个 quiz session 生成唯一 session_id 嵌入按钮数据，匹配才处理（但需要改 QQ Bot 按钮数据和 bridge 两端）

**可复用的诊断指令集：**
```bash
# 看 quiz 进程是否在跑和启动时间
ps -o pid,lstart,etime,cmd -p $(pgrep -f "driving-quiz.py quiz")

# 看最近按钮点击
grep "button_data='quiz:" /root/.hermes/logs/gateway.log | tail -10

# 看当前答题进度
python3 -c "import json; s=json.load(open('/root/.hermes/driving-test/quiz_state.json')); print(f'today={s[\"today\"]} idx={s[\"current_index\"]} status={s[\"status\"]}')"
```

**铁律：** 用户说"点了没反应"时，永远先做三步：
1. 确认 `driving-quiz.py` 进程是否活着（`ps aux | grep driving-quiz`）
2. 看 gateway 日志最新按钮点击的时间是不是**进程启动之后**
3. 对比按钮题号是否接近当前 `current_index+1`

如果按钮时间在进程启动之后但题号不匹配 → 看按钮格式（`quiz:1:A` vs `quiz:toggle_1:A` vs `quiz:submit_1`）

#### 1️⃣3️⃣ 按钮点了但桥接没反应 — v5 去重跳过同题同答（2026-07-15 发现并修复）

**现象：** 用户点击了 `quiz:7:A`，桥接日志显示 `[Bridge] 📩 单选: Q7 → A` 但没有 `✅ 已写入`，`button_answer.json` 不存在。`cmd_quiz` 一直等，最终超时。

**根因：** v5 桥接用 `processed = set()` 做去重，key 为 `("direct", q_index, answer)`。
- 旧 session 遗留消息：用户之前翻旧消息点了 `quiz:7:A`（08:02:44）→ key `("direct", 7, "A")` 写入 `processed`
- 当前 session 用户再次点 `quiz:7:A`（08:17:15）→ `if key in processed: return True` → **跳过写入**
- 尽管上一次的文件早已被 `cmd_quiz` 消费并删除，但 `processed` set 永不过期

**修复：** 直接单选和提交不需要去重。`follow_log` 天然只读新行，不会重复处理同一条日志。移除 `handle_direct` 和 `handle_submit` 中的 `processed` 检查。

```python
# ❌ 错误（v5.0）
def handle_direct(m):
    key = ("direct", q_index, answer)
    if key in processed:
        return True  # 这条跳过了第二次点击！
    processed.add(key)
    write_answer(q_index, answer)

# ✅ 修复（v5.1，2026-07-15）
def handle_direct(m):
    # 不设去重：同题同答可能被 cmd_quiz 提前消费后再次点击
    write_answer(q_index, answer)
```

**诊断方法：**
```bash
# 1. 看桥接日志是否有 "跳过" 或重复 key 行为
# 2. 看 gateway 日志确认两次点击的时间戳
grep "button_data='quiz:7:A" ~/.hermes/logs/gateway.log
# 如果出现两次但只写了一次 → 去重跳过
# 3. 检查桥接版本（v5 特有的 bug）
head -5 ~/.hermes/scripts/quiz-button-gateway-bridge.py
```

**教训：** 不要在文件状态的桥接里做全量去重。文件会被消费掉，但内存 set 不会消失。覆盖式写入天然是幂等的——永远写最后一条即可。

#### 1️⃣4️⃣ 桥接 ButtonState 只累积最后一个选项（2026-07-15 发现并修复）

**现象：** 多选题用户 toggle 了 B、C、D，提交后被判错。错题本只记了最后一个选项。

**根因：** `ButtonState.set_toggle()` 用单字母覆盖，不累积：
```python
# ❌ 错误（v5.0）：每次覆盖前一个选项
button_state[q_index] = answer
```
用户 toggle D → C → B 后 state 只存了 `"B"`，提交时答案 `"B" ≠ "B,C,D"` → 判错。

**修复：** 改为 Set 集合，toggle 是添加/移除：
```python
# ✅ 修复（v5.1）
if q_index not in button_state:
    button_state[q_index] = set()
if answer in button_state[q_index]:
    button_state[q_index].discard(answer)
else:
    button_state[q_index].add(answer)
# submit 时：",".join(sorted(button_state.pop(q_index)))
```

**影响范围：** 该 session 所有多选题全部误判（Q6、Q7、Q17、Q19、Q20 等）。

详见 `references/quiz-multichoice-order-toggle-bug-20260715.md`。

#### 1️⃣5️⃣ check_answer 顺序敏感导致多选题误判（2026-07-15 发现并修复）

**现象：** 用户答案顺序 `"D,C,B"` 与标准答案 `"B,C,D"` 不同时被判错。

**根因：** `check_answer()` 直接做字符串比较：
```python
# ❌ 错误：字符串比较对顺序敏感
"BCD" == "DCB" → False
```

**修复：** 排序后比较：
```python
def check_answer(q, user_answer):
    correct = "".join(sorted(q["answer"].upper().replace(" ", "").replace(",", "")))
    user = "".join(sorted(user_answer.upper().replace(" ", "").replace(",", "").strip()))
    return user == correct
```

**影响范围：** 所有多选题，只要用户选选项的顺序与标准答案不同就会误判。

详见 `references/quiz-multichoice-order-toggle-bug-20260715.md`。

#### 1️⃣7️⃣ cmd_quiz 本地 state 与外部 process-answer 不同步（2026-07-16 发现并修复）

**现象：** 用户点击按钮后桥接日志显示 `✅ 已写入`，`button_answer.json` 也被消费删除，但 `current_index` 没有推进。有时 Q1~Q4 正常，Q5 卡住，Q6 又正常。

**根因：** `cmd_quiz` 在启动时一次性加载 `state = load_state()`（line 936），然后在内存中维护 `state` 对象。但 `process-answer` / `process-next` 等外部命令被调用时会**直接写 `quiz_state.json` 文件**，cmd_quiz 的本地 state 完全不知道——它永远读的是启动时的快照。

典型死锁场景：
1. `cmd_quiz` 启动，`state.current_index = 0`（Q1 本地副本）
2. bridge 或外部命令调用 `process-answer 1 A` → 更新 `quiz_state.json` → `current_index = 1`
3. `cmd_quiz` 的 `_check_button_answer_file()` 也用 `load_state()`（读文件），此时文件里是 `1`
4. 但 `cmd_quiz` 外层 while 循环用的是**本地** `state.current_index` = 0
5. `_check_button_answer_file()` 发现文件里的 `current_index`（0→已被改成1）与 question_index 不匹配 → 删除答案文件 → 返回 None
6. 死循环：永远等不到答案，因为本地索引和文件索引打架

**修复（两处 state reload）：**

在 `cmd_quiz()` 的外层循环和轮询循环入口各加一次 state 重载检测：

```python
# 外层循环顶部（line 1001）
while state["current_index"] < len(state["questions"]):
    fresh = load_state()
    if fresh["current_index"] != state["current_index"]:
        state = fresh
        continue
    idx = state["current_index"]

# 轮询循环内（line 1097）
while _time.time() < deadline:
    fresh = load_state()
    if fresh["current_index"] != state["current_index"]:
        state = fresh
        break
    result = _check_button_answer_file()
```

当检测到文件中的 `current_index` 比本地大时，用文件版本覆盖本地 state，然后 `continue`（外层）或 `break`（轮询内）重新进入循环。

**影响范围：** 只要 `process-answer` 被外部调用（bridge 直驱或手动调用），就会导致 cmd_quiz 的本地 state 失步。如果外部调用发生在轮询循环期间，失步会立即表现为\"按钮点了没反应\"。

**诊断方法：**
```bash
# 对比 quiz_state.json 和 cmd_quiz 进程的日志输出
# 如果 quiz_state.json 的 current_index > cmd_quiz 日志输出的最后一题 → 失步
python3 -c "import json; s=json.load(open('/root/.hermes/driving-test/quiz_state.json')); print(f'file_idx={s[\"current_index\"]}')"
# 对比 cmd_quiz 进程输出的最新一行题号
```

**教训：** cmd_quiz 的设计假设自己是 state 的唯一修改者，这个假设在 bridge 直驱模式下不成立。任何需要与外部命令共存的自循环，都必须定期重载共享状态。不改的话，外部写 state 和本地读 state 的矛盾迟早会卡死轮询。

#### 1️⃣8️⃣ bridge write_answer 非原子写入导致 cmd_quiz 读到半写文件（2026-07-16 修复）

**现象：** 间歇性的\"按钮写了文件但 cmd_quiz 吃不到\"，同一场中某些题正常某些题卡住，无明显规律。

**根因：** v5.0 的 `write_answer()` 直接用 `open(file, "w")` 写入，没有 `fsync`。当 cmd_quiz 的 `_check_button_answer_file()` 在桥接写入**中途**读取文件时：
1. 桥接 `open(file, "w")` → 文件被截断（空文件）
2. cmd_quiz `json.load(file)` → 读到空内容 → `json.JSONDecodeError` → `except: return None` → 文件没有删除
3. 1.5 秒后重试 → 此时桥接可能写完了 → `json.load` 成功 → 但 `question_index` 指向的题可能已经因为超时等原因被跳过

**修复（v5.1）：** 改为原子写入（tmp + rename）+ `fsync`：
```python
def write_answer(q_index: int, answer: str) -> bool:
    tmp = BUTTON_ANSWER_FILE + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(payload, f, ensure_ascii=False)
        f.flush()
        os.fsync(f.fileno())
    os.replace(tmp, BUTTON_ANSWER_FILE)
    return True
```

`os.replace()` 在 Linux 上是原子的——其他进程要么看到旧文件（rename 前），要么看到新文件（rename 后），永远不会看到半写状态。

**影响范围：** 所有通过 `write_answer` 写入的按钮答案都有可能被 cmd_quiz 读到半写文件。频率取决于文件系统负载和定时。

**诊断方法：** 如果 `_check_button_answer_file()` 返回 None 但文件存在且内容正确，说明之前读到过半写文件。
```bash
# 在问题重现时检查 button_answer.json 是否存在
ls -la ~/.hermes/driving-test/button_answer.json
# 如果存在但 cmd_quiz 没消费 → 可能被半写坑过后没有被正确清理
```

#### 8️⃣ `process-next` 命令题号与答案字符串失配（2026-07-12 发现）

**现象：** 用户点了 Q5 的按钮答案 `B`，系统判错或没反应。

**根因：** `process-next` 命令的第一个参数是**题号**（1-based），第二个是**答案字符串**。但在某些边缘场景下：
- gateway 传来的题号与 `quiz_state.json` 的 `current_index` 不匹配
- 或多选答案的排序/逗号格式不一致

**正确用法：**
```bash
# 正确
python3 ~/.hermes/scripts/driving-quiz.py process-next 5 B

# 错误（题号当答案）
python3 ~/.hermes/scripts/driving-quiz.py process-next B 5   # 会判错或报错
```

**排查方法：**
```bash
# 看 gateway 日志确认传参
 grep "Quiz answer\|Quiz submit\|process-next" ~/.hermes/logs/gateway.log | tail -10

# 确认 quiz_state.json 的 current_index 与传入题号关系
cat ~/.hermes/driving-test/quiz_state.json | python3 -c "import json,sys; s=json.load(sys.stdin); print(f'current_index={s[\"current_index\"]}, next_q={s[\"current_index\"]+1}')"
```

#### 1️⃣6️⃣ Cron 会话生命周期杀死后台进程（2026-07-16 发现）

**现象：** cron 驱动 `cmd_quiz(50, 3600)` 跑了 ~20 分钟后进程被 `SIGTERM` 杀死。`quiz_state.json` 显示只答了 9 题（Q9 已发出未回答）。输出中断，cron 任务报 `exit_code=-15`。

**根因：** Hermes cron 会话有**最大生命周期**（约 30 分钟）。当 cron session 被回收时，其内部启动的**所有后台进程都会收到 SIGTERM**。无论 `poll_timeout=1800`（30 分钟）还是 `3600`（60 分钟），对 cron session 生命周期来说都一样——**实际做题窗口受 cron session 存活时间约束，而非脚本的 poll_timeout 参数**。

```
cron session 启动（约 30 分钟生命周期）
├── cmd_quiz(50, 3600) → background bg=True
│     ├── Q1✅ Q2✅ ... Q9 已发出等待回答
│     ├── ⏰ 运行 ~22 分钟
│     └── 被 SIGTERM（cron session 到期回收）
└── cron session 关闭 → 所有子进程 + SIGTERM
```

**诊断方法：**
```bash
# 1. 检查 cron 输出中 exit_code 是否为 -15（SIGTERM）
# 2. 确认 quiz_state.json 的 current_index 是否还停在某个值
python3 -c "import json; s=json.load(open('/root/.hermes/driving-test/quiz_state.json')); print(f'idx={s[\"current_index\"]}, status={s[\"status\"]}')"
# 3. 检查进程启动时间和 session 创建时间是否接近
```

**影响：**
- 这不属于故障——**是预期行为**。`quiz_state.json` 已保存进度，下次 cron（7:00/19:00）会冷启动续答。
- 但用户可能注意到"题没发完"或者"脚本被杀了"的输出，会困惑。

**应对：**
- 接受它：断点续答机制完整，下次 cron 自动接着中断位置继续。Q9 已发出但未回答的题，冷启动时会先检查 `button_answer.json` 中是否有待处理答案。
- 减少批次数：cron 用 `quiz 20` 代替 `quiz 50`，每次预测能在 30 分钟内完成。剩余的题下次 cron 再续。
- 不推荐：强行提高 `poll_timeout` 超过 cron session 生命周期没有意义——脚本不会被超时退出，而是被 SIGTERM 杀死。

**判断是正常中断还是 bug 的关键区别：**
| 指标 | Cron session 回收（正常） | 脚本自身超时退出（预期） | 桥接故障（需排查） |
|------|--------------------------|------------------------|-------------------|
| exit_code | -15（SIGTERM） | 0（正常退出） | 0 或 -9 |
| quiz_state.json | current_index 已推进 | current_index 不变 | 可能不变或前后不一致 |
| 按钮功能 | 下次 cron 冷启动时处理 | same | 点按钮没反应 |
| 用户观感 | "脚本被杀了"但题确实发了 | "没收到题" | "点了没反应" |

**参见：** cron-troubleshooting skill 中「类型K：后台进程被 Cron 会话回收杀死」。
**参考现场记录：** `references/cron-session-sigterm-quiz-killed-20260716.md`。

#### 1️⃣9️⃣ 两个 cmd_quiz 进程同时运行导致状态覆盖（2026-07-16 发现并修复）

**现象：** 正常答到 Q47，下一题跳到了 Q24。用户发现题号不连贯，之前答过的题又出现。

**根因：** 两次 `cronjob action=run` 或手动触发导致**两个 cmd_quiz 进程同时运行**，它们共享同一个 `quiz_state.json`，互相覆盖：
```
进程 A（09:29 启动）= 正常运行到 Q47（current_index=46）
进程 B（09:52 启动）= 从 Q1 开始运行（current_index=0）
├── 进程 B 处理 Q1 → 写 state 到 current_index=1
├── 进程 A 处理 Q47 → 写 state 到 current_index=47
├── 进程 B 继续 → 写 state 到 current_index=2（覆盖了 A 的 47！）
├── 进程 A 下次轮询 → 读到 state 的 current_index=2 → 以为到了 Q3
└── 结果：Q47 后系统发了 Q24
```

**修复：** 添加 `quiz.lock` 文件锁，防止第二个实例启动。

**诊断方法：**
```bash
ps aux | grep "driving-quiz.py quiz" | grep -v grep
```

#### 2️⃣0️⃣ 桥接重启后丢失 toggle 状态（2026-07-16 发现并修复）

**现象：** 桥接重启后，用户点多选题的 submit 按钮，桥接日志显示 `⚠️ submit_N 无 toggle 记录，忽略`。

**根因：** 桥接使用 `follow_log` 从 gateway 日志末尾开始读取（`f.seek(0, 2)`），启动之前发生的 toggle 事件全部丢失。`ButtonState` 是纯内存状态，重启即清零。

**修复：** 启动时扫描最近 120 秒的全部日志行中的 toggle 事件：`scan_recent_toggles(GATEWAY_LOG, lookback_seconds=120)`。

#### 2️⃣1️⃣ v6 桥接直调 process-answer 架构

v6 桥接不再写 `button_answer.json`，改为直接调 `driving-quiz.py process-answer` CLI。原因是 v5 间歇性出现桥接写了文件但 cmd_quiz 轮询吃不到的竞态。v6 彻底消除文件介质：

```python
def call_process_answer(q_index: int, answer: str) -> bool:
    script = os.path.expanduser("~/.hermes/scripts/driving-quiz.py")
    r = subprocess.run(
        [sys.executable, script, "process-answer", str(q_index), answer],
        capture_output=True, text=True, timeout=15
    )
    return r.returncode == 0
```

同时 `cmd_quiz` 添加了外层循环和轮询循环的 state 重载检测（§1️⃣7️⃣），以及 `quiz.lock` 进程锁（§1️⃣9️⃣）。

#### 2️⃣2️⃣ 错题讲解重复推送 — cmd_process_answer 和主循环各发一次（2026-07-16 修复）

**现象：** 答题完成后 QQ 收到两条相同的「错题讲解」。

**根因：** 两处都发：
1. `cmd_process_answer()` — 最后一道题按钮处理完后发
2. `_run_quiz()` 主循环 — 检测到全部答完也发

**修复：** 删掉 `cmd_process_answer` 中的错题讲解，由主循环统一处理。

#### 2️⃣3️⃣ Toggle state 持久化 — toggle_state.json（2026-07-16 修复）

**现象：** 桥接重启后 submit 提示「无 toggle 记录」。`scan_recent_toggles` 只能回溯 120 秒，更早的 toggle 事件仍丢失。

**修复：** 添加 `~/.hermes/driving-test/toggle_state.json`，每次 toggle 后立即写入，桥接启动时自动恢复。`ButtonState` 不再纯内存依赖。

#### 2️⃣4️⃣ `scan_recent_toggles` 的 `cutoff` 变量定义了但没使用，导致启动时扫描全量日志（2026-07-17 发现并修复）

**现象：** 桥接重启后，用户点击多选题按钮没有反应。桥接日志显示大量旧 toggle 事件被记录（Q1~Q48 来自旧 session），新 toggle 事件被混入后 `button_state` 状态错误。

**根因：** `scan_recent_toggles` 定义了 `cutoff = time.time() - lookback_seconds` 但**从未使用它**。`for line in f:` 遍历了整个日志文件（12000+ 行），将所有历史 toggle 事件全部注入 `button_state`。当新 session 的用户点击 toggle 时，`set_toggle` 的添加/移除逻辑会基于被旧 session 污染过的状态操作，导致最终提交的答案与实际选择不符。

**修复：** 解析日志行首的时间戳，与 `cutoff` 比较，只处理最近 `lookback_seconds` 秒内的 toggle 事件：

```python
def scan_recent_toggles(path, lookback_seconds=120):
    cutoff = time.time() - lookback_seconds
    ts_pattern = re.compile(r"^(\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2})")
    with open(path, "r") as f:
        for line in f:
            m = TOGGLE_PATTERN.search(line)
            if not m: continue
            ts_m = ts_pattern.match(line)
            if ts_m:
                line_time = datetime.strptime(ts_m.group(1), "%Y-%m-%d %H:%M:%S").timestamp()
                if line_time < cutoff: continue  # ← 之前丢了这行！
            handle_toggle(m)
```

**教训：** 定义变量然后不用等于没定义。`cutoff` 算出来了但没喂给任何过滤逻辑，等于整个函数没做时间过滤。写这类时间窗口函数时，先确认过滤条件真的被应用了再提交。

**已修复（2026-07-21）：** `lookback_seconds=120` 对多选题不够，已提升至 600 秒。两处都改：默认参数 + 调用处显式传参。详见 `references/multiselect-correct-but-marked-wrong-20260721.md`「已应用修复」。

#### 2️⃣5️⃣ `handle_toggle` 的 `processed` 去重拦截了当前 session 的 toggle（2026-07-17 发现并修复）

**现象：** 桥接启动后，用户切多选题（toggle B, A, C, submit），桥接日志显示 `⚠️ submit_N 无 toggle 记录，忽略`，尽管 gateway 日志确认 toggle 事件已到达。

**根因：** `handle_toggle` 用 `processed` set 做去重（`("toggle", q_index, answer)`），但旧 session 的 toggle 事件在桥接启动时已被 `scan_recent_toggles` 注入 `processed`。当用户在新 session 中点同一个 toggle（如 toggle_1:B），`key in processed` → `return`，跳过了当前的 toggle。`button_state` 中的旧 toggle 状态没有被新 session 的点击更新，最终 submit 时 `pop_answer` 返回旧状态或不完整状态。

**修复：** 移除 `handle_toggle` 的 `processed` 检查，因为 `set_toggle` 本身就是幂等的（重复调用同一 toggle 会抵消）：

```python
# ✅ 修复：移除去重，toggle 操作天然幂等
def handle_toggle(m):
    button_state.set_toggle(q_index, answer)
    _save_toggle_state()
```

> ⚠️ 注意：`handle_direct`（单选框）和 `handle_submit`（提交）也移除了 `processed` 检查，原因不同：
> - `handle_direct`：§1️⃣3️⃣ 文件已被消费，同题同答需要重新写入
> - `handle_submit`：`pop_answer` 从 `button_state` 弹出，重复 submit 自然无效
**教训：** 在需要跨 session 持久化的状态下（如文件尾随模式），`processed` set 不能用来做 toggle 去重——旧 session 的事件会在新 bridge 启动时被注入 processed，导致新 session 的同类事件被跳过。要么加时间戳过滤（双重保险），要么彻底移除 processed。

#### 2️⃣6️⃣ 用户偏好：不催升级，不要问版本号（2026-07-17）

**用户反馈：** "每次都让你查自己版本号还天天叫升级升级升级的"。用户极度反感被催升级 Hermes 版本。

**规则：** 永远不要主动向用户提 Hermes 版本升级/更新。除非用户自己问，否则闭口不提。这条优先于任何「保持版本最新」的工程原则。

#### 2️⃣7️⃣ 错题本清理原则：超过2周未犯的老错题自动过滤（2026-07-17）

**用户反馈：** "明明没有这道题目为什么次次都说错了"。某道人行横道题是6月16日错的（距今一个月），但错题本不清，每次答题完成都全量推送。

**规则：** 错题讲解时，对 `last_wrong` 超过2周的错题标注「已过期」或自动过滤，避免次次推送用户已经会的题。可在 `wrong_questions.json` 中定期清理超过30天且 `count <= 1` 的错题。

**教训：** 错题本的全量推送设计没有考虑时间衰减——用户已经记住的老错题应该自动退场，不要让用户手动删。

#### 2️⃣8️⃣ 每道题在QQ上出现两次（2026-07-17 修复）

**现象：** 用户收到题目消息时，同一道题的文本在QQ聊天窗口里出现了两遍，看起来像是发了两次题。

**根因：** `cmd_send()` 函数在调用QQ Bot API时，同时传了 `content` 和 `markdown` 两个字段：
```python
# ❌ 错误：同时传两个字段，QQ Bot 会分别渲染
payload = {
    "content": question_text,   # ← 纯文本版本
    "markdown": {"content": question_text}  # ← Markdown版本
}
```
QQ Bot 的C2C消息接口会同时渲染这两个字段，导致用户看到两条内容。

**修复：** 删除 `content` 字段，只保留 `markdown`：
```python
# ✅ 修复：只传 markdown
payload = {
    "markdown": {"content": question_text}
}
```

**教训：** 调用QQ Bot API时，要么只传 `content`（纯文本），要么只传 `markdown`（富文本），不要同时传两个。这跟Web端消息发送的惯例不同——在QQ Bot API里，两个字段是并列渲染关系，不是fallback关系。

#### 2️⃣9️⃣ 答题完成报告发送两次（2026-07-17 修复）

**现象：** 50题全部答完后，QQ收到两条完全相同的「🎉 答题完成！」总结消息。

**根因：** 两处代码各自发送完成报告：
1. `cmd_process_answer()` — 处理最后一道答案后，检测到全部答完，发送完成报告
2. `_run_quiz()` 主循环 — 检测到 `current_index >= len(questions)`，也发送完成报告

```python
# ❌ cmd_process_answer 中的重复代码
def cmd_process_answer(q_index, answer):
    ...
    if state["current_index"] >= len(state["questions"]):
        # 发送完成报告 ← 这里发了第一次
        _send_qq_c2c_message(summary)
    ...

# ❌ _run_quiz 主循环中的重复代码
def _run_quiz():
    ...
    while state["current_index"] < len(state["questions"]):
        ...
    # 循环结束，发送完成报告 ← 这里发了第二次
    _send_qq_c2c_message(summary)
```

**修复：** 删掉 `cmd_process_answer` 中的完成报告发送逻辑，只由主循环 `_run_quiz()` 统一发送一次。

```python
# ✅ 修复后的 cmd_process_answer：只管处理答案，不发送完成报告
def cmd_process_answer(q_index, answer):
    ...
    save_state(state)
    # 完成报告由主循环统一发送，这里不重复发
    import subprocess
    ...
```

**教训：** 同一个业务事件（"答题完成"）只能有一个发送者。如果多个函数都可能触发这个事件，要明确规定由调用链的最外层（主循环）负责，内层函数只更新状态。

#### 3️⃣0️⃣ 每题的答案被处理两次（2026-07-17 修复）

**现象：** 用户点一次按钮，系统却判了两次答案。第二次判的时候因为题号已经推进，会报「题号不匹配」或把下一题的状态搞乱。

**根因：** 桥接 `handle_direct` 函数没有对接收到的按钮事件做去重。当QQ Bot的网络重试或用户快速连点时，同一个 `button_data` 可能被 gateway 日志记录多次，桥接每次都会调用 `process-answer`：
```python
# ❌ 错误：无去重，同一按钮被处理多次
def handle_direct(m):
    q_index, answer = parse(m)
    call_process_answer(q_index, answer)  # ← 每次都被调用
```

**修复：** 添加 `processed_direct` 集合，对同一题的同一答案只做一次处理：
```python
# ✅ 修复：添加去重集合
processed_direct = set()

def handle_direct(m):
    q_index, answer = parse(m)
    key = ("direct", q_index, answer)
    if key in processed_direct:
        return  # 已处理过，跳过
    processed_direct.add(key)
    call_process_answer(q_index, answer)
```

> ⚠️ 注意：`processed_direct` 与 §1️⃣3️⃣ / §2️⃣5️⃣ 中讨论的 `processed` set 不同。那里的 `processed` 用于文件桥接模式（v4/v5），且因为跨session持久化问题被移除。这里的 `processed_direct` 用于 v6 直调 CLI 模式，桥接进程重启后自然清空，不存在跨session污染问题。

**教训：** 任何基于日志尾随的桥接都必须考虑去重。网络重试、gateway 日志追加的异步性、用户连点，都可能导致同一事件被处理多次。去重 key 的设计要包含"题号+答案+事件类型"，不能只按题号去重（因为用户可能改答案后重新提交）。

#### 3️⃣1️⃣ 题目偶尔多发一次（2026-07-17 修复）

**现象：** 用户答完一题后，下一题发了两次；或者同一道题的按钮消息出现了两条。

**根因：** `cmd_process_next()` 函数在处理答案后，不仅更新了状态，还主动发送了下一题：
```python
# ❌ cmd_process_next 中的发题逻辑
def cmd_process_next(q_index, answer):
    ...
    save_state(state)
    _send_question(state["current_index"])  # ← 这里发了题
    ...
```
但 `_run_quiz()` 主循环在检测到答案已处理后，也会发下一题：
```python
# ❌ _run_quiz 主循环中也发了题
def _run_quiz():
    while ...:
        ...
        if answer_processed:
            _send_question(state["current_index"])  # ← 这里又发了一次
```

**修复：** 砍掉 `cmd_process_next` 中的发题功能，只保留"处理答案+更新状态"，发题统一由主循环负责。

**教训：** "处理答案"和"发送下一题"是两个独立的职责，不要放在一个函数里。`process-next` 或 `process-answer` 应该是无副作用的纯状态更新函数，UI/消息侧的操作由调用方统一调度。

#### 3️⃣2️⃣ 废弃的 `cmd_answer` 子命令也发题（2026-07-17 修复）

**现象：** 某些场景下（如手动调用或旧代码路径），题目被莫名其妙地发出，但不在主流程控制之内。

**根因：** `cmd_answer()` 是一个早期遗留的子命令，原本给 gateway adapter 直接调用。但v6架构改为桥接直调 `process-answer` 后，`cmd_answer` 已废弃，其内部仍然包含 `_send_question()` 调用。如果某处旧代码或测试脚本误调了 `answer` 命令，会不受主循环控制地发题。

**修复：** 注释掉 `cmd_answer` 中的 `cmd_send()` 调用，保留函数外壳防止直接调用报错，但移除副作用。

**教训：** 废弃代码要彻底清理或至少移除副作用。注释掉的代码比删掉的代码更安全（万一需要回退），但必须在注释里写清楚"已废弃，无副作用"。

#### 3️⃣3️⃣ 桥接进程挂了没人管（2026-07-17 修复）

**现象：** 桥接进程 `quiz-button-gateway-bridge.py` 因异常崩溃或服务器重启后没有自动恢复，用户点按钮没有任何反应。只有手动登录服务器重启桥接才能恢复。

**根因：** v6 桥接是一个后台 Python 进程，没有任何保活机制。它挂了之后：
- `ps aux | grep quiz-button` 为空
- gateway 日志里仍然能收到 `button_data='quiz:...'` 事件
- 但没人处理这些事件，`process-answer` 不会被调用

**修复：** 添加一个 2 分钟间隔的看门狗 cron job，检查桥接进程是否在运行，不在则自动重启：
```bash
# 看门狗脚本核心逻辑
if ! pgrep -f "quiz-button-gateway-bridge.py" > /dev/null; then
    nohup python3 ~/.hermes/scripts/quiz-button-gateway-bridge.py > /dev/null 2>&1 &
fi
```

Cron 配置（每2分钟执行一次）：
```
*/2 * * * * /bin/bash -c '...看门狗逻辑...'
```

**判断桥接是否存活的方法：**
```bash
# 方法1：直接查进程
ps aux | grep quiz-button-gateway-bridge | grep -v grep

# 方法2：看最近 gateway 日志中是否有桥接处理痕迹
grep "process-answer\|button_data='quiz:" ~/.hermes/logs/gateway.log | tail -5
# 如果有 button_data 到达但没有任何 process-answer 输出 → 桥接挂了

# 方法3：手动点一个按钮，看答题进程是否有反应
# 如果点了按钮但 quiz_state.json 的 current_index 不变 → 桥接挂了
```

**教训：** 任何后台守护进程都必须配看门狗。不要假设进程会永远运行——内存泄漏、Python异常、服务器重启、OOM killer，都会导致进程死亡。看门狗的间隔要小于业务容忍的最大中断时间（科目一答题容忍2分钟无响应，所以看门狗设2分钟）。

#### 3️⃣4️⃣ toggle_state.json 跨 session 污染导致多选误判（2026-07-18 发现并修复）

**现象：** 用户多选题选了 B、C（正确答案 B,C），提交后却判错。错题本记录用户的答案是 "B,C,D"——多了一个 D。

**根因：** `toggle_state.json` 持久化了上一场 session 的 toggle 状态，桥接启动时 `_load_toggle_state()` 全量加载。当新 session 的用户 toggle 同题号时，旧选项被保留下来，与新选项合并：

#### 3️⃣5️⃣ Stale quiz.lock 阻止新 session 启动（2026-07-19 发现）

**现象：** 08:04 cron 启动的 quiz 进程静默死亡后，尝试重启答题报 `⚠️ 已有答题进程在运行，跳过`。`ps aux | grep driving-quiz` 无进程，但 `quiz.lock` 文件存在。

**根因：** `cmd_quiz()` 的进程锁（`quiz.lock`）在 `try/finally` 中创建和清理。但进程被 SIGTERM（cron session 回收）、OOM killer 或意外崩溃杀死时，`finally` 块不会执行，lock 文件残留。后续任何 quiz 尝试都被这个假锁挡住。

**判断方法：**
```bash
# 确认无 quiz 进程
ps aux | grep "driving-quiz.py quiz" | grep -v grep
# 检查 lock 文件
ls -la ~/.hermes/driving-test/quiz.lock
# 如果文件存在但无进程 → stale lock
```

**修复：** 删除 stale lock 文件后重启：
```bash
rm -f ~/.hermes/driving-test/quiz.lock
cd ~/.hermes/scripts && python3 driving-quiz.py quiz 50 3600
```

**改进建议：** 在 `cmd_quiz()` 启动时检测 lock 文件的时效性——如果 lock 文件超过 `poll_timeout × 2` 秒未更新，视为 stale 并自动覆盖。或者用 PID 文件替代空 lock，启动时检查该 PID 是否存活。

**教训：** 基于文件的存在性判断进程状态本身就是不安全的——进程可能在任何时刻被外部杀死而不留痕迹。空 lock 文件尤其危险，因为没有 PID 信息就无法区分"有进程在跑"和"进程死了但文件没清"。

#### 3️⃣6️⃣ Quiz 进程活着但停止发题（2026-07-19 发现）

**现象：** 用户说「早上8点的题只推送了一次就没有后续」。检查发现 `ps aux | grep driving-quiz` 显示进程在跑（PID 2593640，08:04启动），`quiz_state.json` 显示 `status=in_progress, current_index=0`，但脚本一直不发下一题。

**根因（可能）：** 多个可能原因：
1. **cmd_quiz 本地 state 失步（§17）** — 桥接直调 `process-answer` 更新了 `quiz_state.json`，但 `cmd_quiz` 的外层循环用的还是启动时的本地 state 副本，检测不到文件变化
2. **按钮答案文件路径不匹配** — 用户点的 Q1 答案被桥接写入文件，但 `cmd_quiz` 轮询时 `question_index` 与 `current_index+1` 不匹配，删掉了文件
3. **桥接进程虽在但实际处理异常** — 桥接 `quiz-button-gateway-bridge.py` 活着（ps 能看到），但内部可能在某次 `process-answer` 调用中抛出异常，导致后续事件被跳过

**诊断流程：**
```bash
# Step 1: 确认进程活着
ps -o pid,lstart,etime,cmd -p $(pgrep -f "driving-quiz.py quiz")

# Step 2: 看 current_index 是否推进
python3 -c "import json; s=json.load(open('/root/.hermes/driving-test/quiz_state.json')); print(f'idx={s[\"current_index\"]}, status={s[\"status\"]}')"

# Step 3: 看 gateway 日志中按钮点击时间线
grep "button_data='quiz:" /root/.hermes/logs/gateway.log | tail -10

# Step 4: 看桥接进程的日志/输出
# 如果是 background 进程，用 process action=log 看输出

# Step 5: 确认 lock 文件没有卡住（§35）
ls -la ~/.hermes/driving-test/quiz.lock
```

**修复：**
```bash
# 杀进程 + 清锁 + 重置 + 重启
kill <PID> 2>/dev/null
rm -f ~/.hermes/driving-test/quiz.lock
cd ~/.hermes/scripts && python3 driving-quiz.py reset
# 然后重新 background 启动
python3 driving-quiz.py quiz 50 3600
```

**教训：** 进程活着 ≠ 系统正常。`ps aux` 只能确认进程没被 kill，但无法确认进度和内部状态。`quiz_state.json` 的 `current_index` 才是真正的进度指标。用户说"没有后续"时，先看 current_index 是否推进，再看进程是否活着——顺序不能反。

#### 3️⃣7️⃣ 桥接活着但不处理按钮点击 — Gateway 日志同步丢失（2026-07-19 发现）

**现象：** 桥接进程 `quiz-button-gateway-bridge.py` 在跑（`ps aux` 能看到 PID），gateway 日志也正常记录了 `button_data='quiz:...'` 事件，但 `process-answer` 从未被调用——点按钮没反应，`quiz_state.json` 的 `current_index` 不推进。

**根因：** 桥接的 `follow_log()` 函数持有 gateway.log 的文件描述符。当日志被轮转（logrotate）、截断、或 gateway 重启后写入同一路径但不同 inode 的新文件时，桥接的 fd 指向旧 inode，永远读不到新内容。

**诊断：**
```bash
# 确认桥接在跑
ps aux | grep quiz-button-gateway-bridge | grep -v grep
# 确认 gateway 日志有新按钮事件
grep "button_data='quiz:" /root/.hermes/logs/gateway.log | tail -5
# 对比桥接 fd 的 inode 与当前文件 inode 是否一致
ls -la /proc/<bridge_pid>/fd/3
stat /root/.hermes/logs/gateway.log | grep Inode
```

**修复：** 杀桥接进程重启（kill + background restart）。

**预防（2026-07-21 已实现）：** 在 `follow_log()` 中添加了 inode 监控——每次迭代检测 `os.stat(path).st_ino` 是否变化，检测到日志轮转后自动重开文件并跳到末尾。桥接从此可以自我恢复，不再需要手动 kill+restart。详见 §Gateway 日志尾随模式（可复用的技术）中的带有 inode 监控的 `follow_log()` 代码。\n\n**诊断技巧：** 验证桥接是否在读正确文件，**不要**用 `stat /proc/<pid>/fd/3`（/proc 虚拟文件系统会返回错误的 device/inode 信息），而要用 `lsof -p <pid> | grep gateway.log`——lsof 报告的 device/inode 才是真实的。

详见 `references/bridge-gateway-log-sync-loss-20260719.md`。

#### 3️⃣8️⃣ 用户期望：Quiz 死了立即修，不等下一场 cron（2026-07-19 用户纠正）

**用户反馈：** 当 08:00 的 quiz 进程死后，我说「明天08:00下一场」，用户回答「为什么要等到明天」「为什么没有后续」。用户期望是**当场立即修复并重启**，不等 cron。

**规则：** 
- 用户报告 quiz 没发题/停了 → 立即杀残留进程、清 lock、reset、重启
- 不准说「等下一场cron」「明天再刷」「休息吧」
- 50 题立即开刷，不等下一次定时任务

**注意：** 如果当前已过晚（如 23:00+），且已刷过一场（如 42/50），则用户可能只想错题讲解。但从 2026-07-19 用户的反应来看，优先假设「当场立刻修好重启」，除非用户明确说算了。

```bash
# 标准修复流程
kill <quiz_pid> 2>/dev/null
kill <bridge_pid> 2>/dev/null
rm -f ~/.hermes/driving-test/quiz.lock
rm -f ~/.hermes/driving-test/toggle_state.json
python3 ~/.hermes/scripts/driving-quiz.py reset
# 然后 background 重启 quiz
cd ~/.hermes/scripts && python3 driving-quiz.py quiz 50 3600
# 再启动桥接（background）
python3 ~/.hermes/scripts/quiz-button-gateway-bridge.py
```

#### 3️⃣9️⃣ `session_count_today` 双倍加导致晚场被跳过（2026-07-19 发现并修复）

**用户反馈：** 当 08:00 的 quiz 进程死后，我说「明天08:00下一场」，用户回答「为什么要等到明天」「为什么没有后续」。用户期望是**当场立即修复并重启**，不等 cron。

**规则：** 
- 用户报告 quiz 没发题/停了 → 立即杀残留进程、清 lock、reset、重启
- 不准说「等下一场cron」「明天再刷」「休息吧」
- 50 题立即开刷，不等下一次定时任务

**注意：** 如果当前已过晚（如 23:00+），且已刷过一场（如 42/50），则用户可能只想错题讲解。但从 2026-07-19 用户的反应来看，优先假设「当场立刻修好重启」，除非用户明确说算了。

```bash
# 标准修复流程
kill <quiz_pid> 2>/dev/null
kill <bridge_pid> 2>/dev/null
rm -f ~/.hermes/driving-test/quiz.lock
rm -f ~/.hermes/driving-test/toggle_state.json
python3 ~/.hermes/scripts/driving-quiz.py reset
# 然后 background 重启 quiz
cd ~/.hermes/scripts && python3 driving-quiz.py quiz 50 3600
# 再启动桥接（background）
python3 ~/.hermes/scripts/quiz-button-gateway-bridge.py
```


```
toggle_state.json 持久内容: {"50": ["D"]}      ← 昨天 Q50 残留的 toggle

桥接启动时加载 → button_state._toggled[50] = {"D"}
用户 toggle_50:B → toggled[50] = {"D", "B"}    ← D 是旧的！
用户 toggle_50:C → toggled[50] = {"D", "B", "C"}
submit_50 → pop_answer(50) = "B,C,D"           ← 多了 D
check_answer → "BCD" != "BC" → ❌ 判错
```

用户操作完全正确，但旧 toggle 数据混入了当前 session 的状态，导致提交的答案多了一个从未点过的选项。

**修复（`_run_quiz()` 新选题分支，2026-07-18）：** 每次开始新一场答题时，自动清理 `toggle_state.json`：

```python
# 加在 _run_quiz() 的「else: # ===== 新选题 =====」分支
_toggle_state_file = os.path.expanduser("~/.hermes/driving-test/toggle_state.json")
if os.path.exists(_toggle_state_file):
    try:
        os.remove(_toggle_state_file)
    except OSError:
        pass
```

**为什么 `scan_recent_toggles` 防不住：** `scan_recent_toggles` 只过滤日志中的 toggle 事件（按时间戳），但 `_load_toggle_state()` 是从持久化文件全量加载，没有做时间过滤或 session ID 校验。只要桥接进程存活，内存中的 toggle state 就不会被清理，持续污染新 session。

**诊断方法：**
```bash
# 1. 看 toggle_state.json 的内容
cat ~/.hermes/driving-test/toggle_state.json
# 2. 如果某个题号（如 "50"）的选项不符合当前 session → 被污染了
# 3. 对比 gateway 日志中该题号的 toggle 时间线
grep "toggle_50\|submit_50" ~/.hermes/logs/gateway.log
# 用户实际只 toggle 了 B 和 C，但 state 里有 D → 跨 session 污染
```

**快速恢复：** 清除 toggle_state.json 并手动从错题本删除被误判的题：
```bash
rm -f ~/.hermes/driving-test/toggle_state.json
```

#### 3️⃣9️⃣ `session_count_today` 双倍加导致晚场被跳过（2026-07-19 发现并修复）

**现象：** 早场答完50题后，晚场19:00 cron触发时脚本输出「⚠️ 今日两场已全部完成，跳过」，晚场不发题。用户反馈「晚上19点都没有推送怎么又回答完了」。

**根因：** `_run_quiz()` 函数中，全部答完的逻辑分支存在**两处** `session_count_today` 自增代码：

```python
# 第1180-1183行（第一处）
state["status"] = "completed"
state["session_count_today"] = state.get("session_count_today", 0) + 1  # 0→1
save_state(state)

# ... 计算正确率、发送QQ完成报告、同步GitHub ...

# 第1206-1208行（第二处，冗余！）
state["status"] = "completed"
state["session_count_today"] = state.get("session_count_today", 0) + 1  # 1→2
save_state(state)
```

早场一次完成，`session_count_today` 从 0 → 1（第一处）→ 2（第二处）。晚场启动时检查 `sessions_today >= 2` 为 true → 跳过。

**诊断方法：**
```bash
# 看 quiz_state.json 的 session_count_today
read_file ~/.hermes/driving-test/quiz_state.json | grep session_count_today
# 如果值为 2 但实际只跑了 1 场 → 双倍加
# 对比正确题数：correct_count 和 total_asked 与一场匹配（如 38/50）
```

**修复：** 删除第二处（第1206-1208行）的冗余自增，只保留第一处。第二处的 `save_state` 仍然保留，因为后面的同步操作可能修改了 `correct_count` 等字段。

```python
# ✅ 修复后
state["status"] = "completed"
state["session_count_today"] = state.get("session_count_today", 0) + 1  # 唯一一次
save_state(state)

# ... 计算正确率、发送QQ完成报告、同步GitHub ...

# 第二处只保留 save_state，去掉 session_count_today 自增
state["status"] = "completed"
# session_count_today 已在上面加过一次，这里不再重复加
save_state(state)
```

**错误定级：** 中等。不影响答题正确性和错题本，但会导致每日第二场完全跳过。用户感知强烈（「为什么晚上没有推送」）。

**教训：** 同一函数中对同一个状态字段的两次自增，间隔间距达25行，中间夹杂了IO操作（网络请求、子进程调用），容易遗漏。Review时注意函数尾部是否有对头部已操作过的字段重复处理。

**教训：** 持久化的 toggle 状态没有 session 边界。`_load_toggle_state()` 和 `_save_toggle_state()` 假设"桥接重启后恢复最近状态"是安全的，但忽略了"桥接一直运行，新旧 session 的 toggle 会混合"这个场景。持久化文件要么加 session ID/日期标记，要么在新 session 开始时主动清除。

**关联故障链：** §2️⃣3️⃣（引入 toggle_state.json）→ §2️⃣4️⃣（scan_recent_toggles 时间过滤缺失）→ §2️⃣5️⃣（processed 去重拦截）→ §3️⃣4️⃣（跨 session 污染，当前）。这一系列 bug 的共同根源：**持久化状态没有 session 隔离机制**。

#### 4️⃣0️⃣ 多选收到单选答案 → 拒绝并提示用户重试（2026-07-22 新增防护）

**现象：** 用户多选正确答案 A,B,D，但被记录为答错。实际原因是 toggle 状态丢失导致 submit 时只提交了单个选项（如 "A"）。

**防护（`cmd_process_answer` 中新增）：**

```python
# 在 check_answer 之前添加
if q.get("type") == 2 and len(user_answer.strip().replace(",", "").replace(" ", "")) <= 1:
    print(f"[Guard] ⚠️ 多选Q{question_index}收到单选项'{user_answer}'，拒绝")
    _send_qq_c2c_message(
        f"⚠️ 第{question_index}题是多选题\n"
        f"你只提交了「{user_answer}」，请用 toggle 勾选全部正确选项后点击「提交」。\n"
        f"（可能是按钮状态掉了，重新 toggle 一下即可）"
    )
    return
```

**原理：** 多选题的 toggle+submit 流程正常应产生 `"A,B,D"`（多个选项，含逗号）。如果只有一个字母的答案直接到达 `process-answer`，说明 toggle 状态丢失（submit 时 pop 到空集后的残缺结果，或单选框的 `quiz:N:X` 被错误路由到 toggle 流程）。此时直接拒绝，不会记入错题本。

**为什么不改桥接而在 process-answer 拦截：** 桥接可能在任何时刻重启、异常或丢 toggle 状态，这些都在桥接侧无法可靠预防。process-answer 是最后一道防线——无论因为什么原因进来的残缺答案，都在这层拦截。

#### 4️⃣2️⃣ 按钮回调反馈出现字面量 `\\n`（2026-07-26 修复）

**现象：** QQ 收到的错题反馈类似：
```text
❌ 第47题 答错了\\n✅ 正确答案：...\\n📖 ...
```
消息没有换行，而是把 `\\n` 原样显示出来。

**根因：** 按钮桥接使用的反馈路径把字符串写成了 `"\\\\n".join(parts)`。Python 中 `\\\\n` 表示两个普通字符（反斜杠和 n），不会被解释为换行；正确写法是 `"\\n".join(parts)`。

**修复：** 检查所有反馈分支（直接 `process-answer`、主循环待处理答案、主循环轮询答案）都使用真正的换行符：
```python
_send_qq_c2c_message("\\n".join(fb_parts))
```

**验证：** 不能只看源码渲染后的视觉效果；用 `repr()` 检查源码字符串转义层级，并用 `python3 -m py_compile` 验证语法。修改共享发送代码时避免无上下文的 `replace_all`，否则可能把完成报告的 `lines` 误改成不存在的 `fb_parts`；修复后应再次搜索全部 `join(fb_parts)` 和 `join(lines)` 调用。

#### 4️⃣1️⃣ `scan_recent_toggles` lookback 从 120s 提升到 600s（2026-07-21 修复）

**现象：** 桥接重启后，用户的多选题 toggle 记录丢失，submit 提示「无 toggle 记录」。120 秒的回扫窗口对多选题不够——用户可能花 1-5 分钟仔细阅读和思考。

**修复：** 两处 `lookback_seconds` 都改为 600：

```python
# 默认参数
def scan_recent_toggles(path: str, lookback_seconds: int = 600):
# 调用处
scan_recent_toggles(GATEWAY_LOG, lookback_seconds=600)
```

**影响：** 桥接重启后最多能恢复 10 分钟内的 toggle 事件。对超过 10 分钟的多选题思考仍不够，但更长的时间会增加误恢复旧 session toggle 的风险（跨 session 污染）。10 分钟是当前窗口内合理的折中。

**注意：** 如果用户思考多选超过 10 分钟（通常不会，每题限时通常≤5 分钟），toggle 仍可能丢失。在第 4️⃣0️⃣ 条的防护下，用户会收到 QQ 提示并重新 toggle，不会误判入错题本。

### v2.0 → v3.0 回退说明

| 特性 | v2.0（已废弃） | v3.0（当前） |
|------|---------------|-------------|
| 发题方式 | 一次发完50题 | 发一题等一题 |
| 答案处理 | 看门狗cron每分钟轮询 | cmd_quiz内联处理 |
| 超时行为 | 无超时（异步） | 600秒/题，超时保存进度 |
| 用户反馈 | 一题答完看不到反馈，只能看下一题按钮 | 答完即出✅/❌+讲解 |
| 依赖组件 | cmd_quiz + cmd_process_answer + 看门狗cron | 只有cmd_quiz |
| 跨日答题 | ✅ 支持 | ✅ 支持（保留） |
| 冷启动续答 | 无需处理（异步） | 启动时检查 pending 按钮答案 |

### 数据文件说明

| 路径 | 结构 | 用途 |
|------|------|------|
| `~/.hermes/driving-test/quiz_state.json` | `{today, status, questions[], current_index, correct_count, total_asked}` | 答题进度 |
| `~/.hermes/driving-test/button_answer.json` | `{question_index, answer, mode}` | ⚠️ 桥接守护进程写入（不是 scripts/driving-quiz/ 下！） |
| `~/.hermes/driving-test/wrong.json` | `[{id, question, answer, answer_text, explain, count, last_wrong}]` | 错题本，按错误次数排序 |
| `~/.hermes/driving-test/correct.json` | `[id1, id2, ...]` | 已答对题库（用于去重） |
| `~/.hermes/driving-test/quiz_stats.json` | `{version, lifetime_answered_total, created_at, updated_at, migration_source}` | 历史累计有效作答次数的唯一主统计源；原子写入，与当前轮次和正确题集合分离 |
| `~/.hermes/driving-test/correct_questions_lifetime.json` | `{"total": N}` | 旧格式，仅供首次迁移兼容，禁止继续作为主统计源 |

> **路径陷阱**：`driving-quiz.py` 中 `BUTTON_ANSWER_FILE = os.path.join(BASE, "button_answer.json")` 而 `BASE = "~/.hermes/driving-test"`。
> 旧文档和 `quiz-answer-watchdog.py` 中使用的是 `~/.hermes/scripts/driving-quiz/button_answer.json`，两个路径**不匹配**。
> 2026-07-14 的桥接脚本使用 `~/.hermes/driving-test/button_answer.json`，与主脚本一致。

## 参考案例
- `references/quiz-interruption-debug-20260707.md` — v1.0同步轮询故障完整调查
- `references/multiselect-correct-but-marked-wrong-20260721.md` — 多选「答对了但判错」诊断路径：toggle 状态丢失排查

## 关联文件
- 脚本入口: `~/.hermes/scripts/driving-quiz.py`
- cron推题: `114af54bf5ec` (0 7,19 * * *, agent模式, 串行轮询)
- 参考: `references/quiz-interruption-debug-20260707.md`
- 参考: `references/wrong-answer-example-20260707.md`
- 参考: `references/quiz-serial-mode-revert-20260708.md`
- 参考: `references/standalone-open-source-project-20260708.md`
- 参考: `references/toggle-state-cross-session-pollution-20260718.md` — toggle_state.json 跨 session 污染
- 参考: `references/quiz-silent-death-20260718.md` — 后台脚本静默死亡 + cron agent 忽略 [SILENT]
- 参考: `references/bridge-gateway-log-sync-loss-20260719.md` — 桥接进程活着但不处理按钮点击
- 参考: `references/cumulative-progress-reset-20260724.md` — 刷完一轮误清空 `correct_questions.json` 的修复记录
- `references/lifetime-answer-counter-20260724.md` — 累计作答、唯一答对、当前轮次、每日状态的拆分设计；迁移、幂等计数与验证清单
- `references/duplicate-push-rule-audit-20260726.md` — 审计科目一 Cron/桥接/主循环重复推题：识别双发送者与选择单一架构
- `references/bridge-false-alive-heartbeat-20260726.md` — bridge PID 存活但卡在旧日志 EOF：inode、心跳、持久日志与 watchdog 自动恢复
