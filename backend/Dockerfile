FROM python:3.12-slim
RUN apt-get update && apt-get install -y --no-install-recommends ffmpeg fonts-dejavu-core && rm -rf /var/lib/apt/lists/*
WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY . .
ENV PORT=10000 PYTHONUNBUFFERED=1
# one worker + threads: renders are queued one at a time and job state lives in memory
CMD gunicorn app:app --workers 1 --threads 4 --timeout 180 --bind 0.0.0.0:${PORT}
