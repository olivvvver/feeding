FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    TZ=Asia/Shanghai

WORKDIR /app

COPY requirements.txt ./
RUN pip install --no-cache-dir -r requirements.txt

COPY app ./app

# 非 root 运行；数据目录在宿主机 ./data（uid 1000 与宿主机普通用户一致）
RUN useradd --create-home --uid 1000 feeding \
    && mkdir -p /app/data/uploads /app/data/backups \
    && chown -R feeding:feeding /app

USER feeding
EXPOSE 8898

HEALTHCHECK --interval=30s --timeout=5s --start-period=15s --retries=3 \
    CMD python -c "import urllib.request,sys; sys.exit(0 if urllib.request.urlopen('http://127.0.0.1:8898/healthz', timeout=3).status == 200 else 1)"

# 仅监听本机回环：对外由同机 Cloudflare Tunnel (host 网络) 转发到 127.0.0.1:8898
CMD ["gunicorn", "--bind", "127.0.0.1:8898", "--workers", "2", "--threads", "4", \
     "--access-logfile", "-", "--error-logfile", "-", "--log-level", "info", \
     "app:create_app()"]
