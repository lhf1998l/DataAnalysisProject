FROM python:3.11-slim

WORKDIR /app

COPY requirements.txt ./
RUN pip install --no-cache-dir -r requirements.txt

COPY app.py ./
COPY batch_engine.py ./

ENV HOST=0.0.0.0 \
    PORT=8765

EXPOSE 8765

CMD ["python", "app.py"]
