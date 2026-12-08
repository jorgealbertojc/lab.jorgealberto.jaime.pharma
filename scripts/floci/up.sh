#!/usr/bin/env bash
# Levanta el servicio aws_floci y espera a que esté healthy.
set -euo pipefail

source "$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)/_common.sh"

cd "${ROOT_DIR}"

echo "Levantando aws_floci..."
docker compose up -d aws_floci

echo "Esperando healthcheck..."
wait_for_floci 90

echo "Floci listo en ${AWS_ENDPOINT_URL}"
curl -fsS "${AWS_ENDPOINT_URL}/_floci/health" >/dev/null \
  && echo "Healthcheck HTTP OK"
