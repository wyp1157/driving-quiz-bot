# ⏰ Cron 调度设置

本系统设计为每天自动运行两场刷题。如果你使用 Hermes Agent，可以配置两个 cron job 实现自动化。

## 1️⃣ 每日刷题 Cron

```bash
hermes cron create \
  --name "科目一每日刷题" \
  --schedule "0 7,19 * * *" \
  --prompt '执行 python3 scripts/driving-quiz.py quiz 50，然后简洁地汇报关键信息（发送了多少题、答对/答错数、正确率）。如果脚本输出 TIMEOUT 则说明用户没来得及答，不要报错。' \
  --deliver "origin"
```

**参数说明：**
- `schedule: "0 7,19 * * *"` — 每天 7:00 和 19:00 各执行一场
- `deliver: "origin"` — 结果发回当前会话
- 脚本内部有 `session_count_today` 计数器，每日最多跑 2 场，不会超量

## 2️⃣ 独立 Cron（不使用 Hermes Agent）

如果你不用 Hermes Agent，直接用系统 crontab：

```bash
# 每天 7:00 和 19:00 执行
0 7,19 * * * cd /path/to/driving-quiz-bot && python3 scripts/driving-quiz.py quiz 50 >> data/cron.log 2>&1
```

## 3️⃣ 手动触发

```bash
# 一场50题
python3 scripts/driving-quiz.py quiz 50

# 一场20题（短线快速）
python3 scripts/driving-quiz.py quiz 20

# 查看状态
python3 scripts/driving-quiz.py status
```

## ⚡ 断点续答

如果用户没有及时答题导致脚本超时退出：

1. 脚本自动保存进度到 `quiz_state.json`
2. 状态保持 `status: in_progress`
3. 下次 cron 触发时自动检测并续答
4. 续答从上次中断的题目继续，不重复已答题

```json
// quiz_state.json 续答时状态示例
{
  "today": "2026-07-08",
  "status": "in_progress",
  "current_index": 17,
  "correct_count": 12,
  "total_asked": 15
}
```

下次 cron 进入时检测到 `status == "in_progress"`，自动从第 18 题继续。

## 🧹 同步记录到 Git（可选）

如果你想同步答题记录到 GitHub：

```bash
# 创建同步脚本
cat > scripts/sync-records.sh << 'EOF'
#!/bin/bash
REPO_DIR="$HOME/driving-quiz-records"
DATA_DIR="./data"
cp "$DATA_DIR/wrong_questions.json" "$REPO_DIR/"
cp "$DATA_DIR/correct_questions.json" "$REPO_DIR/"
cp "$DATA_DIR/quiz_state.json" "$REPO_DIR/"
cd "$REPO_DIR"
git add -A
git commit -m "📊 驾考记录同步 $(date)"
git push origin main
EOF
chmod +x scripts/sync-records.sh

# 添加到 cron
# 每 4 小时同步一次
echo "0 */4 * * * cd /path/to/driving-quiz-bot && bash scripts/sync-records.sh" >> crontab
```
