FROM python:3.12-slim-bookworm
WORKDIR /app
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
RUN groupadd -g 10001 csr && useradd -u 10001 -g 10001 csr \
    && install -d -o csr -g csr -m 0700 /var/lib/csr /backup
COPY requirements.lock ./requirements.lock
RUN python -m pip install --no-cache-dir --disable-pip-version-check --only-binary=:all: -r requirements.lock
COPY backend ./backend
USER csr
CMD ["python", "-m", "backend", "serve"]
