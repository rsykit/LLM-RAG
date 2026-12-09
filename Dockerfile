# ---------- Stage 1: build the React app ----------
FROM node:24-slim AS web
WORKDIR /web
COPY frontend/package.json frontend/package-lock.json ./
RUN npm ci
COPY frontend/ ./
RUN npm run build

# ---------- Stage 2: Python API that also serves the React build ----------
FROM python:3.11-slim

# AWS Lambda Web Adapter: lets this normal web server run on Lambda.
# Outside Lambda it does nothing, so the same image runs locally.
COPY --from=public.ecr.aws/awsguru/aws-lambda-adapter:0.8.4 /lambda-adapter /opt/extensions/lambda-adapter

ENV PORT=8080 \
    PYTHONUNBUFFERED=1 \
    AWS_LWA_READINESS_CHECK_PATH=/api/health \
    AWS_LWA_ASYNC_INIT=true \
    TIKTOKEN_CACHE_DIR=/opt/tiktoken

WORKDIR /app
COPY requirements-api.txt .
RUN pip install --no-cache-dir -r requirements-api.txt

# tiktoken downloads its tokenizer on first use; Lambda's disk is read-only,
# so fetch it now, at build time
RUN python -c "import tiktoken; tiktoken.get_encoding('cl100k_base')"

COPY src/ src/
COPY api/ api/
COPY data/olist.db data/olist.db
COPY index/ index/
COPY --from=web /web/dist frontend/dist

EXPOSE 8080
CMD ["sh", "-c", "uvicorn api.main:app --host 0.0.0.0 --port ${PORT}"]
