# One container for the public demo (e.g. a Hugging Face Docker Space): API on localhost only, dashboard on :7860.
# Built from the repo root with the demo database at demo/demo.db. Set GEMINI_API_KEY (or GROQ_API_KEY) as a secret.
FROM node:22-bookworm-slim AS web
WORKDIR /web
COPY frontend/package*.json ./
RUN npm ci
COPY frontend/ ./
RUN npm run build

FROM node:22-bookworm-slim AS node

FROM python:3.12-slim-bookworm
COPY --from=node /usr/local/bin/node /usr/local/bin/node
RUN useradd -m -u 1000 user
WORKDIR /home/user/app
COPY backend/pyproject.toml backend/pyproject.toml
COPY backend/app backend/app
RUN pip install --no-cache-dir ./backend
# bake the small embedding model into the image so search never downloads at runtime
ENV AGENTFORGE_MODEL_CACHE=/opt/models
RUN python -c "from fastembed import TextEmbedding; TextEmbedding('BAAI/bge-small-en-v1.5', cache_dir='/opt/models')" && chown -R user:user /opt/models
COPY --from=web /web/.next/standalone web/
COPY --from=web /web/.next/static web/.next/static
COPY demo/demo.db data/agentforge.db
COPY deploy/huggingface/start.sh start.sh
RUN chown -R user:user /home/user/app && chmod +x start.sh
USER user
ENV DATABASE_URL=sqlite:////home/user/app/data/agentforge.db \
    AGENTFORGE_DEMO=1 AGENTFORGE_LLM_RPM=10 \
    AGENTFORGE_API_URL=http://127.0.0.1:8200 \
    PORT=7860 HOSTNAME=0.0.0.0 NEXT_TELEMETRY_DISABLED=1
EXPOSE 7860
CMD ["./start.sh"]
