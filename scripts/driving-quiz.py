#!/usr/bin/env python3
"""
🚗 科目一驾考刷题机器人 — 核心脚本
QQ Bot 串行答题 + 错题本 + 断点续答

用法:
  python3 driving-quiz.py quiz 50         # 开始一场50题刷题
  python3 driving-quiz.py status           # 查看状态
  python3 driving-quiz.py wrong            # 查看错题本
  python3 driving-quiz.py reset            # 重置今日状态

数据文件约定 (可通过环境变量覆盖):
  QUIZ_STATE_FILE      → quiz_state.json
  WRONG_FILE           → wrong_questions.json
  CORRECT_FILE         → correct_questions.json
  QUESTIONS_FILE       → data/questions.json
  BUTTON_ANSWER_FILE   → data/button_answer.json

环境变量:
  QQ_APP_ID            # QQ Bot AppID
  QQ_CLIENT_SECRET     # QQ Bot ClientSecret
  QQ_USER_OPENID       # 目标用户 OpenID
"""

import os, sys, json, time, random, datetime
from urllib.request import Request, urlopen
from urllib.error import HTTPError, URLError
import base64, http.client, ssl
from pathlib import Path

# ── 配置 ─────────────────────────────────────────────────
BASE_DIR = Path(__file__).resolve().parent.parent / "data"
BASE_DIR.mkdir(exist_ok=True)

QQ_APP_ID = os.environ.get("QQ_APP_ID", "")
QQ_CLIENT_SECRET = os.environ.get("QQ_CLIENT_SECRET", "")
QQ_USER_OPENID = os.environ.get("QQ_USER_OPENID", "")

QUESTIONS_FILE = os.environ.get("QUESTIONS_FILE", str(BASE_DIR / "questions.json"))
STATE_FILE = os.environ.get("STATE_FILE", str(BASE_DIR / "quiz_state.json"))
WRONG_FILE = os.environ.get("WRONG_FILE", str(BASE_DIR / "wrong_questions.json"))
CORRECT_FILE = os.environ.get("CORRECT_FILE", str(BASE_DIR / "correct_questions.json"))
BUTTON_ANSWER_FILE = os.environ.get("BUTTON_ANSWER_FILE", str(BASE_DIR / "button_answer.json"))
WRONG_TXT = os.environ.get("WRONG_TXT", str(BASE_DIR / "wrong_questions.txt"))

MAX_QUESTIONS_PER_SESSION = 50
DEFAULT_POLL_TIMEOUT = 1800  # 每题最多等30分钟
DAILY_MAX_SESSIONS = 2

# ── QQ Bot API ──────────────────────────────────────────
QQ_API_BASE = "https://api.q.qq.com"
SSL_CTX = ssl.create_default_context()

def get_access_token():
    """获取 QQ Bot access_token"""
    url = f"{QQ_API_BASE}/v2.0/token"
    data = json.dumps({
        "app_id": QQ_APP_ID,
        "client_secret": QQ_CLIENT_SECRET,
        "grant_type": "client_credentials"
    }).encode()
    req = Request(url, data=data, headers={"Content-Type": "application/json"})
    try:
        resp = urlopen(req, context=SSL_CTX, timeout=10)
        result = json.loads(resp.read())
        if "access_token" in result:
            return result["access_token"]
        print(f"[Token Error] {result.get('msg', result)}")
        return None
    except Exception as e:
        print(f"[Token Exception] {e}")
        return None

def send_qq_message(token, content, keyboard=None, msg_id=None):
    """发送 QQ Bot C2C 消息"""
    url = f"{QQ_API_BASE}/v2.0/users/{QQ_USER_OPENID}/messages"
    body = {
        "content": content,
        "msg_type": 1,
        "markdown": content,
        "keyboard": keyboard or {"content": {"rows": []}}
    }
    if msg_id:
        body["msg_id"] = msg_id
    req = Request(url, data=json.dumps(body).encode(),
                  headers={"Content-Type": "application/json",
                           "Authorization": f"Bearer {token}"})
    try:
        resp = urlopen(req, context=SSL_CTX, timeout=15)
        return json.loads(resp.read())
    except HTTPError as e:
        err = e.read().decode()
        print(f"[Send Error] HTTP {e.code}: {err[:200]}")
        return None
    except Exception as e:
        print(f"[Send Exception] {e}")
        return None

def upload_image(token, image_path):
    """上传图片到 QQ Bot，返回 image_info"""
    url = f"{QQ_API_BASE}/v2.0/users/{QQ_USER_OPENID}/files"
    with open(image_path, "rb") as f:
        image_data = f.read()
    body = {
        "file_type": 1,
        "srv_send_msg": False,
        "file_data": base64.b64encode(image_data).decode()
    }
    req = Request(url, data=json.dumps(body).encode(),
                  headers={"Content-Type": "application/json",
                           "Authorization": f"Bearer {token}"})
    try:
        resp = urlopen(req, context=SSL_CTX, timeout=30)
        result = json.loads(resp.read())
        return result
    except Exception as e:
        print(f"[Upload Error] {e}")
        return None

def send_media_message(token, image_info):
    """发送图片消息"""
    url = f"{QQ_API_BASE}/v2.0/users/{QQ_USER_OPENID}/messages"
    body = {
        "msg_type": 7,
        "media": image_info,
        "msg_type": 7,
    }
    req = Request(url, data=json.dumps(body).encode(),
                  headers={"Content-Type": "application/json",
                           "Authorization": f"Bearer {token}"})
    try:
        resp = urlopen(req, context=SSL_CTX, timeout=15)
        return json.loads(resp.read())
    except Exception as e:
        print(f"[Media Error] {e}")
        return None

# ── 题库 ─────────────────────────────────────────────────
def load_questions():
    """加载题库"""
    if not os.path.exists(QUESTIONS_FILE):
        print(f"[Error] 题库文件不存在: {QUESTIONS_FILE}")
        sys.exit(1)
    with open(QUESTIONS_FILE, "r", encoding="utf-8") as f:
        data = json.load(f)
    if isinstance(data, dict):
        data = data.get("data", data.get("questions", list(data.values())[0]))
    if not isinstance(data, list):
        print("[Error] 题库格式无效，期望 JSON 数组")
        sys.exit(1)
    return data

def filter_valid_questions(questions):
    """过滤有效题目（必须有题干和答案）"""
    valid = []
    for q in questions:
        if q.get("question") and q.get("answer") and q.get("itemsTitleArray"):
            valid.append(q)
    return valid

def pick_questions(questions, count, wrong_questions, correct_questions):
    """
    选题策略：
    - 优先抽错题本中的题目（约 30%）
    - 再抽未答过的新题
    - 排除已答对的
    """
    correct_ids = correct_questions if isinstance(correct_questions, list) else []
    wrong_ids = {w["id"] for w in wrong_questions} if isinstance(wrong_questions, list) else set()

    # 可选题：不是已答对的
    pool = [q for q in questions if q.get("id") not in correct_ids]
    if not pool:
        pool = questions  # 全部答完了，重新轮

    # 错题优先
    wrong_pool = [q for q in pool if q.get("id") in wrong_ids]
    new_pool = [q for q in pool if q.get("id") not in wrong_ids]

    selected = []
    wrong_quota = min(count // 3, len(wrong_pool))
    selected += random.sample(wrong_pool, min(wrong_quota, len(wrong_pool)))
    remaining = count - len(selected)
    if remaining > 0 and new_pool:
        selected += random.sample(new_pool, min(remaining, len(new_pool)))

    random.shuffle(selected)
    return selected[:count]

# ── 状态管理 ─────────────────────────────────────────────

def load_state():
    """加载答题状态"""
    if os.path.exists(STATE_FILE):
        with open(STATE_FILE, "r", encoding="utf-8") as f:
            return json.load(f)
    return {"today": "", "status": "pending", "questions": [], "current_index": 0,
            "correct_count": 0, "total_asked": 0, "session_count_today": 0}

def save_state(state):
    """保存答题状态"""
    with open(STATE_FILE, "w", encoding="utf-8") as f:
        json.dump(state, f, ensure_ascii=False, indent=2)

def load_wrong():
    """加载错题本"""
    if os.path.exists(WRONG_FILE):
        with open(WRONG_FILE, "r", encoding="utf-8") as f:
            return json.load(f)
    return []

def save_wrong(wrong):
    """保存错题本"""
    with open(WRONG_FILE, "w", encoding="utf-8") as f:
        json.dump(wrong, f, ensure_ascii=False, indent=2)

def load_correct():
    """加载已答对列表"""
    if os.path.exists(CORRECT_FILE):
        with open(CORRECT_FILE, "r", encoding="utf-8") as f:
            return json.load(f)
    return []

def save_correct(correct):
    """保存已答对列表"""
    with open(CORRECT_FILE, "w", encoding="utf-8") as f:
        json.dump(correct, f, ensure_ascii=False, indent=2)

def add_to_wrong(q, wrong_list):
    """添加到错题本"""
    qid = q.get("id", "")
    for w in wrong_list:
        if w["id"] == qid:
            w["count"] = w.get("count", 0) + 1
            w["last_wrong"] = datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")
            return
    wrong_list.append({
        "id": qid,
        "question": q["question"],
        "answer": q["answer"],
        "answer_text": q.get("itemsDescArray", []),
        "explain": q.get("explain", q.get("answerSkillExplain", "")),
        "count": 1,
        "last_wrong": datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    })

def remove_from_wrong(qid, wrong_list):
    """答对后从错题本移除"""
    for i, w in enumerate(wrong_list):
        if w["id"] == qid:
            wrong_list.pop(i)
            return

# ── 答案比较 ─────────────────────────────────────────────

def check_answer(q, user_answer):
    """
    检查答案是否正确。
    标准化处理：去空格、去逗号、排序、大写。
    """
    correct = q["answer"].upper().replace(" ", "").replace(",", "")
    user = user_answer.upper().replace(" ", "").replace(",", "")

    # 多选题需要排序后比较
    type_field = q.get("type", 1)
    if type_field == 2:  # 多选
        correct = "".join(sorted(correct))
        user = "".join(sorted(user))

    return correct == user

# ── 键盘构建 ─────────────────────────────────────────────

def build_keyboard(q, q_num, is_wrong_review=False):
    """
    构建 QQ Bot 内联键盘
    q_num: 当前题号（从1开始，用于回调数据）
    """
    type_field = q.get("type", 1)
    options = q.get("itemsTitleArray", ["A", "B", "C", "D"])
    descs = q.get("itemsDescArray", [])

    if is_wrong_review:
        return None  # 错题回顾不需要答题按钮

    rows = []

    if type_field == 2:
        # 多选题：Toggle + Submit
        for i in range(0, len(options), 2):
            row_buttons = []
            for j in range(2):
                idx = i + j
                if idx >= len(options):
                    break
                letter = options[idx]
                desc = descs[idx] if idx < len(descs) else ""
                label = f"⬜ {letter} {desc}"[:40]
                row_buttons.append({
                    "id": f"toggle_{q_num}_{letter}",
                    "render_data": {"label": label, "visited_label": f"✅ {letter} {desc}"[:40], "style": 1},
                    "action": {"type": 2, "data": f"quiz:toggle_{q_num}:{letter}", "permission": {"type": 2}}
                })
            rows.append({"buttons": row_buttons})
        # 提交按钮
        rows.append({
            "buttons": [{
                "id": f"submit_{q_num}",
                "render_data": {"label": "📋 提交答案", "visited_label": "已提交", "style": 1},
                "action": {"type": 2, "data": f"quiz:submit_{q_num}", "permission": {"type": 2}}
            }]
        })
    elif type_field == 3:
        # 判断题
        rows.append({
            "buttons": [
                {"id": f"q_{q_num}_A", "render_data": {"label": "A. 正确", "style": 1},
                 "action": {"type": 2, "data": f"quiz:{q_num}:A", "permission": {"type": 2}}},
                {"id": f"q_{q_num}_B", "render_data": {"label": "B. 错误", "style": 1},
                 "action": {"type": 2, "data": f"quiz:{q_num}:B", "permission": {"type": 2}}}
            ]
        })
    else:
        # 单选题
        for i in range(0, len(options), 2):
            row_buttons = []
            for j in range(2):
                idx = i + j
                if idx >= len(options):
                    break
                letter = options[idx]
                desc = descs[idx] if idx < len(descs) else ""
                label = f"{letter} {desc}"[:40]
                row_buttons.append({
                    "id": f"q_{q_num}_{letter}",
                    "render_data": {"label": label, "style": 1},
                    "action": {"type": 2, "data": f"quiz:{q_num}:{letter}", "permission": {"type": 2}}
                })
            rows.append({"buttons": row_buttons})

    return {"content": {"rows": rows}}

# ── IPC: 按钮答案文件 ────────────────────────────────────

def _write_button_answer(q_num, answer_str, mode="answer"):
    """写入按钮答案到 IPC 文件"""
    data = {
        "question_index": q_num,
        "answer": answer_str,
        "mode": mode,
        "timestamp": time.time()
    }
    tmp = BUTTON_ANSWER_FILE + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(data, f)
    os.replace(tmp, BUTTON_ANSWER_FILE)

def _read_button_answer():
    """读取按钮答案 IPC 文件"""
    if not os.path.exists(BUTTON_ANSWER_FILE):
        return None
    try:
        with open(BUTTON_ANSWER_FILE, "r", encoding="utf-8") as f:
            data = json.load(f)
        # 只接受 submit 和 answer 模式
        if data.get("mode") in ("submit", "answer"):
            return data
        return None
    except:
        return None

def _clear_button_answer():
    """清除按钮答案文件"""
    if os.path.exists(BUTTON_ANSWER_FILE):
        os.remove(BUTTON_ANSWER_FILE)
    tmp = BUTTON_ANSWER_FILE + ".tmp"
    if os.path.exists(tmp):
        os.remove(tmp)

# ── 题目展示 ─────────────────────────────────────────────

def format_question(q, q_num, total, is_multi=False):
    """格式化题目文本"""
    type_name = {1: "【单选题】", 2: "【多选题】", 3: "【判断题】"}
    q_type = type_name.get(q.get("type", 1), "【单选题】")
    options = q.get("itemsTitleArray", [])
    descs = q.get("itemsDescArray", [])
    lines = [f"📝 {q_type} 第 {q_num}/{total} 题"]
    if q.get("question"):
        lines.append(f"\n{q['question']}")
    if options and descs:
        for o, d in zip(options, descs):
            lines.append(f"\n{o}. {d}")
    elif options:
        for o in options:
            lines.append(f"\n{o}.")
    return "\n".join(lines)

def format_answer_feedback(q, correct, user_answer):
    """格式化答案反馈"""
    answer_text = q.get("itemsDescArray", [])
    try:
        idx = ord(q["answer"].upper()) - ord("A")
        correct_text = answer_text[idx] if idx < len(answer_text) else ""
    except:
        correct_text = ""

    lines = []
    if correct:
        lines.append("✅ **回答正确！**")
        lines.append(f"\n正确答案：**{q['answer']}** {correct_text}")
    else:
        lines.append("❌ **回答错误**")
        lines.append(f"\n你的答案：{user_answer}")
        lines.append(f"\n正确答案：**{q['answer']}** {correct_text}")
        explain = q.get("explain", q.get("answerSkillExplain", ""))
        if explain and explain != "暂无解析":
            lines.append(f"\n💡 {explain}")
    return "\n".join(lines)

def format_wrong_review(wrong_list, count=5):
    """格式化错题回顾"""
    if not wrong_list:
        return "🎉 没有错题，继续保持！"
    sorted_w = sorted(wrong_list, key=lambda x: x.get("count", 1), reverse=True)[:count]
    lines = [f"📖 **错题回顾**（高频前{len(sorted_w)}）\n"]
    for i, w in enumerate(sorted_w, 1):
        lines.append(f"### {i}）{w.get('question', '')[:60]}")
        lines.append(f"**正确答案：**{w['answer']} | **错误{w.get('count',1)}次**")
    return "\n".join(lines)

# ── 图片处理 ─────────────────────────────────────────────

def download_image(url):
    """下载题目图片到临时文件"""
    if not url:
        return None
    tmp_dir = Path(BASE_DIR) / "tmp_images"
    tmp_dir.mkdir(exist_ok=True)
    fname = f"q_img_{int(time.time())}_{random.randint(1000,9999)}.jpg"
    fpath = tmp_dir / fname
    try:
        req = Request(url, headers={"User-Agent": "Mozilla/5.0"})
        resp = urlopen(req, context=SSL_CTX, timeout=15)
        with open(fpath, "wb") as f:
            f.write(resp.read())
        # 清理旧图片文件（超过50个时清理最老的）
        files = sorted(tmp_dir.glob("*.jpg"), key=os.path.getmtime)
        while len(files) > 50:
            files[0].unlink()
            files = sorted(tmp_dir.glob("*.jpg"), key=os.path.getmtime)
        return str(fpath)
    except Exception as e:
        print(f"[Download Image Error] {url[:50]}: {e}")
        return None

# ── 核心里程 ─────────────────────────────────────────────

def run_quiz_session(count=50):
    """串行答题主流程"""
    token = get_access_token()
    if not token:
        print("[Error] 无法获取 QQ Bot access_token，请检查 QQ_APP_ID 和 QQ_CLIENT_SECRET")
        sys.exit(1)

    state = load_state()
    today = datetime.date.today().isoformat()

    # 清除旧按钮答案
    _clear_button_answer()

    # 每日场次限制
    if state.get("status") == "completed" and state.get("today") == today:
        sessions_today = state.get("session_count_today", 0)
        if sessions_today >= DAILY_MAX_SESSIONS:
            print(f"[Skip] 今日 {DAILY_MAX_SESSIONS} 场已全部完成")
            return

    # 续答或新场次
    if state.get("status") == "in_progress" and state.get("today") == today:
        print(f"[Resume] 检测到进行中的场次，从第 {state['current_index'] + 1} 题续答")
        questions = state.get("questions", [])
    else:
        # 新场次
        all_questions = filter_valid_questions(load_questions())
        wrong_list = load_wrong()
        correct_list = load_correct()
        questions = pick_questions(all_questions, count, wrong_list, correct_list)

        state = {
            "today": today,
            "status": "in_progress",
            "questions": [{"id": q.get("id", ""), "type": q.get("type", 1)} for q in questions],
            "current_index": 0,
            "correct_count": 0,
            "total_asked": 0,
            "session_count_today": state.get("session_count_today", 0)
        }

    all_qs = load_questions()
    q_map = {q.get("id", ""): q for q in all_qs}
    wrong_list = load_wrong()
    correct_list = load_correct()

    # 通知开始
    send_qq_message(token,
        f"📚 **驾考刷题开始**\n今日第 {state['session_count_today'] + 1} 场\n"
        f"目标：{len(questions)} 题\n开始时间：{datetime.datetime.now().strftime('%H:%M')}")

    while state["current_index"] < len(questions):
        idx = state["current_index"]
        q_meta = questions[idx]
        q = q_map.get(q_meta["id"])
        if not q:
            state["current_index"] += 1
            continue

        q_num = idx + 1
        total = len(questions)

        # 发送题目
        msg = format_question(q, q_num, total)
        keyboard = build_keyboard(q, q_num)
        send_qq_message(token, msg, keyboard)

        # 发送图片（如果有）
        img_url = q.get("url", q.get("coverUrl", ""))
        if img_url:
            local_img = download_image(img_url)
            if local_img:
                img_info = upload_image(token, local_img)
                if img_info:
                    send_media_message(token, img_info)

        # 等待答案
        answer = poll_answer(token, q_num)
        if answer is None:
            # 超时
            print(f"[Timeout] 第 {q_num} 题超时，保存进度")
            save_state(state)
            send_qq_message(token, f"⏰ 第 {q_num} 题等待超时，进度已保存，下次继续")
            return

        # 判断对错
        user_ans = answer.get("answer", "").upper().strip()
        is_correct = check_answer(q, user_ans)

        # 反馈
        feedback = format_answer_feedback(q, is_correct, user_ans)
        send_qq_message(token, feedback)

        # 更新数据
        if is_correct:
            state["correct_count"] += 1
            if q_meta["id"] in correct_list:
                correct_list.append(q_meta["id"])
            save_correct(correct_list)
            # 如果这是错题本里的题，移除
            remove_from_wrong(q_meta["id"], wrong_list)
            save_wrong(wrong_list)
        else:
            add_to_wrong(q, wrong_list)
            save_wrong(wrong_list)

        state["total_asked"] += 1
        state["current_index"] += 1
        save_state(state)

        # 短暂间隔
        time.sleep(1)

    # 完成
    state["status"] = "completed"
    state["session_count_today"] = state.get("session_count_today", 0) + 1
    save_state(state)

    # 汇总报告
    rate = (state["correct_count"] / state["total_asked"] * 100) if state["total_asked"] > 0 else 0
    summary = (
        f"🎉 **本场完成！**\n"
        f"答题：{state['total_asked']} 题\n"
        f"正确：{state['correct_count']} 题\n"
        f"正确率：{rate:.1f}%\n"
        f"错题：{state['total_asked'] - state['correct_count']} 题"
    )
    send_qq_message(token, summary)

    # 错题回顾
    wrong_list = load_wrong()
    review = format_wrong_review(wrong_list)
    send_qq_message(token, review)

    print(f"[Done] 本场完成！正确率 {rate:.1f}%")

def poll_answer(token, q_num, timeout=DEFAULT_POLL_TIMEOUT):
    """
    轮询等待用户按钮答案
    每 1.5 秒检查一次按钮 IPC 文件
    返回 {"answer": "A", "question_index": 5} 或 None（超时）
    """
    start = time.time()
    while time.time() - start < timeout:
        data = _read_button_answer()
        if data:
            if data.get("question_index") == q_num:
                _clear_button_answer()
                return data
            else:
                # 题号不匹配，是旧答案，清除
                _clear_button_answer()
        time.sleep(1.5)
    return None

# ── 命令行接口 ───────────────────────────────────────────

def cmd_status():
    """查看今日答题状态"""
    state = load_state()
    wrong = load_wrong()
    correct = load_correct()
    today = datetime.date.today().isoformat()

    print("📊 **答题状态**\n")
    print(f"今日日期: {today}")
    print(f"状态: {state.get('status', 'pending')}")
    print(f"今日场次: {state.get('session_count_today', 0)}/{DAILY_MAX_SESSIONS}")

    if state.get("today") == today and state.get("status") in ("in_progress", "completed"):
        total = len(state.get("questions", []))
        current = state.get("current_index", 0)
        correct_cnt = state.get("correct_count", 0)
        asked = state.get("total_asked", 0)
        print(f"题目进度: {current}/{total}")
        print(f"已答题: {asked} 题")
        print(f"正确数: {correct_cnt} 题")
        if asked > 0:
            print(f"正确率: {correct_cnt / asked * 100:.1f}%")

    print(f"\n错题本: {len(wrong)} 题")
    print(f"已答对: {len(correct)} 题")

def cmd_wrong():
    """导出错题本"""
    wrong = load_wrong()
    if not wrong:
        print("🎉 错题本为空！")
        return
    sorted_w = sorted(wrong, key=lambda x: x.get("count", 1), reverse=True)
    lines = [f"📖 **错题本**（共 {len(sorted_w)} 题）\n"]
    for i, w in enumerate(sorted_w, 1):
        lines.append(f"{i}. {w.get('question', '')}")
        lines.append(f"   答案: {w['answer']} | 错误 {w.get('count', 1)} 次")
        lines.append("")
    with open(WRONG_TXT, "w", encoding="utf-8") as f:
        f.write("\n".join(lines))
    print("\n".join(lines))
    print(f"\n[导出] {WRONG_TXT}")

def cmd_reset(all_flag=False):
    """重置状态"""
    state = {"today": "", "status": "pending", "questions": [], "current_index": 0,
             "correct_count": 0, "total_asked": 0, "session_count_today": 0}
    save_state(state)
    if all_flag:
        save_wrong([])
        save_correct([])
        print("[Reset] 状态、错题本、已答对记录已全部清空")
    else:
        print("[Reset] 今日答题状态已重置")

def cmd_bypass():
    """Cron 前置检查：如果今日已完成两场则返回 PASS"""
    state = load_state()
    today = datetime.date.today().isoformat()
    if state.get("status") == "completed" and state.get("today") == today:
        sessions = state.get("session_count_today", 0)
        if sessions >= DAILY_MAX_SESSIONS:
            print("PASS")
            return
    print("CONTINUE")

def cmd_check_button():
    """检查按钮答案（调试用）"""
    data = _read_button_answer()
    if data:
        print(json.dumps(data, ensure_ascii=False, indent=2))
    else:
        print("No button answer found")

def cmd_process_answer(q_num, answer):
    """处理按钮答案（网关调用）"""
    _write_button_answer(int(q_num), answer, mode="submit")
    print(f"[OK] 已写入答案: 题号 {q_num} = {answer}")

def cmd_send():
    """发送当前题目（调试用）"""
    state = load_state()
    if state.get("status") != "in_progress":
        print("[Error] 没有进行中的答题")
        return
    idx = state["current_index"]
    questions = state.get("questions", [])
    if idx >= len(questions):
        print("[Error] 已全部答完")
        return
    all_qs = load_questions()
    q_map = {q.get("id", ""): q for q in all_qs}
    q = q_map.get(questions[idx].get("id", ""))
    if not q:
        print("[Error] 题目未找到")
        return
    token = get_access_token()
    if not token:
        return
    msg = format_question(q, idx + 1, len(questions))
    keyboard = build_keyboard(q, idx + 1)
    send_qq_message(token, msg, keyboard)
    print(f"[Send] 已发送第 {idx + 1} 题")

def cmd_poll(timeout=DEFAULT_POLL_TIMEOUT):
    """轮询等待按钮答案（调试用）"""
    state = load_state()
    q_num = state.get("current_index", 0) + 1
    token = get_access_token()
    result = poll_answer(token, q_num, timeout)
    if result:
        print(f"[Answer] {json.dumps(result, ensure_ascii=False)}")
    else:
        print("[Timeout] 未收到答案")

# ── 入口 ─────────────────────────────────────────────────

def main():
    if len(sys.argv) < 2:
        print(__doc__)
        sys.exit(1)

    cmd = sys.argv[1]

    if cmd == "quiz":
        count = int(sys.argv[2]) if len(sys.argv) > 2 else MAX_QUESTIONS_PER_SESSION
        run_quiz_session(count)
    elif cmd in ("start",):
        count = int(sys.argv[2]) if len(sys.argv) > 2 else MAX_QUESTIONS_PER_SESSION
        run_quiz_session(count)
    elif cmd == "status":
        cmd_status()
    elif cmd == "wrong":
        cmd_wrong()
    elif cmd in ("correct", "corrected"):
        correct = load_correct()
        print(f"📊 已答对: {len(correct)} 题")
    elif cmd == "reset":
        cmd_reset(all_flag=len(sys.argv) > 2 and sys.argv[2] == "all")
    elif cmd == "bypass":
        cmd_bypass()
    elif cmd == "check-button":
        cmd_check_button()
    elif cmd == "process-answer":
        if len(sys.argv) >= 4:
            cmd_process_answer(sys.argv[2], sys.argv[3])
        else:
            print("Usage: process-answer <q_num> <answer>")
    elif cmd == "send":
        cmd_send()
    elif cmd in ("poll",):
        timeout = int(sys.argv[2]) if len(sys.argv) > 2 else DEFAULT_POLL_TIMEOUT
        cmd_poll(timeout)
    elif cmd in ("answer",):
        if len(sys.argv) >= 3:
            cmd_process_answer(0, sys.argv[2])
        else:
            print("Usage: answer <answer>")
    else:
        print(f"Unknown command: {cmd}")
        sys.exit(1)

if __name__ == "__main__":
    main()
