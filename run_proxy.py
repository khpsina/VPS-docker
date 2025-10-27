import signal
import os
import time
from services.ssh_proxy import SshProxy
from utils.logger import setup_logger

LOG_FILE = "./logs/ssh_proxy.log"
os.makedirs(os.path.dirname(LOG_FILE), exist_ok=True)
main_logger = setup_logger("ssh_proxy", LOG_FILE)

if __name__ == "__main__":
    proxy = SshProxy()  # config از env میاد

    def stop_proxy(sig, frame):
        print("Stopping SSH proxy...")
        proxy.stop()
        main_logger.info("SSH SOCKS5 proxy stopped.")
        print("Shutdown complete.")

    signal.signal(signal.SIGINT, stop_proxy)
    signal.signal(signal.SIGTERM, stop_proxy)

    # شروع پروکسی و مانیتورینگ
    proxy.launch()
    print("SSH proxy is running. Press Ctrl+C to stop.")

    # حلقه اصلی برای نگه داشتن برنامه
    try:
        while True:
            time.sleep(1)
    except KeyboardInterrupt:
        if proxy:
            proxy.stop(None,None)

