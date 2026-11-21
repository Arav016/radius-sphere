# Blast Radius submission.
# Same base image digest the organizers labeled commits in: its Python decides
# which sqlglot tests run, and the selector runs some of them for real.
FROM python:3.13-slim@sha256:e48f59cdba69a3cbd9ed2cf0f348d90d45a8d350d98134cf1070bc106ee9ed90

# Exact package versions of the labeling environment (PyPI only).
COPY blast-radius-sample/requirements.lock /tmp/requirements.lock
RUN pip install --no-cache-dir -r /tmp/requirements.lock && rm /tmp/requirements.lock

# sqlglot at the pinned commit, from its own repository (no git needed).
ARG SQLGLOT_COMMIT=eb11aec4be8cb2122afe713a4816662c3f0fb2fa
RUN python - <<'EOF'
import io, tarfile, urllib.request, os, shutil
commit = os.environ.get("SQLGLOT_COMMIT", "eb11aec4be8cb2122afe713a4816662c3f0fb2fa")
url = f"https://codeload.github.com/tobymao/sqlglot/tar.gz/{commit}"
data = urllib.request.urlopen(url, timeout=120).read()
with tarfile.open(fileobj=io.BytesIO(data)) as tar:
    tar.extractall("/opt", filter="data")
shutil.move(f"/opt/sqlglot-{commit}", "/opt/sqlglot")
EOF
# Precompiled bytecode: patched trees symlink to these caches, so running
# tests at scoring time does not recompile sqlglot (CPU time is charged).
RUN python -m compileall -q /opt/sqlglot/sqlglot /opt/sqlglot/tests \
    && chmod -R a+rX /opt/sqlglot

COPY selector /app/selector
COPY map /app/map
RUN python -m compileall -q /app/selector && chmod -R a+rX /app

WORKDIR /app
ENV PYTHONDONTWRITEBYTECODE=1 BR_SQLGLOT=/opt/sqlglot
CMD ["python", "-m", "selector.main"]
