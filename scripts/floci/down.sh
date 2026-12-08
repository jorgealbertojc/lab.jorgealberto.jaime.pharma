#!/usr/bin/env bash
# Detiene Floci sin borrar el volumen persistente.
set -euo pipefail

source "$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)/_common.sh"

cd "${ROOT_DIR}"

echo "Deteniendo aws_floci (los datos se conservan)..."
docker compose stop aws_floci
echo "Floci detenido."
