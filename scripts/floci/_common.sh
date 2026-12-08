#!/usr/bin/env bash
# Utilidades comunes de los scripts de Floci.
# No ejecutar directamente: se carga con `source`.

set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
ROOT_DIR="$(cd "${SCRIPT_DIR}/../.." && pwd)"
FLOCI_CONTAINER="lab-aws-floci"

# Credenciales dummy: Floci no valida firmas reales.
export AWS_ENDPOINT_URL="${AWS_ENDPOINT_URL:-http://localhost:4566}"
export AWS_DEFAULT_REGION="${AWS_DEFAULT_REGION:-us-east-1}"
export AWS_ACCESS_KEY_ID="${AWS_ACCESS_KEY_ID:-test}"
export AWS_SECRET_ACCESS_KEY="${AWS_SECRET_ACCESS_KEY:-test}"
export AWS_EC2_METADATA_DISABLED=true

aws_cli() {
  command aws --endpoint-url "${AWS_ENDPOINT_URL}" "$@"
}

require_aws_cli() {
  if ! command -v aws >/dev/null 2>&1; then
    echo "ERROR: aws CLI no está instalado." >&2
    exit 1
  fi
}

wait_for_floci() {
  local attempts="${1:-60}"
  local status
  for _ in $(seq 1 "${attempts}"); do
    status="$(docker inspect --format='{{if .State.Health}}{{.State.Health.Status}}{{else}}none{{end}}' "${FLOCI_CONTAINER}" 2>/dev/null || echo missing)"
    if [[ "${status}" == "healthy" ]]; then
      return 0
    fi
    sleep 1
  done
  echo "ERROR: Floci no llegó a 'healthy' (estado: ${status:-missing})." >&2
  return 1
}
