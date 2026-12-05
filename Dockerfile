FROM python:3.11-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1

WORKDIR /app

COPY pyproject.toml README.md ./
COPY app ./app
# Override for a faster regional mirror, e.g. a Tsinghua/aliyun index.
ARG PIP_INDEX_URL=https://pypi.org/simple
RUN pip install --index-url "$PIP_INDEX_URL" --upgrade "pip>=24.2" && \
    pip install --index-url "$PIP_INDEX_URL" ".[vectors]"

COPY alembic.ini ./
COPY alembic ./alembic

RUN mkdir -p /app/data
EXPOSE 8000

CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000"]
