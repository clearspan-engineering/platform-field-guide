# One image, two roles (both in GKE, deploy/k8s):
#   collector CronJob:  footprint run --dest gs://<bucket>
#   site Deployment:    footprint serve --root gs://<bucket> --host 0.0.0.0   (probes: /healthz)
FROM python:3.15-slim

# cairo renders the PNG; Roboto keeps the PNG's type identical to the web diagram.
RUN apt-get update \
 && apt-get install -y --no-install-recommends libcairo2 fonts-roboto fonts-roboto-unhinted \
 && rm -rf /var/lib/apt/lists/*

WORKDIR /app
COPY pyproject.toml README.md ./
COPY src ./src
RUN pip install --no-cache-dir ".[gcp,png]"
COPY config ./config

ENV FOOTPRINT_CONFIG=/app/config/overrides.yaml \
    PYTHONUNBUFFERED=1
RUN useradd --uid 10001 --create-home app
USER app

ENTRYPOINT ["footprint"]
CMD ["serve", "--host", "0.0.0.0"]
