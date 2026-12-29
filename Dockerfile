# Production image
# Created On 5 November 2026

FROM python:3.13-slim AS build
WORKDIR /src
COPY requirements.lock pyproject.toml README.md LICENSE ./
RUN python -m venv /venv && /venv/bin/pip install --no-cache-dir --require-hashes -r requirements.lock
COPY hl7fhir ./hl7fhir
RUN /venv/bin/pip install --no-cache-dir --no-deps .

FROM python:3.13-slim
# production refuses to start with unsafe or missing settings; see .env.example.
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 PATH=/venv/bin:$PATH \
    ENVIRONMENT=production HOST=0.0.0.0 PORT=8000 MLLP_HOST=0.0.0.0 METRICS_PORT=9090
COPY --from=build /venv /venv
# the only folder the service may write to. a demo without DATABASE_URL keeps its sqlite file here.
RUN useradd --system --uid 10001 bridge && install -d -o 10001 /data
USER 10001
WORKDIR /data
EXPOSE 8000 2575 9090
# one image, three processes: serve-api, serve-mllp, worker.
CMD ["hl7fhir", "serve-api"]
