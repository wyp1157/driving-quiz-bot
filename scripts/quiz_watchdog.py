#!/root/.hermes/venv/bin/python3
"""科目一链路保活脚本 — 每隔2分钟检查桥接+答题进程，挂了自动拉起"""
import os, subprocess, sys, time

BRIDGE_SCRIPT = os.path.expanduser("~/.hermes/scripts/quiz-button-gateway-bridge.py")
QUIZ_LOCK = os.path.expanduser("~/.hermes/driving-test/quiz.lock")

def is_running(pid):
    try:
        os.kill(pid, 0)
        return True
    except:
        return False

def find_pid_by_cmd(keyword):
    try:
        r = subprocess.run(['pgrep', '-f', keyword], capture_output=True, text=True, timeout=5)
        if r.returncode == 0:
            pids = [int(p) for p in r.stdout.strip().split('\n') if p.strip()]
            # 排除自己
            return [p for p in pids if p != os.getpid()]
        return []
    except:
        return []

def main():
    changed = []
    
    # 1. 检查桥接
    bridge_pids = find_pid_by_cmd('quiz-button-gateway-bridge.py')
    bridge_alive = any(is_running(p) for p in bridge_pids) if bridge_pids else False
    
    if not bridge_alive:
        p = subprocess.Popen([sys.executable, BRIDGE_SCRIPT],
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        changed.append(f'桥接重启 (PID {p.pid})')
    
    # 2. 检查答题进程（如果在答题中）
    quiz_pids = find_pid_by_cmd('driving-quiz.py quiz')
    quiz_alive = any(is_running(p) for p in quiz_pids) if quiz_pids else False
    
    # 如果有锁文件但没有答题进程，说明进程挂了需要清理锁
    if os.path.exists(QUIZ_LOCK) and not quiz_alive:
        try:
            os.remove(QUIZ_LOCK)
            changed.append('清理残留进程锁')
        except:
            pass
    
    if changed:
        print(f'[Watchdog] {" | ".join(changed)}')

if __name__ == '__main__':
    main()
