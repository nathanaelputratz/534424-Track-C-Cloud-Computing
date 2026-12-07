#!/usr/bin/env bash
set -euo pipefail

REGION="${AWS_REGION:-us-east-1}"
BUCKET_NAME="${1:-${BUCKET_NAME:-lab-equipment-data}}"
FUNCTION_NAME="${FUNCTION_NAME:-lab-equipment-handler}"
LOG_GROUP="/aws/lambda/${FUNCTION_NAME}"

echo "1. Removing Lambda Function URL (${FUNCTION_NAME})"
if aws lambda get-function-url-config --function-name "$FUNCTION_NAME" --region "$REGION" >/dev/null 2>&1; then
  aws lambda delete-function-url-config \
    --function-name "$FUNCTION_NAME" \
    --region "$REGION"
  echo "   Deleted Function URL configuration."
else
  echo "   Function URL not present (already clean)."
fi
echo

echo "2. Deleting Lambda function (${FUNCTION_NAME})"
if aws lambda get-function --function-name "$FUNCTION_NAME" --region "$REGION" >/dev/null 2>&1; then
  aws lambda delete-function \
    --function-name "$FUNCTION_NAME" \
    --region "$REGION"
  echo "   Deleted Lambda function ${FUNCTION_NAME}."
else
  echo "   Lambda function not present (already clean)."
fi
echo

echo "3. Emptying and deleting S3 bucket (${BUCKET_NAME})"
if aws s3api head-bucket --bucket "$BUCKET_NAME" 2>/dev/null; then
  aws s3 rm "s3://${BUCKET_NAME}" --recursive --region "$REGION" || true
  aws s3api delete-bucket --bucket "$BUCKET_NAME" --region "$REGION"
  echo "   Emptied and deleted S3 bucket ${BUCKET_NAME}."
else
  echo "   S3 bucket ${BUCKET_NAME} not present (already clean)."
fi
echo

echo "4. Deleting CloudWatch Log Group (${LOG_GROUP})"
if aws logs describe-log-groups \
  --log-group-name-prefix "$LOG_GROUP" \
  --region "$REGION" \
  --query "logGroups[?logGroupName=='${LOG_GROUP}'].logGroupName" \
  --output text 2>/dev/null | grep -q "^${LOG_GROUP}$"; then
  aws logs delete-log-group \
    --log-group-name "$LOG_GROUP" \
    --region "$REGION"
  echo "   Deleted log group ${LOG_GROUP}."
else
  echo "   Log group ${LOG_GROUP} not present (already clean)."
fi
echo

echo "5. Final verification"
aws lambda get-function --function-name "$FUNCTION_NAME" --region "$REGION" >/dev/null 2>&1 \
  && echo "   [WARN] Lambda ${FUNCTION_NAME} still exists" \
  || echo "   [CLEANED] Lambda ${FUNCTION_NAME} removed"
aws s3api head-bucket --bucket "$BUCKET_NAME" 2>/dev/null \
  && echo "   [WARN] S3 bucket ${BUCKET_NAME} still exists" \
  || echo "   [CLEANED] S3 bucket ${BUCKET_NAME} removed"
echo "Cleanup complete."
