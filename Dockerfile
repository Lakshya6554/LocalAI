FROM node:22-bookworm-slim AS web
WORKDIR /build
COPY desktop/package*.json ./
RUN ELECTRON_SKIP_BINARY_DOWNLOAD=1 npm ci --no-audit --no-fund
COPY desktop/index.html desktop/vite.config.js ./
COPY desktop/src ./src
RUN npm run build

FROM python:3.13-slim-bookworm
ENV PYTHONUNBUFFERED=1 HF_HUB_DISABLE_TELEMETRY=1
WORKDIR /app
RUN pip install --no-cache-dir --index-url https://download.pytorch.org/whl/cpu torch
COPY pyproject.toml .
COPY src ./src
RUN pip install --no-cache-dir .
COPY --from=web /build/dist ./web
ENTRYPOINT ["python", "-m", "localai.server"]
CMD ["--host", "0.0.0.0", "--workspace", "/workspace", "--documents", "/documents", "--assets", "/app/web", "--prepare-model"]
