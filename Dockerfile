FROM node:20 AS frontend

WORKDIR /build
RUN npm install -g pnpm@9
COPY chatbot-gui/package.json chatbot-gui/pnpm-lock.yaml ./
RUN pnpm install --frozen-lockfile
COPY chatbot-gui/ ./
RUN pnpm run build

FROM python:3.11-slim

WORKDIR /app
COPY chatbot-server/requirements-runtime.txt ./
RUN pip install --no-cache-dir -r requirements-runtime.txt
COPY chatbot-server/ ./
COPY --from=frontend /build/build ./static

ENV OWNCHAT_DATA_DIR=/app/data \
    PORT=3035
EXPOSE 3035
VOLUME ["/app/data"]

CMD ["python", "main.py"]
