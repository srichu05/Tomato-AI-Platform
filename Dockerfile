FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1

WORKDIR /app

COPY requirements.txt .
RUN pip install --upgrade pip && pip install -r requirements.txt

COPY packages/ ./packages/
COPY services/ ./services/
COPY db/ ./db/
COPY apps/refund_agent/ ./apps/refund_agent/

EXPOSE 8000

# RUN_IN_PROCESS_WORKER is checked automatically in services.gateway.main lifespan
CMD ["sh", "-c", "uvicorn services.gateway.main:app --host 0.0.0.0 --port ${PORT:-8000}"]
