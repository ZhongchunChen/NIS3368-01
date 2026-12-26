# Dockerfile for the internal Jiaoliu FastAPI AI microservice.
FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    ANONYMIZED_TELEMETRY=FALSE \
    TZ=Asia/Shanghai \
    AI_SERVICE_HOST=0.0.0.0 \
    AI_SERVICE_PORT=8000 \
    CHROMA_PERSIST_DIR=/data/chroma

RUN apt-get update \
    && apt-get install -y --no-install-recommends tzdata \
    && rm -rf /var/lib/apt/lists/* \
    && useradd -r -u 10001 -m appuser

WORKDIR /app
COPY requirements.lock ./
RUN pip install --no-cache-dir -r requirements.lock

COPY app ./app
COPY worker ./worker

RUN mkdir -p /data/chroma \
    && chown -R appuser:appuser /app /data/chroma

USER appuser
EXPOSE 8000

CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000", "--no-access-log"]
