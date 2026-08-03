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
BRIDGE_LOG = os.path.expanduser("~/.hermes/logs/quiz-button-gateway-bridge.log")
HEARTBEAT_FILE = os.path.expanduser("~/.hermes/driving-test/bridge.heartbeat")

def _heartbeat():
    try:
        os.makedirs(os.path.dirname(HEARTBEAT_FILE), exist_ok=True)
        with open(HEARTBEAT_FILE, "w") as f:
            f.write(str(time.time()))
    except OSError:
        pass

def _log(msg):
    line = f"{time.strftime('%Y-%m-%d %H:%M:%S')} {msg}"
    print(line, flush=True)
    try:
        os.makedirs(os.path.dirname(BRIDGE_LOG), exist_ok=True)
        with open(BRIDGE_LOG, "a", encoding="utf-8") as f:
            f.write(line + "\n")
    except OSError:
        pass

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
    
# 不从磁盘恢复 toggle：重启后旧按钮状态不能代表用户当前题目的选择。
# 多选题重启时宁可要求重新勾选，也不能把旧状态提交到新题。
# _load_toggle_state()


def call_process_answer(q_index: int, answer: str) -> bool:
    """直接调 driving-quiz.py process-next，处理答案并发送下一题/完成报告。"""
    try:
        r = subprocess.run(
            [sys.executable, SCRIPT, "process-next", str(q_index), answer],
            capture_output=True, text=True, timeout=60
        )
        # process-next 对过期/重复回调也可能正常退出；只有输出明确表示
        # 实际推进，桥接才把事件视为成功处理。
        output = (r.stdout or "") + (r.stderr or "")
        ok = r.returncode == 0
        detail = output.strip().replace("\n", " | ")[-300:]
        _log(f"[Bridge] {'✅' if ok else '⚠️'} process-answer Q{q_index} → {answer}; {detail}")
        return ok
    except Exception as e:
        print(f"[Bridge] ⚠️ 调用失败: {e}", file=sys.stderr)
        return False


def handle_direct(m: re.Match) -> bool:
    q_index = int(m.group("q_index"))
    answer = m.group("answer")
    # 只有当前进行中的题允许消费；旧按钮、未来题和已结束场次一律忽略。
    try:
        state_path = os.path.expanduser("~/.hermes/driving-test/quiz_state.json")
        with open(state_path, "r", encoding="utf-8") as f:
            state = json.load(f)
        if state.get("status") != "in_progress" or state.get("current_index", 0) + 1 != q_index:
            _log(f"[Bridge] ⏭️ 忽略过期/非当前按钮 Q{q_index}（当前状态={state.get('status')}, 当前Q={state.get('current_index', 0) + 1}）")
            return False
    except (OSError, ValueError, TypeError) as e:
        _log(f"[Bridge] ⚠️ 无法读取答题状态，拒绝 Q{q_index}: {e}")
        return False
    button_state.clear_question(q_index)
    _log(f"[Bridge] 📩 单选: Q{q_index} → {answer}")
    return call_process_answer(q_index, answer)


def handle_toggle(m: re.Match):
    q_index = int(m.group("q_index"))
    answer = m.group("answer")
    # 多选 toggle 也必须是当前题；否则旧按钮会污染当前题状态。
    try:
        with open(os.path.expanduser("~/.hermes/driving-test/quiz_state.json"), encoding="utf-8") as f:
            state = json.load(f)
        if state.get("status") != "in_progress" or state.get("current_index", 0) + 1 != q_index:
            _log(f"[Bridge] ⏭️ 忽略过期多选toggle Q{q_index}")
            return False
    except (OSError, ValueError, TypeError):
        return False
    # 不设去重：不同session相同toggle会互相拦截，导致当前session丢失
    button_state.set_toggle(q_index, answer)
    _save_toggle_state()
    _log(f"[Bridge] 🔄 多选toggle: Q{q_index} → {answer} (已记录)")
    return True


def handle_submit(m: re.Match) -> bool:
    q_index = int(m.group("q_index"))
    # submit 也必须匹配当前题；先校验再弹出 toggle，避免旧提交消耗状态。
    try:
        with open(os.path.expanduser("~/.hermes/driving-test/quiz_state.json"), encoding="utf-8") as f:
            state = json.load(f)
        if state.get("status") != "in_progress" or state.get("current_index", 0) + 1 != q_index:
            _log(f"[Bridge] ⏭️ 忽略过期多选submit Q{q_index}")
            button_state.clear_question(q_index)
            return False
    except (OSError, ValueError, TypeError):
        return False
    answer = button_state.pop_answer(q_index)
    if not answer:
        _log(f"[Bridge] ⚠️ submit_{q_index} 无 toggle 记录，忽略")
        _save_toggle_state()
        return False
    # 检查是否常见单选误提交：如果只有1个选项，可能是点错了流程
    # 多选通常2-4个选项，给个日志提示
    options_count = len(answer.split(","))
    if options_count <= 1:
        _log(f"[Bridge] ⚠️ submit_{q_index} 只有 {options_count} 个选项（{answer}），确认是否正常")
    else:
        _log(f"[Bridge] 📩 多选提交: Q{q_index} → {answer}（{options_count}个选项）")
    return call_process_answer(q_index, answer)


def follow_log(path: str):
    """跟踪日志文件；每轮检查路径 inode，轮转后彻底重开文件。

    不能只依赖旧文件句柄：网关轮转日志后，旧句柄会永久阻塞在 EOF，
    看起来进程还活着，但新按钮事件全部丢失。
    """
    f = None
    last_inode = None
    last_heartbeat = 0
    while True:
        if time.time() - last_heartbeat >= 10:
            _heartbeat()
            last_heartbeat = time.time()
        try:
            cur_inode = os.stat(path).st_ino
        except OSError:
            if f is not None:
                f.close()
                f = None
            time.sleep(1)
            continue

        reopened = False
        if f is None or cur_inode != last_inode:
            if f is not None:
                f.close()
            f = open(path, "r", encoding="utf-8", errors="replace")
            # 首次启动和日志轮转后都从当前文件末尾开始；绝不回放历史按钮。
            # 必须使用 SEEK_END。这里若从偏移0/2开始，会把历史 button_data
            # 当成用户新点击，导致答题自动连续推进。
            f.seek(0, os.SEEK_END)
            old = last_inode
            last_inode = cur_inode
            reopened = True
            if old is not None:
                _log(f"[Bridge] 🔄 重新打开轮转后的网关日志（inode: {old} → {cur_inode}）")

        # copytruncate/手工截断不会改变 inode。旧 fd 的偏移若已超过当前
        # 文件大小，readline() 会永久停在旧 EOF，进程看似活着但不再消费事件。
        # 这是此前 Q7/Q17/Q20 漏处理的另一条故障路径。
        if not reopened and f is not None:
            try:
                if os.fstat(f.fileno()).st_size < f.tell():
                    f.seek(0)
                    _log("[Bridge] 🔄 检测到 gateway.log 被截断，已从文件头恢复跟踪")
            except (OSError, ValueError):
                pass

        line = f.readline()
        if line:
            yield line
        else:
            time.sleep(POLL_INTERVAL)


def scan_recent_events(path: str, lookback_seconds: int = 600):
    """启动/重启时回放最近事件，避免桥接重启窗口丢按钮。

    旧版只回放 toggle，多选能恢复，单选 quiz:N:X 会在桥接重启期间永久丢失。
    """
    if not os.path.exists(path):
        return
    cutoff = time.time() - lookback_seconds
    ts_pattern = re.compile(r"^(\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2})")
    try:
        with open(path, "r", encoding="utf-8", errors="replace") as f:
            for line in f:
                ts_m = ts_pattern.match(line)
                if ts_m:
                    try:
                        if time.mktime(time.strptime(ts_m.group(1), "%Y-%m-%d %H:%M:%S")) < cutoff:
                            continue
                    except Exception:
                        pass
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
    except Exception as e:
        _log(f"[Bridge] ⚠️ 启动回放失败: {e}")


def main():
    _log(f"[Bridge] 🟢 科目一按钮桥接 v7 已启动（可观测轮询）")
    _log(f"[Bridge] 监听: {GATEWAY_LOG}")
    # 启动时绝不回放单选按钮：gateway.log 中的历史按钮可能属于已完成的旧动作，
    # 回放会把用户未点击的后续题当成已答，造成连续自动推进。
    # 实时跟踪从当前文件末尾开始；多选状态也不从历史日志恢复。
    # scan_recent_events(GATEWAY_LOG, lookback_seconds=600)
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
