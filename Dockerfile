FROM python:3.14-slim
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 PYTHONUTF8=1
WORKDIR /app
COPY requirements.txt ./
RUN pip install --no-cache-dir -r requirements.txt \
    && useradd --create-home --uid 10001 userbot \
    && mkdir -p /app/data /app/logs \
    && chown -R userbot:userbot /app/data /app/logs
COPY userbot ./userbot
COPY recruitflow ./recruitflow
USER userbot
EXPOSE 8000
CMD ["python", "-m", "recruitflow", "--host", "0.0.0.0"]
