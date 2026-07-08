# 🐛 常见问题排查

## 1️⃣ 点了按钮没反应

### 原因A：脚本已超时退出（最常见）
你点按钮时，脚本已经因为等待超时退出了。

**表现：** 按钮点击后无任何反馈

**原因：** 每道题最多等 30 分钟（1800秒），超时后脚本保存进度退出

**解决方法：**
- 等待下次 cron 触发（每天 7:00/19:00），脚本会续答
- 或手动运行：
  ```bash
  python3 scripts/driving-quiz.py quiz 50
  ```
- 下次注意在 30 分钟内答题即可

### 原因B：多选 Toggle/Submit 竞态
用户点 Submit 后，又（无意中）点了一个 Toggle 按钮，导致答案文件被覆盖为 `mode: "toggle"`。

**表现：** 多选提交后没有反馈，像被"吞"了

**排查：** 检查 `button_answer.json` 的内容
```bash
cat data/button_answer.json
# 如果 mode 是 "toggle" 而不是 "submit"，那就是被 toggle 覆盖了
```

**修复（2026-07-08）：** Gateway 增加保护逻辑：Toggle 处理前检查该题是否已有 submit 记录，有则忽略后续 Toggle。

### 原因C：题号不匹配
Gateway 写入的 `question_index` 和脚本轮询时 `current_index+1` 不同。

**表现：** 看到 `button_answer.json` 但脚本不处理

**排查：** 
```bash
# 检查按钮文件
cat data/button_answer.json
# 检查状态文件
python3 scripts/driving-quiz.py status
```

**原因：** 可能是旧题答题的残留答案，也可能是网络延迟导致按钮回调晚到

**行为：** 脚本会自动删除不匹配的按钮文件，属于正常行为

## 2️⃣ 多选提交后被判错（明明选对了）

**现象：** 多选题选对了正确答案，系统却提示错误并记入错题本

**根因（2026-07-08 修复）：** `check_answer` 函数比较答案时只去掉了空格，没去掉逗号：

```python
# 错误代码（已修复前）
correct = q["answer"].upper().replace(" ", "")   # "A,C" → "A,C"（逗号还在！）
user = user_answer.upper().replace(" ", "")        # "AC"（网关已排序）

# 比较: "A,C" != "AC" → False ❌
```

**修复：**
```python
# 正确代码
correct = q["answer"].upper().replace(" ", "").replace(",", "")  # "A,C" → "AC"
user = user_answer.upper().replace(" ", "").replace(",", "").strip()
# 比较: "AC" == "AC" → True ✅
```

**验证：** 更新脚本后重新跑题，多选不再误判。

## 3️⃣ 脚本发题了但收不到QQ消息

### 原因A：QQ Token 过期或被限流
QQ Bot API 的 `access_token` 有效期 2 小时，脚本每次发消息会重新获取。

**排查：**
```bash
python3 scripts/driving-quiz.py status 2>&1
# 看是否有 [Token Error] 或 [Send Error]
```

### 原因B：QQ 机器人未上线
去 QQ 开放平台（https://q.qq.com）检查机器人状态是否在运营中。

### 原因C：用户 OpenID 配置错误
检查 `.env` 中的 `QQ_USER_OPENID` 是否正确：
```bash
grep QQ_USER_OPENID .env
```

## 4️⃣ 每日刷题只跑了一场

**默认限制：** 每日最多 2 场

**检查当前场次：**
```bash
python3 scripts/driving-quiz.py status
# 会显示 session_count_today
```

**强制重开：**
```bash
python3 scripts/driving-quiz.py reset
```

**修改上限：**
在 `driving-quiz.py` 中找到：
```python
if sessions_today >= 2:  # 改这个数字
```
改为你想要的每日上限。

## 5️⃣ Cron 没触发

### 使用 Hermes Agent Cron
```bash
# 查看 cron 状态
hermes cron list | grep 科目一

# 检查 last_status
# 如果是 error → 查看日志
```

### 使用系统 crontab
```bash
# 检查 crontab
crontab -l

# 查看日志
tail -f data/cron.log
```

## 6️⃣ 题库加载失败

**现象：** `FileNotFoundError` 或 `JSONDecodeError`

**排查：**
```bash
# 检查题库路径
ls -la data/questions.json

# 检查文件是否为有效 JSON
python3 -c "import json; json.load(open('data/questions.json'))"
```

**题库格式参考：**
```json
[
  {
    "id": "unique_id",
    "question": "题目文本",
    "answer": "A",
    "type": 1,
    "itemsDescArray": ["选项1", "选项2", "选项3", "选项4"],
    "itemsTitleArray": ["A", "B", "C", "D"],
    "url": "图片URL（可选）",
    "explain": "解析（可选）"
  }
]
```

`type` 字段：1=单选题，2=多选题，3=判断题

## 7️⃣ 图片无法发送

**原因A：** 图片 URL 失效
题库中的图片链接可能已经过期或需要鉴权。

**解决方法：** 脚本会跳过图片继续发题，不影响答题。

**原因B：** QQ Bot 上传失败
图片 > 25MB 会被跳过（驾考题图通常很小，不太可能）。

## 8️⃣ 脚本运行时 Ctrl+C 中断

**行为：** 当前进度保存到 `quiz_state.json`，下次运行自动续答。

**安全关闭：** 直接 Ctrl+C 没问题，不会丢数据。
