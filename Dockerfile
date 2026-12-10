FROM python:3.11-slim
WORKDIR /app
ENV PYTHONPATH=/app/src PYTHONDONTWRITEBYTECODE=1 RACKCACHE_DB=/state/rackcache.db
COPY src/ src/
COPY tests/ tests/
COPY samples/ samples/
EXPOSE 19860
CMD ["python3", "-m", "rackcache", "serve", "--host", "0.0.0.0"]
