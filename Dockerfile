FROM python:3.12-slim-bookworm

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    TZ=Asia/Kolkata \
    PLAYWRIGHT_BROWSERS_PATH=/opt/playwright

WORKDIR /app/Backend
COPY Backend/requirements.txt .
RUN python -m pip install --no-cache-dir -r requirements.txt \
    && apt-get update \
    && DEBIAN_FRONTEND=noninteractive apt-get install -y --no-install-recommends tzdata \
    && python -m playwright install --with-deps chromium \
    && rm -rf /var/lib/apt/lists/*

# The scheduler writes status at the backend root and persists sessions under data/.
RUN useradd --uid 10001 --create-home engine \
    && mkdir source data \
    && touch system_status.json \
    && chown engine:engine source data system_status.json
COPY Backend/brokers/ brokers/
COPY Backend/modules/ modules/
COPY Backend/services/ services/
COPY Backend/trading_automation_service.py .

USER engine
EXPOSE 8080
CMD ["python", "trading_automation_service.py"]
