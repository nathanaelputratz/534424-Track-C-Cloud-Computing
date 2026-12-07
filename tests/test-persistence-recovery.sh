#!/usr/bin/env bash
set -euo pipefail

REGION="${AWS_REGION:-us-east-1}"
BUCKET_NAME="${1:-${BUCKET_NAME:-lab-equipment-data}}"
FUNCTION_NAME="${FUNCTION_NAME:-lab-equipment-handler}"

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "${SCRIPT_DIR}/.." && pwd)"

get_url() {
  aws lambda get-function-url-config \
    --function-name "$FUNCTION_NAME" \
    --region "$REGION" \
    --query FunctionUrl \
    --output text | sed 's:/*$::'
}

BASE_URL="$(get_url)"
echo "=== Persistence & Failure/Recovery Test Suite ==="
echo "Region       : ${REGION}"
echo "Bucket       : ${BUCKET_NAME}"
echo "Function     : ${FUNCTION_NAME}"
echo "Function URL : ${BASE_URL}"
echo

echo "================================================================"
echo "PART A: DATA PERSISTENCE TEST (Across Lambda Cold Start / Recycle)"
echo "================================================================"
CREATE_OUT=$(curl -sS -w "\n%{http_code}" -X POST "${BASE_URL}/equipment" \
  -H "Content-Type: application/json" \
  -d '{"name":"Oscilloscope Rigol DS1054Z","category":"measurement","assetTag":"LAB-OSC-001","condition":"good"}')
CREATE_CODE=$(echo "$CREATE_OUT" | tail -n 1)
CREATE_BODY=$(echo "$CREATE_OUT" | sed '$d')
echo "1. POST /equipment -> HTTP ${CREATE_CODE}"
echo "   ${CREATE_BODY}"

PERSIST_ID=$(echo "$CREATE_BODY" | python3 -c "import sys, json; print(json.load(sys.stdin)['id'])")
echo "   Persisted Item ID: ${PERSIST_ID}"

echo "2. Forcing Lambda container recycle (cold start) via configuration update..."
aws lambda update-function-configuration \
  --function-name "$FUNCTION_NAME" \
  --description "persistence-cold-start-check-$(date +%s)" \
  --region "$REGION" >/dev/null
aws lambda wait function-updated --function-name "$FUNCTION_NAME" --region "$REGION"

GET_AFTER_OUT=$(curl -sS -w "\n%{http_code}" "${BASE_URL}/equipment/${PERSIST_ID}")
GET_AFTER_CODE=$(echo "$GET_AFTER_OUT" | tail -n 1)
GET_AFTER_BODY=$(echo "$GET_AFTER_OUT" | sed '$d')
echo "3. GET /equipment/${PERSIST_ID} after cold start -> HTTP ${GET_AFTER_CODE}"
echo "   ${GET_AFTER_BODY}"

echo "4. Verifying S3 object metadata directly:"
aws s3api head-object \
  --bucket "$BUCKET_NAME" \
  --key "equipment/${PERSIST_ID}.json" \
  --region "$REGION" \
  --query '{ContentLength:ContentLength,ContentType:ContentType,ServerSideEncryption:ServerSideEncryption,LastModified:LastModified}'
echo

echo "================================================================"
echo "PART B: FAILURE & RECOVERY 1 (Misconfigured Storage -> Restore)"
echo "================================================================"
BAD_BUCKET="${BUCKET_NAME}-invalid-failure-test"
echo "1. Injecting failure: setting BUCKET_NAME=${BAD_BUCKET}..."
aws lambda update-function-configuration \
  --function-name "$FUNCTION_NAME" \
  --environment "Variables={BUCKET_NAME=${BAD_BUCKET}}" \
  --region "$REGION" >/dev/null
aws lambda wait function-updated --function-name "$FUNCTION_NAME" --region "$REGION"

FAIL_OUT=$(curl -sS -w "\n%{http_code}" "${BASE_URL}/equipment/${PERSIST_ID}")
echo "2. GET during injected failure -> HTTP $(echo "$FAIL_OUT" | tail -n 1)"
echo "   $(echo "$FAIL_OUT" | sed '$d')"

echo "3. Recovering: restoring BUCKET_NAME=${BUCKET_NAME}..."
aws lambda update-function-configuration \
  --function-name "$FUNCTION_NAME" \
  --environment "Variables={BUCKET_NAME=${BUCKET_NAME}}" \
  --region "$REGION" >/dev/null
aws lambda wait function-updated --function-name "$FUNCTION_NAME" --region "$REGION"

REC1_OUT=$(curl -sS -w "\n%{http_code}" "${BASE_URL}/equipment/${PERSIST_ID}")
echo "4. GET after configuration recovery -> HTTP $(echo "$REC1_OUT" | tail -n 1)"
echo "   $(echo "$REC1_OUT" | sed '$d')"
echo

echo "================================================================"
echo "PART C: FAILURE & RECOVERY 2 (Delete Lambda -> Reproducible Rebuild)"
echo "================================================================"
echo "1. Simulating compute loss: deleting Lambda function ${FUNCTION_NAME}..."
aws lambda delete-function --function-name "$FUNCTION_NAME" --region "$REGION"
echo "   Lambda deleted."

echo "2. Rebuilding compute via deploy/deploy.sh..."
"${REPO_ROOT}/deploy/deploy.sh" "$BUCKET_NAME"

NEW_URL="$(get_url)"
echo "3. Verifying previously persisted item via rebuilt Function URL (${NEW_URL})..."
REC2_OUT=$(curl -sS -w "\n%{http_code}" "${NEW_URL}/equipment/${PERSIST_ID}")
echo "   GET /equipment/${PERSIST_ID} -> HTTP $(echo "$REC2_OUT" | tail -n 1)"
echo "   $(echo "$REC2_OUT" | sed '$d')"

echo "4. Cleaning up temporary persistence test item..."
curl -sS -w "\nHTTP %{http_code}\n" -X DELETE "${NEW_URL}/equipment/${PERSIST_ID}"
echo
echo "=== All Persistence & Failure/Recovery tests completed! ==="
echo "New Function URL: ${NEW_URL}"
