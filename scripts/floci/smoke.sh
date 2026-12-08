#!/usr/bin/env bash
# Smoke test de Floci: S3 + DynamoDB de ida y vuelta.
# Crea recursos temporales y los elimina siempre al terminar.
set -euo pipefail

source "$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)/_common.sh"

require_aws_cli

SUFFIX="$(date +%s)-$$"
BUCKET="pharma-smoke-${SUFFIX}"
TABLE="pharma-smoke-${SUFFIX}"
TMP_FILE="$(mktemp)"
TMP_OUT="$(mktemp)"

cleanup() {
  aws_cli s3 rb "s3://${BUCKET}" --force >/dev/null 2>&1 || true
  aws_cli dynamodb delete-table --table-name "${TABLE}" >/dev/null 2>&1 || true
  rm -f "${TMP_FILE}" "${TMP_OUT}"
}
trap cleanup EXIT

echo "=== Health ==="
curl -fsS "${AWS_ENDPOINT_URL}/_floci/health" >/dev/null
echo "Floci responde."

echo "=== S3 ==="
aws_cli s3 mb "s3://${BUCKET}" >/dev/null
printf 'floci-ok\n' > "${TMP_FILE}"
aws_cli s3 cp "${TMP_FILE}" "s3://${BUCKET}/smoke.txt" >/dev/null
aws_cli s3 cp "s3://${BUCKET}/smoke.txt" "${TMP_OUT}" >/dev/null
grep -q 'floci-ok' "${TMP_OUT}"
echo "S3 OK (${BUCKET})."

echo "=== DynamoDB ==="
aws_cli dynamodb create-table \
  --table-name "${TABLE}" \
  --attribute-definitions AttributeName=pk,AttributeType=S \
  --key-schema AttributeName=pk,KeyType=HASH \
  --billing-mode PAY_PER_REQUEST >/dev/null
aws_cli dynamodb put-item \
  --table-name "${TABLE}" \
  --item '{"pk":{"S":"demo"},"value":{"S":"floci-ok"}}' >/dev/null
VALUE="$(aws_cli dynamodb get-item \
  --table-name "${TABLE}" \
  --key '{"pk":{"S":"demo"}}' \
  --query 'Item.value.S' \
  --output text)"
[[ "${VALUE}" == "floci-ok" ]]
echo "DynamoDB OK (${TABLE})."

echo "Smoke test completado."
