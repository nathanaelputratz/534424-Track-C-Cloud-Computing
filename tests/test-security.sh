#!/usr/bin/env bash
set -euo pipefail

# Active security and negative validation tests for Track C Serverless API.

if [ $# -lt 1 ]; then
  echo "Usage: $0 <FUNCTION_URL> [BUCKET_NAME]"
  echo "Example: $0 https://<url-id>.lambda-url.us-east-1.on.aws lab-equipment-data"
  exit 1
fi

BASE_URL="${1%/}"
BUCKET_NAME="${2:-lab-equipment-data}"
REGION="${AWS_REGION:-us-east-1}"

PASS=0
FAIL=0

assert_status() {
  local label="$1"
  local expected="$2"
  local actual="$3"
  local body="$4"
  if [ "$actual" = "$expected" ]; then
    echo "[PASS] ${label} -> HTTP ${actual}"
    PASS=$((PASS + 1))
  else
    echo "[FAIL] ${label} -> expected HTTP ${expected}, got HTTP ${actual}"
    FAIL=$((FAIL + 1))
  fi
  echo "       Body: ${body}"
}

call_api() {
  local method="$1"
  local path="$2"
  local data="${3:-}"
  if [ -n "$data" ]; then
    curl -sS -w "\n%{http_code}" -X "$method" "${BASE_URL}${path}" \
      -H "Content-Type: application/json" \
      -d "$data"
  else
    curl -sS -w "\n%{http_code}" -X "$method" "${BASE_URL}${path}"
  fi
}

echo "=== Security & Negative Validation Test Suite ==="
echo "Endpoint : ${BASE_URL}"
echo "Bucket   : ${BUCKET_NAME}"
echo

# Setup temporary item for S3 & immutability tests
SETUP_OUT=$(call_api POST "/equipment" '{"name":"Security Test Probe","category":"tool","assetTag":"LAB-SEC-01","condition":"good"}')
SETUP_CODE=$(echo "$SETUP_OUT" | tail -n 1)
SETUP_BODY=$(echo "$SETUP_OUT" | sed '$d')
assert_status "0. Setup temporary equipment" "201" "$SETUP_CODE" "$SETUP_BODY"

ITEM_ID=$(echo "$SETUP_BODY" | python3 -c "import sys, json; print(json.load(sys.stdin)['id'])")
ORIG_CREATED=$(echo "$SETUP_BODY" | python3 -c "import sys, json; print(json.load(sys.stdin)['createdAt'])")
echo

# 1. Direct S3 public access must be denied (403)
S3_URL="https://${BUCKET_NAME}.s3.${REGION}.amazonaws.com/equipment/${ITEM_ID}.json"
S3_CODE=$(curl -sS -o /dev/null -w "%{http_code}" "$S3_URL")
assert_status "1. Direct public S3 object access blocked (${S3_URL})" "403" "$S3_CODE" "(AccessDenied expected)"

# 2. Missing required fields -> 400
OUT=$(call_api POST "/equipment" '{}')
assert_status "2. POST missing name and category" "400" "$(echo "$OUT" | tail -n 1)" "$(echo "$OUT" | sed '$d')"

# 3. Invalid category -> 400
OUT=$(call_api POST "/equipment" '{"name":"X","category":"unknown_cat"}')
assert_status "3. POST invalid category enum" "400" "$(echo "$OUT" | tail -n 1)" "$(echo "$OUT" | sed '$d')"

# 4. Invalid condition -> 400
OUT=$(call_api POST "/equipment" '{"name":"X","category":"sensor","condition":"broken"}')
assert_status "4. POST invalid condition enum" "400" "$(echo "$OUT" | tail -n 1)" "$(echo "$OUT" | sed '$d')"

# 5. Malformed JSON & non-object JSON -> 400
OUT=$(call_api POST "/equipment" '{not-valid-json')
assert_status "5a. POST malformed JSON body" "400" "$(echo "$OUT" | tail -n 1)" "$(echo "$OUT" | sed '$d')"

OUT=$(call_api POST "/equipment" '["not","an","object"]')
assert_status "5b. POST non-object JSON array" "400" "$(echo "$OUT" | tail -n 1)" "$(echo "$OUT" | sed '$d')"

# 6. Borrow without borrower -> 400
OUT=$(call_api PUT "/equipment/${ITEM_ID}" '{"status":"borrowed"}')
assert_status "6. PUT status=borrowed without borrower" "400" "$(echo "$OUT" | tail -n 1)" "$(echo "$OUT" | sed '$d')"

# 7. Attempt to tamper with immutable fields (id & createdAt)
OUT=$(call_api PUT "/equipment/${ITEM_ID}" '{"id":"tampered-id","createdAt":"1999-01-01T00:00:00Z","condition":"fair"}')
TAMP_CODE=$(echo "$OUT" | tail -n 1)
TAMP_BODY=$(echo "$OUT" | sed '$d')
NEW_ID=$(echo "$TAMP_BODY" | python3 -c "import sys, json; print(json.load(sys.stdin).get('id',''))")
NEW_CREATED=$(echo "$TAMP_BODY" | python3 -c "import sys, json; print(json.load(sys.stdin).get('createdAt',''))")
if [ "$TAMP_CODE" = "200" ] && [ "$NEW_ID" = "$ITEM_ID" ] && [ "$NEW_CREATED" = "$ORIG_CREATED" ]; then
  echo "[PASS] 7. Immutable fields (id, createdAt) protected against PUT tampering"
  PASS=$((PASS + 1))
else
  echo "[FAIL] 7. Immutable fields were altered! id=${NEW_ID}, createdAt=${NEW_CREATED}"
  FAIL=$((FAIL + 1))
fi
echo "       Body: ${TAMP_BODY}"

# 8. Non-existent ID & unknown route -> clean 404 (no stack trace)
OUT=$(call_api GET "/equipment/non-existent-id-0000")
assert_status "8a. GET non-existent equipment ID" "404" "$(echo "$OUT" | tail -n 1)" "$(echo "$OUT" | sed '$d')"

OUT=$(call_api GET "/admin")
assert_status "8b. GET unknown route /admin" "404" "$(echo "$OUT" | tail -n 1)" "$(echo "$OUT" | sed '$d')"

# Cleanup temporary item
OUT=$(call_api DELETE "/equipment/${ITEM_ID}")
assert_status "9. Cleanup temporary equipment" "200" "$(echo "$OUT" | tail -n 1)" "$(echo "$OUT" | sed '$d')"

echo
echo "=== Summary: ${PASS} passed, ${FAIL} failed ==="
[ "$FAIL" -eq 0 ]
