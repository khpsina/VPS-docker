import os
import time
import socket
import subprocess
import threading
import requests
import traceback
import json

from utils.Dummy import DummyProc, DummyThread
from utils.logger import setup_logger

LOG_FILE = "./logs/ssh_proxy.log"
os.makedirs(os.path.dirname(LOG_FILE), exist_ok=True)
main_logger = setup_logger("ssh_proxy", LOG_FILE)


class SshProxy:
    def __init__(self):
        ssh_auth_str = os.getenv("SSH_AUTH", '{}')
        try:
            ssh_auth = json.loads(ssh_auth_str)
        except json.JSONDecodeError:
            ssh_auth = {}
            main_logger.warning("Failed to parse SSH_AUTH JSON, using empty auth.")

        self.ssh_host = os.getenv("SSH_HOST")
        self.ssh_port = int(os.getenv("SSH_PORT", 22))
        self.ssh_user = os.getenv("SSH_USER")
        self.local_port = int(os.getenv("LOCAL_PORT", 1080))
        self.ssh_pass = ssh_auth.get("pass", "")
        self.ssh_key = ssh_auth.get("key_path", "")
        self.bind_addr = "0.0.0.0"

        main_logger.info(f"SSH configuration loaded: host={self.ssh_host}, port={self.ssh_port}, user={self.ssh_user}")

        self.proc = DummyProc()
        self._monitor_thread = None
        self._stop_flag = threading.Event()
        self._thread_lock = threading.Lock()

        self._prev_http_proxy = os.environ.get("HTTP_PROXY") or os.environ.get("http_proxy")
        self._prev_https_proxy = os.environ.get("HTTPS_PROXY") or os.environ.get("https_proxy")

        self._log("[INIT] SshProxy initialized.")

    def proxy_url(self):
        return f"socks5h://{self.bind_addr}:{self.local_port}"

    def launch(self, timeout=10.0):
        """Start SSH proxy and monitor in one call."""
        self._log("[LAUNCH] Starting SSH proxy...")

        if self.proc and getattr(self.proc, "poll", lambda: None)() is None:
            self._log("SSH proxy already running.")
            return True

        if not self.ssh_host or not self.ssh_user:
            raise ValueError("SSH_HOST and SSH_USER must be set")

        if self._is_port_open():
            raise RuntimeError(f"Local port {self.local_port} is already in use")

        ssh_opts = [
            "-o", "ExitOnForwardFailure=yes",
            "-o", "ServerAliveInterval=60",
            "-o", "ServerAliveCountMax=3",
            "-o", "UserKnownHostsFile=/dev/null",
            "-o", "StrictHostKeyChecking=no",
            "-N",
            "-D", f"{self.bind_addr}:{self.local_port}",
            "-p", str(self.ssh_port),
        ]
        target = f"{self.ssh_user}@{self.ssh_host}"

        if self.ssh_key:
            cmd = ["ssh", "-i", os.path.expanduser(self.ssh_key)] + ssh_opts + [target]
        elif self.ssh_pass:
            cmd = ["sshpass", "-p", self.ssh_pass, "ssh", "-o", "PasswordAuthentication=yes"] + ssh_opts + [target]
        else:
            cmd = ["ssh"] + ssh_opts + [target]

        self._log(f"[CMD] {' '.join(cmd)}")

        try:
            self.proc = subprocess.Popen(
                cmd,
                stdin=subprocess.DEVNULL,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                start_new_session=True
            )
            self._log("[PROC] SSH process started.")
        except Exception as e:
            self._log(f"[EXC] Failed to start SSH process: {e}\n{traceback.format_exc()}")
            self.proc = DummyProc()
            self._monitor_thread = DummyThread()
            self._stop_flag.set()
            return False

        start_time = time.time()
        while time.time() - start_time < timeout:
            if self._is_port_open():
                proxy_url = self.proxy_url()
                os.environ.update({
                    "HTTP_PROXY": proxy_url,
                    "HTTPS_PROXY": proxy_url,
                    "http_proxy": proxy_url,
                    "https_proxy": proxy_url,
                })
                self._log(f"Proxy active on {proxy_url}")
                if self._is_proxy_working():
                    self._start_monitor_thread()
                    return True
            if getattr(self.proc, "poll", lambda: 1)() is not None:
                stderr_output = ""
                try:
                    stderr_output = (self.proc.stderr.read() or b"").decode(errors="ignore")
                except Exception:
                    pass
                self._log(f"[ERROR] SSH process exited prematurely. Stderr: {stderr_output}")
                self.proc = DummyProc()
                return False
            time.sleep(0.5)

        self._log("[ERROR] Proxy port opened but tunnel not functional (after timeout).")
        self.stop(stop_monitor=True)
        return False

    def stop(self, stop_monitor=True):
        self._log(f"[STOP] Stopping SSH proxy... (stop_monitor={stop_monitor})")
        if stop_monitor:
            self._stop_flag.set()

        if self._monitor_thread and getattr(self._monitor_thread, "is_alive", lambda: False)():
            if threading.current_thread() is not self._monitor_thread and stop_monitor:
                try:
                    self._monitor_thread.join(timeout=3)
                except Exception as e:
                    self._log(f"[WARN] Joining monitor thread failed: {e}")

        if self.proc:
            try:
                if hasattr(self.proc, "terminate"):
                    self.proc.terminate()
                if hasattr(self.proc, "wait"):
                    self.proc.wait(timeout=2)
            except Exception:
                try:
                    if hasattr(self.proc, "kill"):
                        self.proc.kill()
                except Exception as e2:
                    self._log(f"[ERROR] kill() failed: {e2}")
            finally:
                self.proc = DummyProc()
                self._log("SSH proxy process terminated.")

        for k, prev in [("HTTP_PROXY", self._prev_http_proxy), ("http_proxy", self._prev_http_proxy),
                        ("HTTPS_PROXY", self._prev_https_proxy), ("https_proxy", self._prev_https_proxy)]:
            if prev is not None:
                os.environ[k] = prev
            else:
                os.environ.pop(k, None)
            self._log(f"[ENV] Restoring {k} to {prev}")

    # ---------- Helper methods ----------
    def _is_port_open(self, host="0.0.0.0", port=None):
        port = port or self.local_port
        try:
            with socket.create_connection((host, port), timeout=1):
                return True
        except Exception:
            return False

    def _has_internet(self, timeout=3):
        try:
            requests.get("https://ipinfo.io/ip", timeout=timeout)
            return True
        except Exception as e:
            self._log(f"[NET] Internet down: {e}")
            return False

    def _is_proxy_working(self, timeout=5):
        proxies = {"http": self.proxy_url(), "https": self.proxy_url()}
        try:
            r = requests.get("https://ipinfo.io/ip", proxies=proxies, timeout=timeout)
            ok = r.status_code == 200
            self._log(f"[PROXY TEST] Status: {r.status_code}, OK={ok}, IP={r.text if ok else 'N/A'}")
            return ok
        except Exception as e:
            self._log(f"[PROXY] Proxy test failed: {e}")
            return False

    def _start_monitor_thread(self):
        with self._thread_lock:
            if self._monitor_thread and getattr(self._monitor_thread, "is_alive", lambda: False)():
                return
            self._stop_flag.clear()
            self._monitor_thread = threading.Thread(target=self._monitor_loop, daemon=True)
            self._monitor_thread.start()
            self._log(f"[THREAD] Monitor thread started (id={self._monitor_thread.ident})")

    def _attempt_restart(self, max_attempts=3, delay_between_attempts=3):
        """
        تلاش برای restart تا max_attempts بار.
        اگر همه تلاش‌ها شکست خورد، False برمی‌گرداند.
        """
        for attempt in range(1, max_attempts + 1):
            if self._stop_flag.is_set():
                return False
            self._log(f"[RESTART] Attempt {attempt}/{max_attempts} - terminating proc and restarting...")
            try:
                self.stop(stop_monitor=False)
                time.sleep(delay_between_attempts)
                started = self.launch(timeout=10)
                if started and self._has_internet() and self._is_proxy_working():
                    self._start_monitor_thread()
                    return True
            except Exception as e:
                self._log(f"[WARN] Restart attempt {attempt} failed: {e}")
            time.sleep(delay_between_attempts)
        self._log(f"[RESTART] All {max_attempts} restart attempts failed.")
        return False

    def _monitor_loop(self):
        self._log("[THREAD] Monitor loop entered.")
        while not self._stop_flag.is_set():
            internet = self._has_internet()
            proxy_ok = self._is_proxy_working() if internet else False

            if not internet or not proxy_ok:
                self._log(f"Internet={internet}, Proxy={proxy_ok} - attempting reconnect...")
                success = self._attempt_restart()
                if not success:
                    self._log("[MONITOR] Waiting 120s before next batch of restart attempts...")
                    for _ in range(120):
                        if self._stop_flag.is_set():
                            break
                        time.sleep(1)
                    # بعد از 120 ثانیه حلقه دوباره ادامه پیدا می‌کند و سه تلاش دیگر انجام می‌دهد
                    continue
            else:
                self._log("Proxy and internet OK.")
            time.sleep(5)
        self._log("[THREAD] Monitor thread exiting.")
        with self._thread_lock:
            self._monitor_thread = None


    def _log(self, msg):
        prefix = f"[{time.strftime('%H:%M:%S')}] "
        with open(LOG_FILE, "a", encoding="utf-8") as f:
            f.write(prefix + msg + "\n")
        print(prefix + msg)
