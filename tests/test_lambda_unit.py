import importlib.util
import io
import json
import os
import sys
import types
import unittest
from pathlib import Path

try:
    import boto3  # noqa: F401
    from botocore.exceptions import ClientError
except ModuleNotFoundError:
    class ClientError(Exception):
        def __init__(self, error_response, operation_name):
            super().__init__(str(error_response))
            self.response = error_response
            self.operation_name = operation_name

    boto3_stub = types.ModuleType("boto3")
    boto3_stub.client = lambda *args, **kwargs: None
    botocore_stub = types.ModuleType("botocore")
    botocore_exc_stub = types.ModuleType("botocore.exceptions")
    botocore_exc_stub.ClientError = ClientError
    sys.modules["boto3"] = boto3_stub
    sys.modules["botocore"] = botocore_stub
    sys.modules["botocore.exceptions"] = botocore_exc_stub


REPO_ROOT = Path(__file__).resolve().parents[1]
LAMBDA_PATH = REPO_ROOT / "lambda" / "lambda_function.py"


class FakePaginator:
    def __init__(self, fake_s3):
        self._s3 = fake_s3

    def paginate(self, Bucket, Prefix=""):
        bucket_store = self._s3._get_bucket(Bucket)
        contents = [
            {"Key": k}
            for k in sorted(bucket_store.keys())
            if k.startswith(Prefix)
        ]
        yield {"Contents": contents} if contents else {}


class FakeS3Client:
    def __init__(self, valid_buckets):
        self.buckets = {name: {} for name in valid_buckets}

    def _get_bucket(self, bucket):
        if bucket not in self.buckets:
            raise ClientError(
                {"Error": {"Code": "NoSuchBucket", "Message": "The specified bucket does not exist"}},
                "S3Operation",
            )
        return self.buckets[bucket]

    def put_object(self, Bucket, Key, Body, ContentType="application/json"):
        store = self._get_bucket(Bucket)
        store[Key] = Body if isinstance(Body, bytes) else Body.encode("utf-8")

    def get_object(self, Bucket, Key):
        store = self._get_bucket(Bucket)
        if Key not in store:
            raise ClientError(
                {"Error": {"Code": "NoSuchKey", "Message": "The specified key does not exist"}},
                "GetObject",
            )
        return {"Body": io.BytesIO(store[Key])}

    def delete_object(self, Bucket, Key):
        store = self._get_bucket(Bucket)
        store.pop(Key, None)

    def get_paginator(self, operation_name):
        assert operation_name == "list_objects_v2"
        return FakePaginator(self)


def load_lambda_module():
    spec = importlib.util.spec_from_file_location("lambda_function", LAMBDA_PATH)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def make_event(method, raw_path, body=None):
    ev = {
        "requestContext": {"http": {"method": method}},
        "rawPath": raw_path,
    }
    if body is not None:
        ev["body"] = body if isinstance(body, str) else json.dumps(body)
    return ev


class LambdaHandlerUnitTests(unittest.TestCase):
    def setUp(self):
        os.environ["BUCKET_NAME"] = "lab-equipment-data"
        self.mod = load_lambda_module()
        self.fake_s3 = FakeS3Client(["lab-equipment-data"])
        self.mod.s3 = self.fake_s3

    def _call(self, method, path, body=None):
        resp = self.mod.lambda_handler(make_event(method, path, body), None)
        return resp["statusCode"], json.loads(resp["body"])

    def test_create_and_read_equipment(self):
        code, created = self._call(
            "POST",
            "/equipment",
            {
                "name": "  Raspberry Pi 4 Model B  ",
                "category": "microcontroller",
                "assetTag": " LAB-RPI-001 ",
                "condition": "good",
            },
        )
        self.assertEqual(code, 201)
        self.assertEqual(created["name"], "Raspberry Pi 4 Model B")
        self.assertEqual(created["assetTag"], "LAB-RPI-001")
        self.assertEqual(created["status"], "available")
        self.assertEqual(created["borrower"], "")
        self.assertTrue(created["id"])

        code, single = self._call("GET", f"/equipment/{created['id']}")
        self.assertEqual(code, 200)
        self.assertEqual(single["id"], created["id"])

        code, items = self._call("GET", "/equipment")
        self.assertEqual(code, 200)
        self.assertEqual(len(items), 1)

    def test_create_validation_and_negative_inputs(self):
        # Missing required fields / whitespace-only name
        for payload in (
            {},
            {"name": "   ", "category": "sensor"},
            {"name": "DHT22", "category": "invalid_cat"},
            {"name": "DHT22", "category": "sensor", "condition": "broken"},
            {"name": 12345, "category": "sensor"},
        ):
            code, body = self._call("POST", "/equipment", payload)
            self.assertEqual(code, 400, f"Expected 400 for {payload}, got {code}: {body}")

        # Malformed JSON & non-object JSON must return 400 (never 500)
        for raw in ("{bad json", "[]", '"just-a-string"', "42"):
            code, body = self._call("POST", "/equipment", raw)
            self.assertEqual(code, 400, f"Expected 400 for {raw}, got {code}: {body}")

    def test_borrow_return_and_maintenance_lifecycle(self):
        _, item = self._call(
            "POST", "/equipment", {"name": "Digital Multimeter", "category": "measurement"}
        )
        item_id = item["id"]

        code, borrowed = self._call(
            "PUT",
            f"/equipment/{item_id}",
            {"status": "borrowed", "borrower": "Rina", "dueDate": "2026-12-20"},
        )
        self.assertEqual(code, 200)
        self.assertEqual(borrowed["status"], "borrowed")
        self.assertEqual(borrowed["borrower"], "Rina")

        # Cannot clear borrower while item remains borrowed
        code, _ = self._call("PUT", f"/equipment/{item_id}", {"borrower": "   "})
        self.assertEqual(code, 400)

        # Returning item auto-clears borrower & dueDate
        code, returned = self._call("PUT", f"/equipment/{item_id}", {"status": "available"})
        self.assertEqual(code, 200)
        self.assertEqual(returned["borrower"], "")
        self.assertEqual(returned["dueDate"], "")

        # Maintenance transition
        code, maint = self._call(
            "PUT", f"/equipment/{item_id}", {"status": "maintenance", "condition": "damaged"}
        )
        self.assertEqual(code, 200)
        self.assertEqual(maint["status"], "maintenance")
        self.assertEqual(maint["condition"], "damaged")

    def test_immutable_fields_and_update_errors(self):
        _, item = self._call(
            "POST", "/equipment", {"name": "Arduino Uno R3", "category": "microcontroller"}
        )
        orig_id = item["id"]
        orig_created = item["createdAt"]

        # Attempt to tamper with id and createdAt alongside a valid field
        code, updated = self._call(
            "PUT",
            f"/equipment/{orig_id}",
            {"id": "hacked-id", "createdAt": "1999-01-01T00:00:00Z", "condition": "fair"},
        )
        self.assertEqual(code, 200)
        self.assertEqual(updated["id"], orig_id)
        self.assertEqual(updated["createdAt"], orig_created)
        self.assertEqual(updated["condition"], "fair")

        # Only disallowed fields -> 400
        code, _ = self._call("PUT", f"/equipment/{orig_id}", {"id": "hacked-id"})
        self.assertEqual(code, 400)

        # Borrow without borrower -> 400
        code, _ = self._call("PUT", f"/equipment/{orig_id}", {"status": "borrowed"})
        self.assertEqual(code, 400)

        # Non-existent equipment -> 404
        code, _ = self._call("PUT", "/equipment/does-not-exist", {"condition": "fair"})
        self.assertEqual(code, 404)

    def test_delete_idempotency_and_unknown_routes(self):
        _, item = self._call("POST", "/equipment", {"name": "Logic Probe", "category": "tool"})
        item_id = item["id"]

        code, body = self._call("DELETE", f"/equipment/{item_id}")
        self.assertEqual(code, 200)
        self.assertEqual(body["deleted"], item_id)

        code, _ = self._call("GET", f"/equipment/{item_id}")
        self.assertEqual(code, 404)

        # Idempotent second delete
        code, _ = self._call("DELETE", f"/equipment/{item_id}")
        self.assertEqual(code, 200)

        # Unknown route & unsupported method combinations
        code, _ = self._call("GET", "/unknown")
        self.assertEqual(code, 404)
        code, _ = self._call("POST", f"/equipment/{item_id}", {"name": "X", "category": "tool"})
        self.assertEqual(code, 400)

    def test_root_serves_web_ui(self):
        resp = self.mod.lambda_handler(make_event("GET", "/"), None)
        self.assertEqual(resp["statusCode"], 200)
        self.assertIn("text/html", resp["headers"]["Content-Type"])
        self.assertIn("Peminjaman Alat Lab Elektronika", resp["body"])

    def test_storage_failure_and_recovery_simulation(self):
        _, item = self._call("POST", "/equipment", {"name": "Bench PSU", "category": "power"})

        # Simulate misconfigured BUCKET_NAME -> controlled 500 without stack trace leak
        os.environ["BUCKET_NAME"] = "non-existent-bucket"
        code, err = self._call("GET", "/equipment")
        self.assertEqual(code, 500)
        self.assertEqual(err, {"error": "internal server error"})

        # Restore BUCKET_NAME -> service recovers and persisted item is intact
        os.environ["BUCKET_NAME"] = "lab-equipment-data"
        code, items = self._call("GET", "/equipment")
        self.assertEqual(code, 200)
        self.assertEqual(len(items), 1)
        self.assertEqual(items[0]["id"], item["id"])


if __name__ == "__main__":
    unittest.main()
