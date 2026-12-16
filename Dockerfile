FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    HOST=0.0.0.0 \
    PORT=8000 \
    DATABASE_PATH=/data/finance.db

WORKDIR /app
COPY --chown=10001:10001 app.py integration_providers.py ./
COPY --chown=10001:10001 static ./static
RUN mkdir -p /data && chown 10001:10001 /data

USER 10001:10001
EXPOSE 8000
CMD ["python", "app.py"]
