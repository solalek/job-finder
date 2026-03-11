FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    SEEN_FILE=/data/seen_vacancies.json

WORKDIR /app

RUN addgroup --system app && adduser --system --ingroup app app

COPY requirements.txt .
RUN pip install --upgrade pip && pip install -r requirements.txt

COPY bot.py prompt.txt .

RUN mkdir -p /data && chown -R app:app /app /data

USER app

VOLUME ["/data"]

CMD ["python", "bot.py"]
