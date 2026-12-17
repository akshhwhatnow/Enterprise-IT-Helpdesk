FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    HELPDESK_HOST=0.0.0.0 \
    HELPDESK_PORT=8000 \
    HELPDESK_DB_PATH=/data/helpdesk.db

WORKDIR /app

RUN groupadd --system helpdesk && useradd --system --gid helpdesk helpdesk \
    && mkdir -p /data && chown -R helpdesk:helpdesk /data

COPY requirements.txt ./
RUN pip install --no-cache-dir -r requirements.txt

COPY --chown=helpdesk:helpdesk config.py auth.py triage.py store.py server.py ./
COPY --chown=helpdesk:helpdesk static ./static

VOLUME ["/data"]

USER helpdesk

EXPOSE 8000

HEALTHCHECK --interval=30s --timeout=5s --start-period=5s --retries=3 \
  CMD python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8000/api/health', timeout=3)" || exit 1

CMD ["python", "server.py"]
