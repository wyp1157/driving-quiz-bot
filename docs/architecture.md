# 🏗 系统架构详解

## 整体架构

```
┌──────────────┐     ┌──────────────┐     ┌────────────────┐
│   Cron Job   │────▶│ Hermes Agent │────▶│ driving-quiz.py│
│  0 7,19 * * *│     │  (or crontab)│     │  (核心脚本)    │
└──────────────┘     └──────────────┘     └───────┬────────┘
                                                  │
                    ┌──────────────────────────────┼─────────────┐
                    │                   ┌──────────▼──────────┐  │
                    │                   │   QQ Bot API        │  │
                    │                   │  (消息+按钮+图片)   │  │
                    │                   └──────────┬──────────┘  │
                    │                              │             │
                    │                   ┌──────────▼──────────┐  │
                    │                   │  用户QQ对话框        │  │
                    │                   │  点击按钮答题        │  │
                    │                   └──────────┬──────────┘  │
                    │                              │             │
                    │    ┌─────────────────────────┼─────────┐   │
                    │    │   Gateway 回调链路       │         │   │
                    │    │  ┌──────────────────────▼──────┐  │   │
                    │    │  │  button_answer.json (IPC)   │  │   │
                    │    │  │  {question_index, answer,   │  │   │
                    │    │  │   mode: "answer"/"submit"/  │  │   │
                    │    │  │          "toggle"}          │  │   │
                    │    │  └─────────────────────────────┘  │   │
                    │    └───────────────────────────────────┘   │
                    └────────────────────────────────────────────┘

                    ┌─────────────────────────────────────────┐
                    │           数据文件系统                    │
                    │  ┌──────────────┐  ┌──────────────────┐ │
                    │  │ quiz_state   │  │ questions.json  │ │
                    │  │ (当前进度)    │  │ (题库)          │ │
                    │  ├──────────────┤  ├──────────────────┤ │
                    │  │ wrong_       │  │ correct_        │ │
                    │  │ questions    │  │ questions       │ │
                    │  │ (错题本)      │  │ (已答对)        │ │
                    │  └──────────────┘  └──────────────────┘ │
                    └─────────────────────────────────────────┘
```

## 核心设计原则

### 1️⃣ 串行答题（Serial Flow）
发一题 → 等一题 → 判对错 → 出反馈 → 发下一题

**为什么要串行？**
- v1.0 一次性发 50 题 → 用户被按钮淹没，体验差
- v2.0 异步解耦 + 看门狗轮询 → 答案处理延迟大，用户看不到反馈
- v3.0（当前）回归串行 → 每题即时反馈，用户注意力集中

```
v3.0 单题生命周期:
┌──────────┐   ┌──────────┐   ┌──────────┐   ┌──────────┐
│  发送题目  │──▶│  等待回答 ├──▶│  判对错   │──▶│  出反馈   │
│  + 按钮    │   │  轮询IPC  │   │  check_  │   │  QQ消息   │
│  + 图片    │   │ 最多30分  │   │  answer()│   │  +讲解    │
└──────────┘   └──────────┘   └──────────┘   └──────────┘
                                              │
                                              ▼
                                       ┌──────────┐
                                       │ 下一题   │
                                       │ 或完成   │
                                       └──────────┘
```

### 2️⃣ 文件级 IPC（按钮回调机制）
QQ Bot 按钮回调 → Gateway 解析 → 写入 `button_answer.json` → 脚本轮询读取

```
用户点击按钮
    │
    ▼
QQ Bot 发送 Callback 到 Gateway
    │
    ▼
Gateway 解析 callback_data:
  - 单选: "quiz:5:A" → 直接写入 IPC
  - 多选toggle: "quiz:toggle_5:A" → 更新 toggle 状态集
  - 多选submit: "quiz:submit_5" → 合并 toggle 集, 排序, 写入 IPC
    │
    ▼
按钮答案文件 (button_answer.json):
{
  "question_index": 5,
  "answer": "AC",
  "mode": "submit"
}
    │
    ▼
脚本 polling 循环 (每1.5秒):
_check_button_answer_file() 读取 → 删除 → 处理
```

### 3️⃣ 断点续答
脚本不是一直运行的 — 它只在 cron 触发时启动。用户在脚本运行期间答题。

如果用户没及时答题（超时）：
1. 脚本保存 `quiz_state.json`，设置 `status: in_progress`
2. 记录 `current_index`（答到第几题了）
3. 退出

下次 cron 触发：
1. 检测到 `status == in_progress`
2. 从 `current_index` 继续发题
3. 优先检查 `button_answer.json` 是否有遗留答案

**跨日支持**：`load_state()` 保留 `in_progress` 状态跨日。

### 4️⃣ 多选题交互流程

```
多选题键盘:
┌─────────────────────────┐
│ [⬜ A 双手握稳转向盘]     │
│ [⬜ B 迅速转向调整]       │
│ [⬜ C 逐渐降低车速]       │
│ [⬜ D 急踏制动踏板减速]   │
│ [📋 提交答案]            │
└─────────────────────────┘

用户交互:
1. 点击 A → A 变 ✅A（toggle on）
2. 点击 C → C 变 ✅C（toggle on）
3. 点击 📋 提交答案 → 网关排序答案 → "AC" → 写入 IPC
4. 脚本收到 → 检查 → 反馈

排序保证：网关收到 submit 后对 toggle 集做 sorted()
"A,C" 和 "C,A" 都会变成 "AC" → 消除顺序影响
```

### 5️⃣ 每日多场控制

```python
# 每日场次计数器
if state["status"] == "completed" and state["today"] == today:
    sessions_today = state.get("session_count_today", 0)
    if sessions_today >= 2:
        print("今日两场已全部完成，跳过")
        return
    # 允许开新场
    state["session_count_today"] = sessions_today  # 继承

# 一场完成时：
state["session_count_today"] += 1
```

## 状态流转图

```
                        ┌─────────────┐
                        │   pending    │
                        │   (未答题)    │
                        └──────┬──────┘
                               │ 新选题
                               ▼
                        ┌─────────────┐
                   ┌───▶│ in_progress  │◀────────┐
                   │    │  (答题中)     │         │
                   │    └──────┬──────┘         │
                   │           │                │
                   │    ┌──────┴──────┐         │
                   │    │ 逐题循环     │         │
                   │    │ 发→等→判→反  │         │
                   │    └──────┬──────┘         │
                   │           │                │
                   │    ┌──────┴──────┐         │
                   │    │ 超时?       │         │
                   │    ├──是→保存进度→┘        │
                   │    └──否→继续     │        │
                   │           │                │
                   │           ▼                │
                   │    ┌─────────────┐         │
                   │    │ 全部答完?    │         │
                   │    ├──是────────┐│         │
                   │    └────────────┘│         │
                   │                  │         │
                   │                  ▼         │
                   │         ┌─────────────┐    │
                   │         │  completed   │────┘
                   │         │ (已完成)     │
                   │         └──────┬──────┘
                   │                │
                   │         ┌──────┴──────┐
                   │         │ session_    │
                   │         │ count < 2?  │
                   │         ├──是→可再开一场
                   │         └──否→今日结束
                   │
                   └──── 下次 cron 续答 ────┘
```

## 数据文件格式

### quiz_state.json
```json
{
  "today": "2026-07-08",
  "status": "in_progress",
  "questions": [...],
  "current_index": 17,
  "correct_count": 12,
  "total_asked": 15,
  "session_count_today": 1
}
```

### wrong_questions.json
```json
[
  {
    "id": "question_uuid",
    "question": "题目文本",
    "answer": "A,B,C",
    "answer_text": "选项文本",
    "explain": "解析",
    "count": 3,
    "last_wrong": "2026-07-08 20:26:09"
  }
]
```

### correct_questions.json
```json
["id1", "id2", "id3", ...]
```

### button_answer.json
```json
{
  "question_index": 26,
  "answer": "AC",
  "mode": "submit"
}
```

## 技术栈

| 组件 | 技术选型 |
|------|---------|
| 运行时 | Python 3.11+（stdlib only） |
| 消息通道 | QQ Bot API（C2C + Markdown + 内联键盘） |
| 调度 | Hermes Agent Cron / 系统 crontab |
| 数据存储 | 本地 JSON 文件 |
| IPC | 文件系统（button_answer.json） |
| 图片处理 | 下载 → Base64 → QQ Bot 文件上传 |
| 同步（可选） | git push（答题记录同步） |
