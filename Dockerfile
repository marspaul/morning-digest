FROM python:3.13-slim
RUN apt-get update && apt-get install -y --no-install-recommends rclone ca-certificates tzdata \
    && rm -rf /var/lib/apt/lists/*
ENV TZ=Asia/Taipei PYTHONUTF8=1 PYTHONUNBUFFERED=1
WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY digest ./digest
ENTRYPOINT ["python", "-m", "digest"]
