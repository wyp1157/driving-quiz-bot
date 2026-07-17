#!/usr/bin/env python3
"""QQ Bot 科目一按钮回调桥接 v6 — 直接调 process-answer，不写文件。

工作原理：
1. 用 tail -F 实时跟踪 Gateway 日志（~/.hermes/logs/gateway.log）
2. 匹配行如：button_data='quiz:1:A'
3. 直接调 driving-quiz.py process-answer 处理答案
4. 支持直接单选和多选 toggle→submit
"""
import json, os, re, subprocess, sys, time

STARTUP_TIME = time.time()  # 桥接启动时间，忽略早于这个时间的toggle

GATEWAY_LOG = os.path.expanduser("~/.hermes/logs/gateway.log")
SCRIPT = os.path.expanduser("~/.hermes/scripts/driving-quiz.py")
POLL_INTERVAL = 0.5

# 直接单选: quiz:1:A
DIRECT_PATTERN = re.compile(
    r"button_data='quiz:(?P<q_index>\d+):(?P<answer>[A-D])'"
)
# 多选 toggle: quiz:toggle_1:A
TOGGLE_PATTERN = re.compile(
    r"button_data='quiz:toggle_(?P<q_index>\d+):(?P<answer>[A-D])'"
)
# 多选 submit: quiz:submit_1
SUBMIT_PATTERN = re.compile(
    r"button_data='quiz:submit_(?P<q_index>\d+)'"
)


class ButtonState:
    """跟踪每个题号的 toggle 状态（用于多选 toggle+submit 流程）"""
    def __init__(self):
        self._toggled = {}  # q_index -> set of selected letters

    def set_toggle(self, q_index: int, answer: str):
        if q_index not in self._toggled:
            self._toggled[q_index] = set()
        s = self._toggled[q_index]
        if answer in s:
            s.discard(answer)
        else:
            s.add(answer)

    def pop_answer(self, q_index: int) -> str | None:
        s = self._toggled.pop(q_index, None)
        if s and len(s) > 0:
            return ",".join(sorted(s))
        return None

    def clear_question(self, q_index: int):
        self._toggled.pop(q_index, None)


button_state = ButtonState()
processed = set()
    
# 持久化 toggle 状态文件，重启后恢复
TOGGLE_STATE_FILE = os.path.expanduser("~/.hermes/driving-test/toggle_state.json")
    
def _save_toggle_state():
    try:
        with open(TOGGLE_STATE_FILE, "w") as f:
            json.dump({str(k): list(v) for k, v in button_state._toggled.items()}, f)
    except:
        pass
    
def _load_toggle_state():
    try:
        if os.path.exists(TOGGLE_STATE_FILE):
            with open(TOGGLE_STATE_FILE) as f:
                data = json.load(f)
                for k, v in data.items():
                    button_state._toggled[int(k)] = set(v)
    except:
        pass
    
_load_toggle_state()


def call_process_answer(q_index: int, answer: str) -> bool:
    """直接调 driving-quiz.py process-answer"""
    try:
        r = subprocess.run(
            [sys.executable, SCRIPT, "process-answer", str(q_index), answer],
            capture_output=True, text=True, timeout=15
        )
        ok = r.returncode == 0
        print(f"[Bridge] {'✅' if ok else '⚠️'} process-answer Q{q_index} → {answer}")
        sys.stdout.flush()
        return ok
    except Exception as e:
        print(f"[Bridge] ⚠️ 调用失败: {e}", file=sys.stderr)
        return False


processed_direct = set()  # 去重: (q_index, answer)


def handle_direct(m: re.Match) -> bool:
    q_index = int(m.group("q_index"))
    answer = m.group("answer")
    key = (q_index, answer)
    if key in processed_direct:
        return True
    processed_direct.add(key)
    button_state.clear_question(q_index)
    print(f"[Bridge] 📩 单选: Q{q_index} → {answer}")
    sys.stdout.flush()
    return call_process_answer(q_index, answer)


def handle_toggle(m: re.Match):
    q_index = int(m.group("q_index"))
    answer = m.group("answer")
    # 不设去重：不同session相同toggle会互相拦截，导致当前session丢失
    button_state.set_toggle(q_index, answer)
    _save_toggle_state()
    print(f"[Bridge] 🔄 多选toggle: Q{q_index} → {answer} (已记录)")
    sys.stdout.flush()


def handle_submit(m: re.Match) -> bool:
    q_index = int(m.group("q_index"))
    answer = button_state.pop_answer(q_index)
    if not answer:
        print(f"[Bridge] ⚠️ submit_{q_index} 无 toggle 记录，忽略")
        return False
    print(f"[Bridge] 📩 多选提交: Q{q_index} → {answer}")
    sys.stdout.flush()
    return call_process_answer(q_index, answer)


def follow_log(path: str):
    while not os.path.exists(path):
        time.sleep(1)
    with open(path, "r", encoding="utf-8", errors="replace") as f:
        f.seek(0, 2)
        while True:
            line = f.readline()
            if line:
                yield line
            else:
                time.sleep(POLL_INTERVAL)


def scan_recent_toggles(path: str, lookback_seconds: int = 120):
    """启动时只扫描最近 N 秒的 toggle 事件（按日志时间戳过滤）"""
    if not os.path.exists(path):
        return
    cutoff = time.time() - lookback_seconds
    # 日志时间戳格式: "2026-07-17 09:11:20,871"
    ts_pattern = re.compile(r"^(\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2})")
    try:
        with open(path, "r", encoding="utf-8", errors="replace") as f:
            for line in f:
                m = TOGGLE_PATTERN.search(line)
                if not m:
                    continue
                # 解析行首时间戳
                ts_m = ts_pattern.match(line)
                if ts_m:
                    try:
                        from datetime import datetime
                        line_time = datetime.strptime(ts_m.group(1), "%Y-%m-%d %H:%M:%S").timestamp()
                        if line_time < cutoff:
                            continue  # 太旧的跳过
                    except:
                        pass
                handle_toggle(m)
    except Exception:
        pass


def main():
    print(f"[Bridge] 🟢 科目一按钮桥接 v6 已启动（直调 process-answer）")
    print(f"[Bridge] 监听: {GATEWAY_LOG}")
    sys.stdout.flush()
    # 启动时扫描最近 toggle 事件
    scan_recent_toggles(GATEWAY_LOG, lookback_seconds=120)
    # 开始实时跟踪新日志
    for line in follow_log(GATEWAY_LOG):
        m = DIRECT_PATTERN.search(line)
        if m:
            handle_direct(m)
            continue
        m = TOGGLE_PATTERN.search(line)
        if m:
            handle_toggle(m)
            continue
        m = SUBMIT_PATTERN.search(line)
        if m:
            handle_submit(m)
            continue


if __name__ == "__main__":
    main()
