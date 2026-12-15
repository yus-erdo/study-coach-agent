# Hardened multi-stage non-root container for Study Coach Agent (Cloud Run / Agent Engine)
FROM python:3.12-slim AS builder

WORKDIR /app
RUN pip install --no-cache-dir uv

COPY pyproject.toml README.md ./
COPY study_coach ./study_coach
COPY mcp_server ./mcp_server
COPY policies.yaml ./policies.yaml

RUN uv pip install --system --no-cache .

FROM python:3.12-slim AS runtime

RUN groupadd --system appgroup && useradd --system --gid appgroup appuser
WORKDIR /app

COPY --from=builder /usr/local/lib/python3.12/site-packages /usr/local/lib/python3.12/site-packages
COPY --from=builder /usr/local/bin /usr/local/bin
COPY --from=builder /app/study_coach ./study_coach
COPY --from=builder /app/mcp_server ./mcp_server
COPY --from=builder /app/policies.yaml ./policies.yaml

RUN mkdir -p /app/data && chown -R appuser:appgroup /app
USER appuser

ENV PYTHONUNBUFFERED=1 \
    APP_ENV=production \
    PORT=8080

EXPOSE 8080

CMD ["uvicorn", "study_coach.a2a_server:a2a_app", "--host", "0.0.0.0", "--port", "8080"]
