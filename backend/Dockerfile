FROM python:3.12-slim

WORKDIR /app

# Install system deps
RUN apt-get update && apt-get install -y --no-install-recommends \
    gcc \
    libpq-dev \
    && rm -rf /var/lib/apt/lists/*

# Install Python deps
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

# Copy source
COPY . .

# Non da amministratore: una falla in una dipendenza non deve valere tutto il
# container. L'applicazione non scrive file suoi.
RUN useradd --no-create-home --shell /usr/sbin/nologin nsh
USER nsh

EXPOSE 8000

CMD ["sh", "-c", "alembic upgrade head && python bootstrap.py && uvicorn app.main:app --host 0.0.0.0 --port ${PORT:-8000}"]
