#!/usr/bin/env python3
"""
科目一驾考刷题机器人（独立版）

这个脚本是 QQ Bot 驾考刷题系统的单文件版本，目标是：

1. 不依赖 Hermes 私有路径或 Hermes 代码。
2. 所有敏感值都从环境变量读取。
3. 保留原始功能：
   - 串行刷题：发题 -> 等待按钮答案 -> 判题 -> 反馈 -> 下一题
   - 状态查看、错题本、已答对进度
   - 按钮轮询与异步答案处理
   - 多选题“勾选 + 提交”键盘
   - QQ Bot 图片上传与消息发送
   - 每日两场会话上限
   - 超时断点续答
   - 可选 GitHub 同步脚本

设计说明：
- 本脚本只使用 Python 标准库。
- 默认数据目录为脚本同级的 `./data/`，可以通过环境变量 BASE 覆盖。
- QQ Bot 凭证必须由环境变量提供：QQ_APP_ID、QQ_CLIENT_SECRET、QQ_USER_OPENID。
- 按钮答案文件默认使用 `./data/button_answer.json`，可以通过环境变量覆盖。

支持的环境变量：
- QQ_APP_ID
- QQ_CLIENT_SECRET
- QQ_USER_OPENID
- BASE
- QUESTIONS_FILE
- STATE_FILE
- WRONG_FILE
- CORRECT_FILE
- BUTTON_ANSWER_FILE
- QUIZ_COUNT
- POLL_TIMEOUT
- SYNC_SCRIPT / DRIVING_QUIZ_SYNC_SCRIPT

中文注释尽量解释清楚架构，方便后续维护。
"""

from __future__ import annotations

import argparse
import base64
import json
import os
import random
import subprocess
import sys
import time
import urllib.error
import urllib.request
from datetime import date, datetime
from pathlib import Path
from typing import Any, Optional


# ---------------------------------------------------------------------------
# 环境与路径
# ---------------------------------------------------------------------------

SCRIPT_PATH = Path(__file__).resolve() if "__file__" in globals() else Path.cwd() / "driving-quiz.py"
SCRIPT_DIR = SCRIPT_PATH.parent


def _load_dotenv_file(path: Path) -> None:
    """加载简单的 .env 文件。

    说明：
    - 这是一个非常轻量的实现，只解析 `KEY=VALUE`。
    - 已存在的环境变量不会被覆盖。
    - 目的只是让脚本在本地更容易直接运行；并不依赖 Hermes。
    """

    if not path.exists() or not path.is_file():
        return

    try:
        with path.open("r", encoding="utf-8") as f:
            for raw_line in f:
                line = raw_line.strip()
                if not line or line.startswith("#") or "=" not in line:
                    continue
                key, value = line.split("=", 1)
                key = key.strip()
                value = value.strip().strip('"').strip("'")
                if key and key not in os.environ:
                    os.environ[key] = value
    except OSError:
        # .env 只是可选项，读取失败不影响主流程
        pass


# 先尝试加载常见 .env 文件，方便本地独立运行。
_load_dotenv_file(SCRIPT_DIR / ".env")
_load_dotenv_file(Path.cwd() / ".env")


def _resolve_path(raw: Optional[str], default: str | Path) -> Path:
    """把环境变量中的路径解析为绝对路径。

    规则：
    - 空值则使用默认值。
    - 相对路径优先按脚本目录解析，保证脚本可从任意 cwd 运行。
    - 默认值也会落在脚本目录下，避免产生 .hermes 专用路径。
    """

    base = Path(default)
    if raw:
        p = Path(raw).expanduser()
        if not p.is_absolute():
            p = (SCRIPT_DIR / p).resolve()
        return p
    if not base.is_absolute():
        base = (SCRIPT_DIR / base).resolve()
    return base


def _ensure_parent_dir(path: Path) -> None:
    """确保路径的父目录存在。"""

    path.parent.mkdir(parents=True, exist_ok=True)


# 基础目录：默认 ./data/，但这里按脚本目录解析，避免 CWD 不同带来歧义。
BASE = _resolve_path(os.getenv("BASE"), "data")
QUESTIONS_FILE = _resolve_path(os.getenv("QUESTIONS_FILE"), BASE / "questions.json")
STATE_FILE = _resolve_path(os.getenv("STATE_FILE"), BASE / "quiz_state.json")
WRONG_FILE = _resolve_path(os.getenv("WRONG_FILE"), BASE / "wrong_questions.json")
CORRECT_FILE = _resolve_path(os.getenv("CORRECT_FILE"), BASE / "correct_questions.json")
BUTTON_ANSWER_FILE = _resolve_path(os.getenv("BUTTON_ANSWER_FILE"), BASE / "button_answer.json")
WRONG_TEXT_FILE = _resolve_path(None, BASE / "wrong_questions.txt")

DEFAULT_QUIZ_COUNT = int(os.getenv("QUIZ_COUNT", "20"))
DEFAULT_POLL_TIMEOUT = int(os.getenv("POLL_TIMEOUT", "1800"))


# ---------------------------------------------------------------------------
# QQ Bot 相关
# ---------------------------------------------------------------------------


def _require_env(name: str, hint: str) -> str:
    """读取必需环境变量；缺失时抛出友好异常。"""

    value = os.getenv(name, "").strip()
    if not value:
        raise RuntimeError(
            f"缺少必需环境变量 {name}。{hint}"
        )
    return value


def _qq_config() -> tuple[str, str, str]:
    """返回 QQ Bot 运行所需的三元组配置。"""

    app_id = _require_env(
        "QQ_APP_ID",
        "请先导出 QQ_APP_ID（QQ 机器人 AppID）。"
    )
    client_secret = _require_env(
        "QQ_CLIENT_SECRET",
        "请先导出 QQ_CLIENT_SECRET（QQ 机器人 ClientSecret）。"
    )
    openid = _require_env(
        "QQ_USER_OPENID",
        "请先导出 QQ_USER_OPENID（目标接收用户的 OpenID）。"
    )
    return app_id, client_secret, openid


def _get_qq_token() -> str:
    """向 QQ Bot 平台申请 access token。"""

    app_id, client_secret, _ = _qq_config()
    url = "https://bots.qq.com/app/getAppAccessToken"
    payload = json.dumps({"appId": app_id, "clientSecret": client_secret}).encode("utf-8")
    req = urllib.request.Request(url, data=payload, headers={"Content-Type": "application/json"})

    last_err: Exception | None = None
    for attempt in range(2):
        try:
            with urllib.request.urlopen(req, timeout=15) as resp:
                data = json.loads(resp.read().decode("utf-8"))
                token = data.get("access_token", "")
                if not token:
                    raise RuntimeError(f"QQ 返回中缺少 access_token: {data}")
                return token
        except Exception as exc:  # noqa: BLE001 - 这里需要捕获网络/JSON/HTTP 多种异常
            last_err = exc
            if attempt == 0:
                print(f"[QQ Token Retry] {exc}", file=sys.stderr)
                time.sleep(1)

    raise RuntimeError(f"获取 QQ Token 失败：{last_err}")


def _send_qq_c2c_message(text: str, keyboard: dict | None = None, file_info: str | None = None) -> bool:
    """向 QQ 私聊发送 Markdown 消息。

    注意：
    - 这个接口保留原脚本的 Markdown 格式。
    - 如传入 file_info，会走图文混排的消息类型。
    """

    _, _, openid = _qq_config()
    token = _get_qq_token()
    url = f"https://api.sgroup.qq.com/v2/users/{openid}/messages"

    body: dict[str, Any] = {"content": text}
    if file_info:
        body["msg_type"] = 7
        body["markdown"] = {"content": text}
        body["media"] = {"file_info": file_info}
    else:
        body["msg_type"] = 2
        body["markdown"] = {"content": text}

    if keyboard:
        body["keyboard"] = keyboard

    req = urllib.request.Request(
        url,
        data=json.dumps(body).encode("utf-8"),
        headers={
            "Content-Type": "application/json",
            "Authorization": f"QQBot {token}",
        },
    )

    try:
        with urllib.request.urlopen(req, timeout=15) as resp:
            data = json.loads(resp.read().decode("utf-8"))
            return bool(data.get("id"))
    except Exception as exc:  # noqa: BLE001
        print(f"[QQ Send Error] {exc}", file=sys.stderr)
        return False


# ---------------------------------------------------------------------------
# 键盘构建：单选 / 多选 / 判断题
# ---------------------------------------------------------------------------


def _build_single_choice_keyboard(question_index: int, titles: list[str], items: list[str] | None = None) -> dict:
    """构建单选题按钮键盘。"""

    rows: list[dict[str, Any]] = []
    for i in range(0, len(titles), 2):
        buttons: list[dict[str, Any]] = []
        for letter in titles[i:i + 2]:
            label = letter
            if items and letter in titles:
                idx = titles.index(letter)
                desc = items[idx][:10] if idx < len(items) else ""
                label = f"{letter} {desc}" if desc else letter
            buttons.append({
                "id": f"q_{question_index}_{letter}",
                "render_data": {
                    "label": label,
                    "visited_label": f"✓ {letter}",
                    "style": 1,
                },
                "action": {
                    "type": 1,
                    "data": f"quiz:{question_index + 1}:{letter}",
                    "unsupport_tips": "请回复答案字母",
                    "permission": {"type": 2},
                },
            })
        rows.append({"buttons": buttons})
    return {"content": {"rows": rows}}


def _build_multi_choice_keyboard(question_index: int, titles: list[str], items: list[str] | None = None) -> dict:
    """构建多选题按钮键盘。

    说明：
    - 按钮采用“勾选/取消勾选 + 提交答案”的交互方式。
    - 这部分只是键盘展示结构；真正答案仍由 button_answer.json 传入。
    """

    rows: list[dict[str, Any]] = []
    for i in range(0, len(titles), 2):
        buttons: list[dict[str, Any]] = []
        for letter in titles[i:i + 2]:
            label = f"⬜ {letter}"
            if items and letter in titles:
                idx = titles.index(letter)
                desc = items[idx][:8] if idx < len(items) else ""
                label = f"⬜ {letter} {desc}" if desc else f"⬜ {letter}"
            buttons.append({
                "id": f"q_{question_index}_{letter}",
                "render_data": {
                    "label": label,
                    "visited_label": f"✅ {letter}",
                    "style": 1,
                },
                "action": {
                    "type": 1,
                    "data": f"quiz:toggle_{question_index + 1}:{letter}",
                    "unsupport_tips": "请回复答案字母",
                    "permission": {"type": 2},
                },
            })
        rows.append({"buttons": buttons})

    rows.append({
        "buttons": [{
            "id": f"submit_{question_index}",
            "render_data": {
                "label": "📋 提交答案",
                "visited_label": "已提交",
                "style": 1,
            },
            "action": {
                "type": 1,
                "data": f"quiz:submit_{question_index + 1}",
                "unsupport_tips": "请回复字母组合答案",
                "permission": {"type": 2},
            },
        }]
    })
    return {"content": {"rows": rows}}


def _build_judge_keyboard(question_index: int) -> dict:
    """构建判断题按钮键盘。"""

    return {
        "content": {
            "rows": [
                {
                    "buttons": [
                        {
                            "id": f"q_{question_index}_A",
                            "render_data": {"label": "A. 正确", "visited_label": "✓ A. 正确", "style": 1},
                            "action": {"type": 1, "data": f"quiz:{question_index + 1}:A", "unsupport_tips": "请回复A或B", "permission": {"type": 2}},
                        },
                        {
                            "id": f"q_{question_index}_B",
                            "render_data": {"label": "B. 错误", "visited_label": "✓ B. 错误", "style": 1},
                            "action": {"type": 1, "data": f"quiz:{question_index + 1}:B", "unsupport_tips": "请回复A或B", "permission": {"type": 2}},
                        },
                    ]
                }
            ]
        }
    }


# ---------------------------------------------------------------------------
# 图片上传
# ---------------------------------------------------------------------------


def _download_and_upload_image(image_url: str, srv_send_msg: bool = False) -> str | None:
    """下载题目图片并上传到 QQ Bot，返回 file_info。

    参数：
    - image_url: 题目图片 URL
    - srv_send_msg: True 时，QQ 侧会直接把图片发到对话框
    """

    try:
        req = urllib.request.Request(
            image_url,
            headers={"User-Agent": "Mozilla/5.0 (compatible; driving-quiz/1.0)"},
        )
        with urllib.request.urlopen(req, timeout=15) as resp:
            image_data = resp.read()
    except Exception as exc:  # noqa: BLE001
        print(f"[Image Download Error] {exc}", file=sys.stderr)
        return None

    if len(image_data) > 25 * 1024 * 1024:
        print(f"[Image Too Large] {len(image_data)} bytes", file=sys.stderr)
        return None

    try:
        token = _get_qq_token()
        _, _, openid = _qq_config()
        url = f"https://api.sgroup.qq.com/v2/users/{openid}/files"
        body = {
            "file_type": 1,
            "file_data": base64.b64encode(image_data).decode("utf-8"),
            "srv_send_msg": srv_send_msg,
        }
        req = urllib.request.Request(
            url,
            data=json.dumps(body).encode("utf-8"),
            headers={
                "Content-Type": "application/json",
                "Authorization": f"QQBot {token}",
            },
            method="POST",
        )
        with urllib.request.urlopen(req, timeout=30) as resp:
            data = json.loads(resp.read().decode("utf-8"))
            file_info = data.get("file_info", "")
            if file_info:
                print(f"[Upload OK] file_info={file_info[:30]}...")
            return file_info or None
    except Exception as exc:  # noqa: BLE001
        print(f"[Image Upload Error] {exc}", file=sys.stderr)
        return None


def _send_question_image_to_qq(image_url: str) -> bool:
    """上传题目图片并发送到 QQ 对话框。"""

    file_info = _download_and_upload_image(image_url, srv_send_msg=True)
    if not file_info:
        print("[Image] 发图失败", file=sys.stderr)
        return False
    print("[Image] ✅ 图片已发到QQ")
    return True


# ---------------------------------------------------------------------------
# 数据存取
# ---------------------------------------------------------------------------


def _default_state() -> dict[str, Any]:
    """返回一个最小可用的状态结构。"""

    today = str(date.today())
    return {
        "today": today,
        "status": "pending",
        "questions": [],
        "current_index": 0,
        "correct_count": 0,
        "total_asked": 0,
        "session_count_today": 0,
    }


def _normalize_state(state: dict[str, Any]) -> dict[str, Any]:
    """补齐旧版本状态文件中缺失的字段。"""

    merged = _default_state()
    merged.update(state or {})
    return merged


def load_questions() -> list[dict[str, Any]]:
    """读取题库 JSON。"""

    if not QUESTIONS_FILE.exists():
        raise RuntimeError(f"题库文件不存在：{QUESTIONS_FILE}")
    try:
        with QUESTIONS_FILE.open("r", encoding="utf-8") as f:
            data = json.load(f)
    except json.JSONDecodeError as exc:
        raise RuntimeError(f"题库文件 JSON 解析失败：{QUESTIONS_FILE} ({exc})") from exc
    if not isinstance(data, list):
        raise RuntimeError(f"题库格式不正确：{QUESTIONS_FILE} 顶层必须是 list")
    return data


def filter_questions_for_region(questions: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """默认只保留全国题和四川题，避免混入地域题。"""

    allowed_regions = {"", "0", "510100"}
    filtered = [q for q in questions if str(q.get("regionCode", "")) in allowed_regions]
    return filtered or questions


def load_state() -> dict[str, Any]:
    """读取答题状态。

    说明：
    - 如果当天已经有进行中的任务，跨日时保留 `in_progress`，方便断点续答。
    - 如果不是进行中状态，跨日会自动回到 `pending`，并把当天标记刷新。
    - `session_count_today` 在新的一天会归零，避免 2 场上限跨天串号。
    """

    if not STATE_FILE.exists():
        return _default_state()

    try:
        with STATE_FILE.open("r", encoding="utf-8") as f:
            state = json.load(f)
    except json.JSONDecodeError as exc:
        raise RuntimeError(f"状态文件 JSON 解析失败：{STATE_FILE} ({exc})") from exc

    state = _normalize_state(state)
    today = str(date.today())
    if state.get("today") != today:
        if state.get("status") == "in_progress":
            # 允许跨日续答：保留进行中的答题，只刷新日期标记。
            state["today"] = today
        else:
            # 非进行中的状态：直接视作新一天，重置会话计数。
            state = _default_state()
    else:
        # 同一天时，保证字段完整。
        state.setdefault("session_count_today", 0)

    return state


def save_state(state: dict[str, Any]) -> None:
    """保存答题状态。"""

    _ensure_parent_dir(STATE_FILE)
    with STATE_FILE.open("w", encoding="utf-8") as f:
        json.dump(state, f, ensure_ascii=False, indent=2)


def load_wrong() -> list[dict[str, Any]]:
    """读取错题本。"""

    if not WRONG_FILE.exists():
        return []
    try:
        with WRONG_FILE.open("r", encoding="utf-8") as f:
            data = json.load(f)
    except json.JSONDecodeError as exc:
        raise RuntimeError(f"错题文件 JSON 解析失败：{WRONG_FILE} ({exc})") from exc
    return data if isinstance(data, list) else []


def save_wrong(wrong: list[dict[str, Any]]) -> None:
    """保存错题本。"""

    _ensure_parent_dir(WRONG_FILE)
    with WRONG_FILE.open("w", encoding="utf-8") as f:
        json.dump(wrong, f, ensure_ascii=False, indent=2)


def load_correct() -> list[str]:
    """读取已答对题目 ID 列表。"""

    if not CORRECT_FILE.exists():
        return []
    try:
        with CORRECT_FILE.open("r", encoding="utf-8") as f:
            data = json.load(f)
    except json.JSONDecodeError as exc:
        raise RuntimeError(f"正确题文件 JSON 解析失败：{CORRECT_FILE} ({exc})") from exc
    return data if isinstance(data, list) else []


def save_correct(correct: list[str]) -> None:
    """保存已答对题目 ID 列表。"""

    _ensure_parent_dir(CORRECT_FILE)
    with CORRECT_FILE.open("w", encoding="utf-8") as f:
        json.dump(correct, f, ensure_ascii=False, indent=2)


# ---------------------------------------------------------------------------
# 题目格式化
# ---------------------------------------------------------------------------


def get_question_media(q: dict[str, Any]) -> str:
    """提取题目的图片/视频提示文本。"""

    parts: list[str] = []
    img_url = (q.get("url", "") or "").strip()
    if img_url:
        parts.append(f"📷 看图：{img_url}")

    cover = (q.get("coverUrl", "") or "").strip()
    if cover and cover != img_url:
        parts.append(f"📷 附图：{cover}")

    vid = (q.get("aliyVid", "") or "").strip()
    if vid and q.get("vedioExplainFlag"):
        parts.append("🎬 本题有视频讲解")

    return "\n".join(parts)


def format_question(q: dict[str, Any], index: int | None = None, file_info: str | None = None) -> str:
    """将题目格式化为 QQ 可读的 Markdown 文本。"""

    qtype = q.get("type", 1)
    question = q.get("question", "")
    items = q.get("itemsDescArray", []) or []
    titles = q.get("itemsTitleArray", []) or []
    diff_stars = "⭐" * int(q.get("difficulty", 1) or 1)

    prefix = f"**第{index + 1}题**" if index is not None else ""
    tag = {3: "判断题", 2: "多选题", 1: "单选题"}.get(qtype, "题目")
    error_rate = q.get("errorRate", "")
    err_tag = f" 易错率{error_rate}%" if error_rate not in ("", None) and float(error_rate) > 20 else ""

    lines: list[str] = []
    if file_info:
        lines.append(f"![image](file://{file_info})")
        lines.append("")

    lines.append(f"{prefix} **【{tag}】** {question}（{diff_stars}{err_tag}）")

    if qtype == 3:
        lines.append("")
        lines.append("[A] 正确")
        lines.append("[B] 错误")
    else:
        for title, desc in zip(titles, items):
            lines.append(f"[{title}] {desc}")
        if qtype == 2:
            lines.append("")
            lines.append("（多选，如 ABC）")

    if not file_info:
        media = get_question_media(q)
        if media:
            lines.append("")
            lines.append(media)

    return "\n".join(lines).strip()


def get_answer_text(q: dict[str, Any]) -> str:
    """把答案字母转换成题目描述文本。"""

    answer = q.get("answer", "")
    items = q.get("itemsDescArray", []) or []
    titles = q.get("itemsTitleArray", []) or []

    if q.get("type") == 3:
        idx = ["A", "B"].index(answer) if answer in ["A", "B"] else -1
        return items[idx] if idx >= 0 and idx < len(items) else answer

    if q.get("type") == 2:
        descs: list[str] = []
        for a in answer.split(","):
            a = a.strip()
            if a in titles:
                idx = titles.index(a)
                descs.append(items[idx] if idx < len(items) else a)
            elif a:
                descs.append(a)
        return ", ".join(descs)

    idx = titles.index(answer) if answer in titles else -1
    return items[idx] if idx >= 0 and idx < len(items) else answer


def check_answer(q: dict[str, Any], user_answer: str) -> bool:
    """检查答案是否正确。

    修复点：
    - 多选题答案统一去掉逗号，避免 `A,B` / `AB` 因分隔符不一致导致误判。
    """

    correct = str(q.get("answer", "")).upper().replace(" ", "").replace(",", "")
    user = str(user_answer).upper().replace(" ", "").replace(",", "").strip()
    return user == correct


# ---------------------------------------------------------------------------
# 文件答案轮询
# ---------------------------------------------------------------------------


def _remove_button_answer_file() -> None:
    """安全删除按钮答案文件。"""

    try:
        if BUTTON_ANSWER_FILE.exists():
            BUTTON_ANSWER_FILE.unlink()
    except OSError:
        pass


def _check_button_answer_file() -> dict[str, Any] | None:
    """检查 button_answer.json 是否有可用答案。

    返回：
    - None：没有有效答案
    - dict：包含 `answer` 与 `question_index`

    说明：
    - mode=toggle 的中间状态会被忽略。
    - 如果题号不匹配，认为是旧数据并清理掉。
    """

    if not BUTTON_ANSWER_FILE.exists():
        return None

    try:
        with BUTTON_ANSWER_FILE.open("r", encoding="utf-8") as f:
            data = json.load(f)
    except Exception:
        _remove_button_answer_file()
        return None

    question_index = int(data.get("question_index", 0) or 0)
    answer = str(data.get("answer", "") or "")
    mode = str(data.get("mode", "") or "")

    if mode == "toggle":
        return None

    state = load_state()
    if state["status"] != "in_progress":
        _remove_button_answer_file()
        return None

    idx = int(state.get("current_index", 0) or 0)
    if question_index != idx + 1:
        _remove_button_answer_file()
        return None

    _remove_button_answer_file()
    return {"answer": answer, "question_index": question_index}


# ---------------------------------------------------------------------------
# 业务逻辑：答题流程
# ---------------------------------------------------------------------------


def _record_wrong(q: dict[str, Any], answer_text: str) -> None:
    """把答错的题记录到错题本。"""

    wrong = load_wrong()
    found = False
    now = str(datetime.now())
    for item in wrong:
        if item.get("id") == q.get("id"):
            item["count"] = int(item.get("count", 0) or 0) + 1
            item["last_wrong"] = now
            found = True
            break
    if not found:
        wrong.append({
            "id": q.get("id"),
            "question": q.get("question", ""),
            "answer": q.get("answer", ""),
            "answer_text": answer_text,
            "explain": q.get("answerSkillExplain", ""),
            "count": 1,
            "last_wrong": now,
        })
    save_wrong(wrong)


def _record_correct(q: dict[str, Any]) -> None:
    """把答对的题记录到已答对列表，并从错题本移除。"""

    correct_list = load_correct()
    qid = q.get("id")
    if qid is not None and qid not in correct_list:
        correct_list.append(str(qid))
        save_correct(correct_list)

    wrong = load_wrong()
    filtered = [item for item in wrong if item.get("id") != q.get("id")]
    if len(filtered) != len(wrong):
        save_wrong(filtered)


def _send_feedback(q: dict[str, Any], idx: int, correct: bool, answer_text: str) -> None:
    """向 QQ 发送答题反馈。"""

    tip = q.get("answerSkillExplain", q.get("remark", "")) or ""
    if correct:
        if tip:
            _send_qq_c2c_message(f"✅ **第{idx + 1}题 正确！**\n📖 {tip[:200]}")
        else:
            _send_qq_c2c_message(f"✅ **第{idx + 1}题 正确！**\n答案：{answer_text}")
    else:
        parts = [f"❌ **第{idx + 1}题 答错了**", f"✅ 正确答案：{answer_text}"]
        if tip:
            parts.append(f"📖 {tip[:200]}")
        parts.append("📝 已记入错题本，下次还会抽考！")
        _send_qq_c2c_message("\n".join(parts))


def _maybe_sync_github() -> None:
    """可选的 GitHub 同步：脚本路径由环境变量控制。"""

    sync_script = os.getenv("DRIVING_QUIZ_SYNC_SCRIPT", "").strip() or os.getenv("SYNC_SCRIPT", "").strip()
    if not sync_script:
        return

    script_path = Path(sync_script).expanduser()
    if not script_path.is_absolute():
        script_path = (SCRIPT_DIR / script_path).resolve()

    if not script_path.exists():
        print(f"[GitHub] ⚠️ 同步脚本不存在：{script_path}")
        return

    try:
        ret = subprocess.run(
            ["bash", str(script_path)],
            capture_output=True,
            text=True,
            timeout=30,
            check=False,
        )
        if ret.returncode == 0:
            print("[GitHub] ✅ 答题记录已同步")
        else:
            stderr = (ret.stderr or "").strip()
            print(f"[GitHub] ⚠️ 同步失败: {stderr}")
    except Exception as exc:  # noqa: BLE001
        print(f"[GitHub] ⚠️ 同步异常: {exc}")


def _finish_session_report(state: dict[str, Any]) -> None:
    """生成并发送答题完成总结，以及错题讲解推送。"""

    rate = state["correct_count"] / state["total_asked"] * 100 if state["total_asked"] > 0 else 0
    wrong_count = state["total_asked"] - state["correct_count"]
    correct_total = len(load_correct())
    questions_all = filter_questions_for_region(load_questions())
    total_bank = len(questions_all)
    remaining = total_bank - correct_total

    print("---")
    print(f"🎉 答题完成！{state['correct_count']}/{state['total_asked']}正确（正确率{rate:.0f}%），错了{wrong_count}题已自动记入错题本")
    print(f"错题总数：{len(load_wrong())}题 — 每道错题都会在后续抽考中反复出现直到记住！")
    print(f"已累计答对{correct_total}/{total_bank}题")
    print("✅ 今日门禁已开，可以自由使用了！")

    summary = f"🎉 答题完成！{state['correct_count']}/{state['total_asked']}正确（正确率{rate:.0f}%）\n📚 错题{len(load_wrong())}道 | 已刷{correct_total}/{total_bank}题"
    if remaining <= 0:
        summary += "\n🏁 恭喜全部题库刷完一遍！"
    _send_qq_c2c_message(summary)

    wrong = load_wrong()
    if wrong:
        wrong_sorted = sorted(wrong, key=lambda x: x.get("count", 0), reverse=True)
        lines = ["📖 错题讲解 —— 趁热看看，下次不再错！"]
        max_show = min(8, len(wrong_sorted))
        for i, item in enumerate(wrong_sorted[:max_show]):
            q_text = item.get("question", "")[:40]
            if len(item.get("question", "")) > 40:
                q_text += "…"
            ans = item.get("answer_text", item.get("answer", ""))
            tip = item.get("answerSkillExplain", item.get("explain", ""))
            count = int(item.get("count", 1) or 1)
            lines.append(f"\n{i + 1}. {q_text}")
            lines.append(f"   ✅ 正确答案：{ans}")
            lines.append(f"   💡 {tip[:60]}")
            if count > 1:
                lines.append(f"   ⚠️ 错了{count}次，重点关注！")
        if len(wrong_sorted) > max_show:
            lines.append(f"\n📌 还有{len(wrong_sorted) - max_show}道错题，/quiz wrong 查看全部")
        lines.append(f"\n📊 合计错题{len(wrong_sorted)}道，继续加油💪")
        _send_qq_c2c_message("\n".join(lines))

    _maybe_sync_github()


def _apply_answer_to_current_question(state: dict[str, Any], idx: int, user_answer: str) -> tuple[dict[str, Any], bool, str]:
    """处理当前题答案，并更新状态。

    返回：
    - state：更新后的状态
    - correct：是否答对
    - answer_text：正确答案的文字描述
    """

    q = state["questions"][idx]
    correct = check_answer(q, user_answer)
    answer_text = get_answer_text(q)

    state["total_asked"] += 1
    if correct:
        state["correct_count"] += 1
        _record_correct(q)
    else:
        _record_wrong(q, answer_text)

    _send_feedback(q, idx, correct, answer_text)
    state["current_index"] = idx + 1
    return state, correct, answer_text


def _send_current_question(state: dict[str, Any]) -> None:
    """发送当前题目到 QQ（文本 + 按钮 + 可选图片）。"""

    idx = int(state.get("current_index", 0) or 0)
    questions = state.get("questions", [])
    if idx >= len(questions):
        print("❌ 所有题已答完，状态异常")
        return

    q = questions[idx]
    qtype = q.get("type", 1)
    titles = q.get("itemsTitleArray", []) or []
    items = q.get("itemsDescArray", []) or []

    img_url = (q.get("url", "") or "").strip()
    if img_url:
        print("[Image] 检测到配图，开始上传并发送图片…")
        _send_question_image_to_qq(img_url)

    text = format_question(q, idx, file_info=None)
    if qtype == 3:
        keyboard = _build_judge_keyboard(idx)
    elif qtype == 2:
        keyboard = _build_multi_choice_keyboard(idx, titles, items)
    else:
        keyboard = _build_single_choice_keyboard(idx, titles, items)

    success = _send_qq_c2c_message(text, keyboard)
    if success:
        print(f"✅ 题目已发送（含按钮{' +图片' if img_url else ''}）")
    else:
        print("⚠️ 题目发送失败（将使用文字模式）")
        print("---")
        print(text)


def _ensure_state_can_start_new_session(state: dict[str, Any], today: str, total_questions: int) -> bool:
    """判断是否允许开启新一场答题。

    返回 True 表示应该新开一场；False 表示应继续当前会话。
    """

    if state.get("status") == "in_progress" and state.get("today") == today:
        return False

    if state.get("status") == "completed" and state.get("today") == today:
        sessions_today = int(state.get("session_count_today", 0) or 0)
        if sessions_today >= 2:
            print("⚠️ 今日两场已全部完成，跳过")
            return False
        print(f"🔄 今日第{sessions_today + 1}场答题继续")
        return True

    # 其他情况都按新会话处理
    return True


def cmd_status() -> None:
    """查看今日答题状态。"""

    state = load_state()
    today = str(date.today())
    same_day = state["today"] == today

    correct_total = len(load_correct())
    questions_all = filter_questions_for_region(load_questions())
    total_bank = len(questions_all)
    progress = f" | 累计已刷{correct_total}/{total_bank}题"

    if not same_day or state["status"] == "pending":
        print(f"今日({today})：❌ 未答题{progress}")
    elif state["status"] == "in_progress":
        print(f"今日({today})：🔄 答题中（{state['correct_count']}/{state['total_asked']}正确，共{len(state['questions'])}题）{progress}")
    elif state["status"] == "completed":
        rate = state["correct_count"] / state["total_asked"] * 100 if state["total_asked"] > 0 else 0
        print(f"今日({today})：✅ 已完成（{state['correct_count']}/{state['total_asked']}正确，正确率{rate:.0f}%）{progress}")


def cmd_start(n: int = DEFAULT_QUIZ_COUNT) -> None:
    """兼容入口：内部直接转到 quiz。"""

    print("ℹ️ 已切换为全自动 quiz 模式，请直接运行 /quiz")
    cmd_quiz(total_questions=n, poll_timeout=DEFAULT_POLL_TIMEOUT)


def cmd_answer(user_ans: str) -> None:
    """调试入口：对当前题目直接提交答案。"""

    state = load_state()
    if state["status"] != "in_progress":
        print("❌ 还没有进行中的答题，先 /quiz start 开始")
        return

    idx = int(state["current_index"])
    if idx >= len(state["questions"]):
        print("❌ 所有题都答完了，但状态异常。试试 /quiz reset")
        return

    state, _, _ = _apply_answer_to_current_question(state, idx, user_ans)
    if state["current_index"] >= len(state["questions"]):
        state["status"] = "completed"
        state["session_count_today"] = int(state.get("session_count_today", 0) or 0) + 1
        save_state(state)
        _finish_session_report(state)
        return

    save_state(state)
    print("---")
    print(format_question(state["questions"][state["current_index"]], state["current_index"]))
    cmd_send()


def cmd_process_answer(question_index: int, user_answer: str) -> None:
    """异步处理单个按钮答案。

    这个命令用于外部回调/守护进程写入 button_answer.json 后的处理。
    它会验证题号是否匹配当前题目，再推进状态。
    """

    state = load_state()
    if state["status"] != "in_progress":
        return

    _remove_button_answer_file()

    idx = int(state.get("current_index", 0) or 0)
    if question_index != idx + 1:
        return
    if idx >= len(state["questions"]):
        return

    state, _, _ = _apply_answer_to_current_question(state, idx, user_answer)
    if state["current_index"] >= len(state["questions"]):
        state["status"] = "completed"
        state["session_count_today"] = int(state.get("session_count_today", 0) or 0) + 1
        save_state(state)
        _finish_session_report(state)
    else:
        save_state(state)


def cmd_reset() -> None:
    """只重置今日答题状态，不清空正确/错题数据。"""

    state = load_state()
    state["status"] = "pending"
    state["questions"] = []
    state["current_index"] = 0
    state["correct_count"] = 0
    state["total_asked"] = 0
    save_state(state)
    print("✅ 今日答题状态已重置（正确记录保留）")


def cmd_reset_all() -> None:
    """完全重置：清今日答题状态 + 正确记录 + 错题本。"""

    cmd_reset()
    save_correct([])
    save_wrong([])
    print("✅ 已清除全部记录（正确记录+错题本已清空）")


def cmd_wrong() -> None:
    """查看错题本并导出纯文本版。"""

    wrong = load_wrong()
    if not wrong:
        print("✅ 错题本为空，继续保持！")
        return

    wrong.sort(key=lambda x: x.get("count", 0), reverse=True)
    print(f"📚 错题本（共{len(wrong)}题）：")
    for i, item in enumerate(wrong[:10]):
        print(f"\n{i + 1}. {item.get('question', '')}")
        print(f"   正确答案：{item.get('answer_text', item.get('answer', ''))}")
        print(f"   错了{item.get('count', 1)}次 | {item.get('explain', '')[:80]}")
    if len(wrong) > 10:
        print(f"\n...还有{len(wrong) - 10}题，/quiz wrong 查看全部")

    _ensure_parent_dir(WRONG_TEXT_FILE)
    with WRONG_TEXT_FILE.open("w", encoding="utf-8") as f:
        for i, item in enumerate(wrong):
            f.write(f"{i + 1}. {item.get('question', '')}\n")
            f.write(f"   答案：{item.get('answer_text', item.get('answer', ''))}\n")
            f.write(f"   解析：{item.get('explain', '')}\n")
            f.write(f"   错误次数：{item.get('count', 1)}\n\n")
    print("📄 已导出到 wrong_questions.txt")


def cmd_correct() -> None:
    """查看已答对题目进度。"""

    correct = load_correct()
    questions = filter_questions_for_region(load_questions())
    total = len(questions)
    done = len(correct)
    pct = done / total * 100 if total > 0 else 0
    print(f"📊 已累计答对：{done}/{total}题（{pct:.1f}%）")
    if total - done <= 0:
        print("🏁 恭喜！全部题库已刷完一遍。继续刷题将启用新的随机循环！")


def cmd_bypass() -> bool:
    """cron 前置检查：当天是否已经完成。"""

    state = load_state()
    today = str(date.today())
    if state["today"] == today and state["status"] == "completed":
        print("PASS")
        return True
    print("BLOCK")
    return False


def cmd_send() -> None:
    """把当前题目发送到 QQ。"""

    state = load_state()
    if state["status"] != "in_progress":
        print("❌ 没有进行中的答题")
        return
    _send_current_question(state)


def cmd_check_button() -> str | None:
    """检查是否有按钮答题结果。"""

    if not BUTTON_ANSWER_FILE.exists():
        print("NO_ANSWER")
        return None

    try:
        with BUTTON_ANSWER_FILE.open("r", encoding="utf-8") as f:
            data = json.load(f)
        question_index = int(data.get("question_index", 0) or 0)
        answer = str(data.get("answer", "") or "")
        state = load_state()
        if state["status"] != "in_progress":
            _remove_button_answer_file()
            print("NO_ANSWER")
            return None
        idx = int(state.get("current_index", 0) or 0)
        if question_index != idx + 1:
            _remove_button_answer_file()
            print("NO_ANSWER")
            return None
        print(f"ANSWER:{answer}")
        _remove_button_answer_file()
        return answer
    except Exception as exc:  # noqa: BLE001
        print(f"ERROR:{exc}", file=sys.stderr)
        return None


def cmd_poll(timeout: int = DEFAULT_POLL_TIMEOUT) -> str | None:
    """轮询按钮答案，直到有结果或超时。"""

    deadline = time.time() + timeout
    check_interval = 1.5
    while time.time() < deadline:
        try:
            result = _check_button_answer_file()
            if result is not None:
                print(result.get("answer", ""))
                return str(result.get("answer", ""))
        except Exception:
            pass
        time.sleep(check_interval)
    print("TIMEOUT")
    return None


def cmd_quiz(total_questions: int = DEFAULT_QUIZ_COUNT, poll_timeout: int = DEFAULT_POLL_TIMEOUT) -> None:
    """串行答题主流程。

    流程：
    1. 读取题库与状态。
    2. 如果是进行中会话，直接从断点继续。
    3. 如果是新会话，从错题/未刷题里随机抽题。
    4. 每道题：发送 -> 等按钮答案 -> 判题 -> 反馈 -> 下一题。
    5. 超时则保存状态退出，下次再续。
    """

    questions = filter_questions_for_region(load_questions())
    state = load_state()
    today = str(date.today())

    # 1) 决定是续答还是新开一场
    if state.get("status") == "in_progress" and state.get("today") == today:
        idx = int(state.get("current_index", 0) or 0)
        print(f"🔄 续答：第{idx + 1}/{len(state['questions'])}题（上次中断位置）")
        print("---")
    else:
        if state.get("status") == "completed" and state.get("today") == today:
            sessions_today = int(state.get("session_count_today", 0) or 0)
            if sessions_today >= 2:
                print("⚠️ 今日两场已全部完成，跳过")
                return
            print(f"🔄 今日第{sessions_today + 1}场答题继续")

        wrong = load_wrong()
        correct = load_correct()
        wrong_ids = {item.get("id") for item in wrong}
        correct_ids = set(correct)
        all_ids = {q.get("id") for q in questions}

        if all_ids and correct_ids >= all_ids:
            save_correct([])
            correct_ids = set()
            print("🏁 全部题库已答完一遍，重新开始循环！")

        selected: list[dict[str, Any]] = []
        wrong_pool = [q for q in questions if q.get("id") in wrong_ids]
        if wrong_pool:
            n_from_wrong = min(len(wrong_pool), max(1, total_questions // 2))
            selected.extend(random.sample(wrong_pool, n_from_wrong))
        remaining_n = total_questions - len(selected)
        if remaining_n > 0:
            pool = [q for q in questions if q.get("id") not in wrong_ids and q.get("id") not in correct_ids]
            if pool:
                selected.extend(random.sample(pool, min(remaining_n, len(pool))))
            else:
                selected.extend(random.sample(questions, min(remaining_n, len(questions))))
        random.shuffle(selected)

        state = {
            "today": today,
            "status": "in_progress",
            "questions": selected,
            "current_index": 0,
            "correct_count": 0,
            "total_asked": 0,
            "session_count_today": int(state.get("session_count_today", 0) or 0),
        }
        save_state(state)
        print(f"🎯 新一场答题开始（共{len(selected)}题）")
        print("---")

    # 2) 串行答题循环
    while int(state.get("current_index", 0) or 0) < len(state.get("questions", [])):
        idx = int(state.get("current_index", 0) or 0)
        q = state["questions"][idx]

        # 先尝试处理已经落盘的按钮答案（比如刚被其他进程写入）
        pending = _check_button_answer_file()
        if pending and int(pending.get("question_index", 0) or 0) == idx + 1:
            user_ans = str(pending.get("answer", "") or "").strip().upper()
            state, _, _ = _apply_answer_to_current_question(state, idx, user_ans)
            save_state(state)
            if int(state.get("current_index", 0) or 0) >= len(state.get("questions", [])):
                state["status"] = "completed"
                state["session_count_today"] = int(state.get("session_count_today", 0) or 0) + 1
                save_state(state)
                _finish_session_report(state)
                return
            continue

        # 发送当前题目
        qtype = q.get("type", 1)
        titles = q.get("itemsTitleArray", []) or []
        items = q.get("itemsDescArray", []) or []
        if qtype == 3:
            keyboard = _build_judge_keyboard(idx)
        elif qtype == 2:
            keyboard = _build_multi_choice_keyboard(idx, titles, items)
        else:
            keyboard = _build_single_choice_keyboard(idx, titles, items)

        text = format_question(q, idx, file_info=None)
        success = _send_qq_c2c_message(text, keyboard)
        if success:
            print(f"[Q{idx + 1}] ✅ 已发送（含按钮）")
        else:
            print(f"[Q{idx + 1}] ⚠️ 发送失败")

        img_url = (q.get("url", "") or "").strip()
        if img_url:
            print(f"[Q{idx + 1}] 发送配图…")
            _send_question_image_to_qq(img_url)

        # 等待答案
        deadline = time.time() + poll_timeout
        answered = False
        while time.time() < deadline:
            result = _check_button_answer_file()
            if result and str(result.get("answer", "")).strip():
                q_idx = int(result.get("question_index", 0) or 0)
                ans = str(result.get("answer", "") or "").strip().upper()
                if q_idx == idx + 1:
                    state, _, _ = _apply_answer_to_current_question(state, idx, ans)
                    save_state(state)
                    answered = True
                    break
                _remove_button_answer_file()
            time.sleep(1.5)

        if not answered:
            print(f"⏰ [Q{idx + 1}] 等待超时（{poll_timeout}秒），保存进度后退出")
            print(f"   下次 cron 触发时将从第{idx + 1}题续答")
            save_state(state)
            return

        if int(state.get("current_index", 0) or 0) >= len(state.get("questions", [])):
            state["status"] = "completed"
            state["session_count_today"] = int(state.get("session_count_today", 0) or 0) + 1
            save_state(state)
            _finish_session_report(state)
            return

    # 理论上不会走到这里；保底处理。
    state["status"] = "completed"
    state["session_count_today"] = int(state.get("session_count_today", 0) or 0) + 1
    save_state(state)
    _finish_session_report(state)


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------


def build_parser() -> argparse.ArgumentParser:
    """构建命令行参数解析器。"""

    desc = "QQ Bot 驾考刷题脚本（独立版）"
    epilog = """
可用命令：
  status                 查看今日答题状态
  quiz [N] [timeout]     全自动测验（N题，默认 20）
  start [N]              兼容入口，转发到 quiz
  answer <答案>          调试入口，直接提交答案
  reset [all]            重置今日状态；reset all 清空全部记录
  wrong                  查看错题本
  correct                查看已答对进度
  bypass                 cron 前置检查
  send                   发送当前题目到 QQ
  check-button           检查按钮答案文件
  poll [timeout]         轮询按钮答案文件
  process-answer <题号> <答案>
                         异步处理单题答案
""".strip()

    parser = argparse.ArgumentParser(
        prog=SCRIPT_PATH.name,
        description=desc,
        epilog=epilog,
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    sub = parser.add_subparsers(dest="command", metavar="COMMAND")

    p = sub.add_parser("status", help="查看今日答题状态")
    p.set_defaults(func=lambda args: cmd_status())

    p = sub.add_parser("quiz", help="全自动测验（发题-等待-判题-下一题）")
    p.add_argument("count", nargs="?", type=int, default=DEFAULT_QUIZ_COUNT, help=f"本场题数，默认 {DEFAULT_QUIZ_COUNT}")
    p.add_argument("timeout", nargs="?", type=int, default=DEFAULT_POLL_TIMEOUT, help=f"单题等待超时秒数，默认 {DEFAULT_POLL_TIMEOUT}")
    p.set_defaults(func=lambda args: cmd_quiz(args.count, args.timeout))

    p = sub.add_parser("start", help="兼容入口，等同于 quiz")
    p.add_argument("count", nargs="?", type=int, default=DEFAULT_QUIZ_COUNT)
    p.set_defaults(func=lambda args: cmd_start(args.count))

    p = sub.add_parser("answer", help="调试入口，直接提交答案")
    p.add_argument("user_answer")
    p.set_defaults(func=lambda args: cmd_answer(args.user_answer))

    p = sub.add_parser("process-answer", help="异步处理按钮答案")
    p.add_argument("question_index", type=int)
    p.add_argument("user_answer")
    p.set_defaults(func=lambda args: cmd_process_answer(args.question_index, args.user_answer))

    p = sub.add_parser("reset", help="重置今日状态；reset all 清空全部记录")
    p.add_argument("scope", nargs="?", choices=["all"], help="输入 all 表示清空全部记录")
    p.set_defaults(func=lambda args: cmd_reset_all() if args.scope == "all" else cmd_reset())

    p = sub.add_parser("wrong", help="查看错题本")
    p.set_defaults(func=lambda args: cmd_wrong())

    p = sub.add_parser("correct", help="查看已答对进度")
    p.set_defaults(func=lambda args: cmd_correct())

    p = sub.add_parser("bypass", help="cron 前置检查")
    p.set_defaults(func=lambda args: cmd_bypass())

    p = sub.add_parser("send", help="发送当前题目到 QQ")
    p.set_defaults(func=lambda args: cmd_send())

    p = sub.add_parser("check-button", help="检查按钮答案文件")
    p.set_defaults(func=lambda args: cmd_check_button())

    p = sub.add_parser("poll", help="轮询按钮答案文件")
    p.add_argument("timeout", nargs="?", type=int, default=DEFAULT_POLL_TIMEOUT)
    p.set_defaults(func=lambda args: cmd_poll(args.timeout))

    return parser


def main(argv: list[str] | None = None) -> int:
    """程序入口。"""

    parser = build_parser()
    args = parser.parse_args(argv)
    if not getattr(args, "command", None):
        parser.print_help()
        return 0

    try:
        result = args.func(args)
        # 某些命令返回 bool / str / None，这里统一只做退出码处理。
        return 0 if result is not False else 1
    except RuntimeError as exc:
        print(f"❌ {exc}", file=sys.stderr)
        return 1
    except KeyboardInterrupt:
        print("\n已中断。", file=sys.stderr)
        return 130


if __name__ == "__main__":
    raise SystemExit(main())
