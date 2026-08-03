# 🤖 QQ Bot Gateway 适配

## 概述

QQ Bot 的内联键盘（Inline Keyboard）回调需要 Gateway 层处理。本系统使用 `button_answer.json` 文件作为 Gateway 和脚本之间的 IPC 通道。

## 回调数据流

```
QQ Bot 用户点击按钮
    │
    ▼
QQ Bot 服务器 → Webhook → Gateway
    │
    ▼
Gateway 解析 callback_data
    │
    ├─ 回调格式: quiz:<action>:<value>
    │
    ├─ 单选:    quiz:5:A          → 直接写入 button_answer.json
    ├─ 多选toggle: quiz:toggle_5:A → 维护 toggle 状态集
    └─ 多选submit: quiz:submit_5   → 合并排序 → 写入 button_answer.json
    │
    ▼
脚本轮询线程 (每1.5s) → 读取 → 处理 → 删除
```

## Callback Data 协议

### 单选题
```
quiz:5:A
  ^   ^ ^
  │   │ └─ 选项字母 (A/B/C/D)
  │   └─── 题号（从1开始）
  └─────── 固定前缀
```

**处理：** 直接写答案文件，`mode: "answer"`

### 判断题
```
quiz:5:A   (A=正确)
quiz:5:B   (B=错误)
```

**处理：** 同单选题

### 多选题 — Toggle
```
quiz:toggle_5:A
  ^   ^       ^
  │   │       └─ 选项字母
  │   └─────── toggle_题号
  └─────────── 固定前缀
```

**处理：**
1. 查找该题号的 toggle 状态集
2. 如果字母已在状态集 → 移除（取消勾选）
3. 如果字母不在状态集 → 添加（勾选）
4. 写入答案文件，`mode: "toggle"`（脚本会忽略 toggle 状态的答案，只接受 submit）
5. **注意：** 如果该题已有 submit 记录，Toggle 应被忽略（防止 submit 后被 toggle 覆盖）

### 多选题 — Submit
```
quiz:submit_5
  ^   ^      ^
  │   │      └─ 无额外参数
  │   └────── submit_题号
  └────────── 固定前缀
```

**处理：**
1. 查找该题号的 toggle 状态集
2. 如果 toggle 集为空 → 忽略（没有选中任何选项）
3. 合并选项字母，`sorted()` 排序 → 如 "AC"
4. 写入答案文件，`mode: "submit"`
5. 清除该题的 toggle 状态集（防止重复提交）

## 按钮键盘构建

脚本中生成键盘 JSON，发送到 QQ Bot API 时附带在消息中。

### 单选题键盘
每行 2 个按钮，带选项文本摘要：
```json
{
  "content": {
    "rows": [
      {
        "buttons": [
          {"id": "q_0_A", "render_data": {"label": "A 双手握稳转向盘", "style": 1}, "action": {"type": 1, "data": "quiz:1:A"}},
          {"id": "q_0_B", "render_data": {"label": "B 迅速转向调整", "style": 1}, "action": {"type": 1, "data": "quiz:1:B"}}
        ]
      },
      {
        "buttons": [
          {"id": "q_0_C", "render_data": {"label": "C 逐渐降低车速", "style": 1}, "action": {"type": 1, "data": "quiz:1:C"}},
          {"id": "q_0_D", "render_data": {"label": "D 急踏制动踏板", "style": 1}, "action": {"type": 1, "data": "quiz:1:D"}}
        ]
      }
    ]
  }
}
```

`visited_label` 必须与原 `label` 保持一致。QQ 客户端可能把按钮显示为“已访问”后不再触发第二次点击，导致反选失效；多选按钮的选择/取消由后端 toggle 状态集处理。
```json
{
  "content": {
    "rows": [
      {
        "buttons": [
          {"id": "q_0_A", "render_data": {"label": "⬜ A 双手握稳", "visited_label": "⬜ A 双手握稳", "style": 1}, "action": {"type": 1, "data": "quiz:toggle_1:A"}},
          {"id": "q_0_B", "render_data": {"label": "⬜ B 迅速转向", "visited_label": "⬜ B 迅速转向", "style": 1}, "action": {"type": 1, "data": "quiz:toggle_1:B"}}
        ]
      },
      {
        "buttons": [
          {"id": "q_0_C", "render_data": {"label": "⬜ C 逐渐降低", "visited_label": "⬜ C 逐渐降低", "style": 1}, "action": {"type": 1, "data": "quiz:toggle_1:C"}},
          {"id": "q_0_D", "render_data": {"label": "⬜ D 急踏制动", "visited_label": "⬜ D 急踏制动", "style": 1}, "action": {"type": 1, "data": "quiz:toggle_1:D"}}
        ]
      },
      {
        "buttons": [
          {"id": "submit_0", "render_data": {"label": "📋 提交答案", "visited_label": "已提交", "style": 1}, "action": {"type": 1, "data": "quiz:submit_1"}}
        ]
      }
    ]
  }
}
```

### 判断题键盘
```json
{
  "content": {
    "rows": [
      {
        "buttons": [
          {"id": "q_0_A", "render_data": {"label": "A. 正确", "style": 1}, "action": {"type": 1, "data": "quiz:1:A"}},
          {"id": "q_0_B", "render_data": {"label": "B. 错误", "style": 1}, "action": {"type": 1, "data": "quiz:1:B"}}
        ]
      }
    ]
  }
}
```

## Gateway 处理逻辑（伪代码）

```python
def handle_quiz_button(callback_data, user_openid):
    """
    处理 QQ Bot 按钮回调
    callback_data: 如 "quiz:5:A" / "quiz:toggle_5:A" / "quiz:submit_5"
    """
    if not callback_data.startswith("quiz:"):
        return  # 不是答题回调

    parts = callback_data.split(":")
    # parts[0] = "quiz"
    # parts[1] = action (如 "5" / "toggle_5" / "submit_5")
    # parts[2] = value (可选)

    action_part = parts[1]

    # --- 单题/判断题 ---
    if action_part.isdigit() and len(parts) >= 3:
        # 格式: quiz:5:A
        q_num = int(action_part)
        answer = parts[2].upper()
        write_button_answer(q_num, answer, mode="answer")
        return

    # --- 多选 Toggle ---
    if action_part.startswith("toggle_"):
        q_num = int(action_part.replace("toggle_", ""))
        letter = parts[2].upper()

        # 检查该题是否已有 submit 记录（避免 submit 后被 toggle 覆盖）
        if has_submit_for(q_num):
            return

        # 更新 toggle 状态集（取反）
        toggle_state = get_toggle_state(user_openid, q_num)
        if letter in toggle_state:
            toggle_state.remove(letter)
        else:
            toggle_state.add(letter)
        save_toggle_state(user_openid, q_num, toggle_state)

        # 写入 IPC（mode=toggle，脚本会忽略）
        answer_str = "".join(sorted(toggle_state)) or "EMPTY"
        write_button_answer(q_num, answer_str, mode="toggle")
        return

    # --- 多选 Submit ---
    if action_part.startswith("submit_"):
        q_num = int(action_part.replace("submit_", ""))
        toggle_state = get_and_clear_toggle_state(user_openid, q_num)

        if not toggle_state:
            return  # 没选任何选项

        # 排序去重，消除顺序影响
        answer_str = "".join(sorted(toggle_state))
        write_button_answer(q_num, answer_str, mode="submit")
        return
```

## 按钮文件 IPC

```python
def write_button_answer(q_num, answer_str, mode="answer"):
    """写入按钮答案文件"""
    data = {
        "question_index": q_num,
        "answer": answer_str,
        "mode": mode,
        "timestamp": time.time()
    }
    with open(BUTTON_ANSWER_FILE, "w") as f:
        json.dump(data, f)
```

脚本端轮询读取（每 1.5 秒）：
```python
def _check_button_answer_file():
    if not os.path.exists(BUTTON_ANSWER_FILE):
        return None
    
    data = json.load(open(BUTTON_ANSWER_FILE))
    
    # 拒绝 toggle 中间状态
    if data.get("mode") == "toggle":
        return None
    
    # 验证题号匹配
    idx = state["current_index"]
    if data["question_index"] != idx + 1:
        os.remove(BUTTON_ANSWER_FILE)
        return None
    
    # 有效答案
    os.remove(BUTTON_ANSWER_FILE)
    return {"answer": data["answer"], "question_index": data["question_index"]}
```

## 注意
- `button_answer.json` 是临时 IPC 文件，每次读取后立即删除
- 多选的 toggle 模式文件被脚本忽略（`mode == "toggle"` → `return None`），只有 submit 模式才被处理
- 题号不匹配的旧答案会自动清除，不会影响当前答题
