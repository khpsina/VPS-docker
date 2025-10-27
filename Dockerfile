FROM python:3.10-slim

WORKDIR /app
ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1

# نصب ابزارهای لازم برای SSH و اتصال SOCKS5
RUN apt-get update && apt-get install -y --no-install-recommends \
    openssh-client sshpass iputils-ping net-tools curl && \
    rm -rf /var/lib/apt/lists/*
    
RUN pip install --no-cache-dir python-dotenv requests[socks] pysocks

# کپی پروژه به داخل ایمیج
COPY . /app

# نصب پکیج‌های پایتون مورد نیاز
RUN pip install --no-cache-dir python-dotenv requests

# پورت پیش‌فرض برای SOCKS5 proxy
EXPOSE 1080

# اجرای پروکسی
CMD ["python", "run_proxy.py"]
