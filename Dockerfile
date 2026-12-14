FROM python:3.12-slim

# WeasyPrint (PDFs) needs Pango; Liberation Sans is a free Arial look-alike.
RUN apt-get update && apt-get install -y --no-install-recommends \
        libpango-1.0-0 libpangoft2-1.0-0 libharfbuzz-subset0 fonts-liberation tzdata \
    && rm -rf /var/lib/apt/lists/*

ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 TZ=America/Chicago
WORKDIR /app
COPY requirements.txt requirements-server.txt ./
RUN pip install --no-cache-dir -r requirements-server.txt
COPY . .

ENV PORT=8000
EXPOSE 8000
# one process with threads: keeps sign-in codes and login limits in one place, and avoids two processes upgrading the database at once
CMD gunicorn --bind 0.0.0.0:${PORT} --workers 1 --threads 8 --timeout 120 wsgi:app
