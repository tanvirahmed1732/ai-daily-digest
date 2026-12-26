"""Windowless launcher for the AI Daily digest.

The "AI_Daily_Digest" scheduled task (created by install_task.bat) starts this file at sign-in, on wake from
sleep, on unlock, and once an hour as a catch-up. It is safe to start it as
often as you like: it exits at once when today's digest was already sent.

What it does before handing over to ai_digest.py:
  1. exits if today's digest was already sent (last_sent.txt)
  2. exits if it is earlier than EARLIEST_HOUR (so working past midnight
     does not use up the next morning's digest)
  3. makes sure no other run is in progress (digest.lock)
  4. waits for the internet to come back (after a wake it can take a while)

Check without sending anything:   py -3 run_auto.pyw --check
"""
import ctypes
import os
import runpy
import socket
import sys
import time
import traceback
from datetime import datetime, timedelta, timezone
from pathlib import Path

HERE = Path(__file__).resolve().parent
SCRIPT = HERE / "ai_digest.py"
ENV_FILE = HERE / "config.env"
SENT_FILE = HERE / "last_sent.txt"
LOCK_FILE = HERE / "digest.lock"
LOG_FILE = HERE / "last_run.log"
CONSOLE_LOG = HERE / "bat_run.log"

EARLIEST_HOUR = 5          # never send before 5 AM (digest timezone)
NET_TRIES = 60             # 60 tries x 10 s = wait up to 10 minutes for internet
NET_SLEEP = 10
NET_HOSTS = [("generativelanguage.googleapis.com", 443), ("smtp.gmail.com", 587)]
LOCK_MAX_AGE = 6 * 3600    # a lock older than this is treated as left over

CHECK = "--check" in sys.argv


def log(msg):
    line = f"[{datetime.now().isoformat()}] [launcher] {msg}"
    if sys.stdout:
        print(line)
    if not CHECK:
        with LOG_FILE.open("a", encoding="utf-8") as f:
            f.write(line + "\n")


def tz_offset_hours():
    try:
        for raw in ENV_FILE.read_text(encoding="utf-8").splitlines():
            key, _, value = raw.partition("=")
            if key.strip() == "TIMEZONE_OFFSET_HOURS" and value.strip():
                return float(value.strip().strip('"').strip("'"))
    except (OSError, ValueError):
        pass
    return 6.0


def digest_now():
    return datetime.now(timezone.utc) + timedelta(hours=tz_offset_hours())


def already_sent(today):
    try:
        return SENT_FILE.read_text(encoding="utf-8").strip() == today
    except OSError:
        return False


def online():
    for host, port in NET_HOSTS:
        try:
            socket.create_connection((host, port), timeout=8).close()
        except OSError:
            return False
    return True


def wait_for_internet():
    for attempt in range(NET_TRIES):
        if online():
            if attempt:
                time.sleep(15)  # let the connection settle after a wake
            return True
        if attempt == 0:
            log("No internet yet; waiting up to 10 minutes")
        time.sleep(NET_SLEEP)
    return False


def pid_alive(pid):
    handle = ctypes.windll.kernel32.OpenProcess(0x1000, False, int(pid))
    if not handle:
        return False
    code = ctypes.c_ulong()
    ok = ctypes.windll.kernel32.GetExitCodeProcess(handle, ctypes.byref(code))
    ctypes.windll.kernel32.CloseHandle(handle)
    return bool(ok) and code.value == 259  # STILL_ACTIVE


def lock_is_live():
    try:
        pid = LOCK_FILE.read_text(encoding="utf-8").strip()
        age = time.time() - LOCK_FILE.stat().st_mtime
    except OSError:
        return False
    return pid.isdigit() and age < LOCK_MAX_AGE and pid_alive(pid)


def take_lock():
    for _ in range(2):
        try:
            fd = os.open(LOCK_FILE, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
        except FileExistsError:
            if lock_is_live():
                return False
            try:
                LOCK_FILE.unlink()
            except OSError:
                return False
            continue
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write(str(os.getpid()))
        return True
    return False


def release_lock():
    try:
        LOCK_FILE.unlink()
    except OSError:
        pass


def main():
    now = digest_now()
    today = now.strftime("%Y-%m-%d")

    if CHECK:
        print(f"digest date/time : {now:%Y-%m-%d %H:%M}")
        print(f"already sent     : {already_sent(today)}")
        print(f"too early        : {now.hour < EARLIEST_HOUR} (earliest hour {EARLIEST_HOUR})")
        print(f"another run live : {lock_is_live()}")
        print(f"internet         : {online()}")
        return

    if already_sent(today) or now.hour < EARLIEST_HOUR:
        return
    if not take_lock():
        return
    try:
        if not wait_for_internet():
            log("Still no internet after 10 minutes; will try again at the next trigger")
            return
        if already_sent(digest_now().strftime("%Y-%m-%d")):
            return
        log("Starting the digest")
        os.chdir(HERE)
        sys.argv = [str(SCRIPT)]
        runpy.run_path(str(SCRIPT), run_name="__main__")
    finally:
        release_lock()


if __name__ == "__main__":
    console = None
    if sys.stdout is None or sys.stderr is None:
        # Started by pythonw (no console): keep output and errors in bat_run.log.
        console = CONSOLE_LOG.open("a", encoding="utf-8", buffering=1)
        sys.stdout = sys.stderr = console
    try:
        main()
    except SystemExit as e:
        if e.code not in (None, 0):
            print(f"[{datetime.now().isoformat()}] [launcher] exited: {e.code}")
    except Exception:
        print(f"[{datetime.now().isoformat()}] [launcher] crashed:")
        traceback.print_exc()
    finally:
        if console:
            console.close()
