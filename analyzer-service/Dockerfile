FROM python:3.11-slim

WORKDIR /app

COPY requirements.txt ./
RUN pip install --no-cache-dir -r requirements.txt \
    && apt-get update \
    && apt-get install -y --no-install-recommends curl \
    && rm -rf /var/lib/apt/lists/*

COPY app.py ./
COPY batch_engine.py ./
COPY daily_fetch.py ./
COPY rebuild_2026.py ./
COPY monthly_rebuild.py ./

ENV HOST=0.0.0.0 \
    PORT=8765

EXPOSE 8765

CMD ["python", "app.py"]
