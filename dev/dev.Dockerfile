# Development image: reproduces the environment the organizers labeled commits in.
# Same base digest, same package versions, sqlglot on PYTHONPATH, SKIP_INTEGRATION=0.
FROM python:3.13-slim@sha256:e48f59cdba69a3cbd9ed2cf0f348d90d45a8d350d98134cf1070bc106ee9ed90
RUN apt-get update && apt-get install -y --no-install-recommends git && rm -rf /var/lib/apt/lists/*
COPY blast-radius-sample/requirements.lock /tmp/requirements.lock
RUN pip install --no-cache-dir -r /tmp/requirements.lock coverage==7.10.7
RUN git init -q /sqlglot && cd /sqlglot \
    && git fetch -q --depth 1 https://github.com/tobymao/sqlglot.git eb11aec4be8cb2122afe713a4816662c3f0fb2fa \
    && git checkout -q FETCH_HEAD && rm -rf .git
ENV PYTHONPATH=/sqlglot SKIP_INTEGRATION=0 PYTHONDONTWRITEBYTECODE=1
WORKDIR /sqlglot
