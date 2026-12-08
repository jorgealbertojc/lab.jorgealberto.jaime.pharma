#!/usr/bin/env bash
# Borra el contenedor y el volumen persistente de Floci (solo desarrollo).
set -euo pipefail

source "$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)/_common.sh"

cd "${ROOT_DIR}"

if [[ "${1:-}" != "--yes" ]]; then
  read -r -p "Esto borra TODOS los datos de Floci. ¿Continuar? [y/N] " answer
  case "${answer}" in
    y|Y|yes|YES) ;;
    *) echo "Cancelado."; exit 0 ;;
  esac
fi

PROJECT_NAME="$(basename "${ROOT_DIR}")"

echo "Eliminando contenedor aws_floci..."
docker compose rm -sf aws_floci >/dev/null 2>&1 || true

echo "Eliminando volumen aws_floci_data..."
VOLUME="$(docker volume ls -q \
  --filter "label=com.docker.compose.project=${PROJECT_NAME}" \
  --filter 'label=com.docker.compose.volume=aws_floci_data')"

if [[ -n "${VOLUME}" ]]; then
  docker volume rm ${VOLUME} >/dev/null
  echo "Volumen eliminado: ${VOLUME}"
else
  echo "No se encontró el volumen (puede que ya estuviera borrado)."
fi

echo "Reset completado. Ejecuta scripts/floci/up.sh para recrear Floci."
