FROM python:3.12-slim
RUN apt-get update && apt-get install -y --no-install-recommends gcc libffi-dev libssl-dev git && rm -rf /var/lib/apt/lists/*
WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY . .
RUN mkdir -p /data
ENV DATA_DIR=/data PYTHONUNBUFFERED=1 PORT=8080
EXPOSE 8080
CMD gunicorn -w 1 --threads 16 -b 0.0.0.0:${PORT} --timeout 120 app:app
