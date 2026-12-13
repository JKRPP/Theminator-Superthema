FROM python:3.12-slim

WORKDIR /app

COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY app ./app
COPY static ./static

RUN useradd --system --uid 1000 superthema \
    && mkdir -p /data \
    && chown superthema /data
USER superthema

ENV DB_PATH=/data/superthema.db

EXPOSE 8000

# Proxy headers so rate limiting sees the real client IP behind the reverse proxy
CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000", "--proxy-headers", "--forwarded-allow-ips", "*"]
