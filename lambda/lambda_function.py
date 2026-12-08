import json
import os
import uuid
from datetime import datetime, timezone
from pathlib import Path

import boto3
from botocore.exceptions import ClientError

s3 = boto3.client("s3")
PREFIX = "equipment/"
BASE_DIR = Path(__file__).resolve().parent

VALID_CATEGORY = (
    "microcontroller",
    "sensor",
    "measurement",
    "power",
    "component",
    "tool",
)
VALID_STATUS = ("available", "borrowed", "maintenance")
VALID_CONDITION = ("good", "fair", "damaged")


def get_bucket_name():
    return os.environ["BUCKET_NAME"]


CORS_HEADERS = {
    "Access-Control-Allow-Origin": "*",
    "Access-Control-Allow-Methods": "GET,POST,PUT,DELETE,OPTIONS",
    "Access-Control-Allow-Headers": "Content-Type",
}


def response(code, body):
    return {
        "statusCode": code,
        "headers": {"Content-Type": "application/json", **CORS_HEADERS},
        "body": json.dumps(body),
    }


def html_response(code, html):
    return {
        "statusCode": code,
        "headers": {"Content-Type": "text/html; charset=utf-8"},
        "body": html,
    }


def load_web_ui():
    for candidate in (BASE_DIR / "index.html", BASE_DIR.parent / "web" / "index.html"):
        if candidate.is_file():
            return candidate.read_text(encoding="utf-8")
    return None


def item_key(item_id):
    return f"{PREFIX}{item_id}.json"


def parse_route(event):
    raw_path = (event.get("rawPath") or "").rstrip("/")
    if raw_path == "/equipment":
        return True, None
    if raw_path.startswith("/equipment/"):
        remainder = raw_path[len("/equipment/") :]
        if remainder and "/" not in remainder:
            return True, remainder
    return False, None


def parse_json_object(event):
    data = json.loads(event.get("body") or "{}")
    if not isinstance(data, dict):
        raise ValueError("JSON body must be an object")
    return data


def get_equipment_item(item_id):
    try:
        obj = s3.get_object(Bucket=get_bucket_name(), Key=item_key(item_id))
        return json.loads(obj["Body"].read().decode("utf-8"))
    except ClientError as e:
        code = e.response.get("Error", {}).get("Code", "")
        if code in ("NoSuchKey", "404"):
            return None
        raise


def save_equipment_item(item):
    s3.put_object(
        Bucket=get_bucket_name(),
        Key=item_key(item["id"]),
        Body=json.dumps(item).encode("utf-8"),
        ContentType="application/json",
    )


def list_equipment_items():
    items = []
    bucket = get_bucket_name()
    paginator = s3.get_paginator("list_objects_v2")
    for page in paginator.paginate(Bucket=bucket, Prefix=PREFIX):
        for entry in page.get("Contents", []):
            key = entry["Key"]
            if not key.endswith(".json"):
                continue
            obj = s3.get_object(Bucket=bucket, Key=key)
            items.append(json.loads(obj["Body"].read().decode("utf-8")))
    return items


def lambda_handler(event, context):
    method = event["requestContext"]["http"]["method"]
    raw_path = (event.get("rawPath") or "/").rstrip("/") or "/"

    if method == "OPTIONS":
        return {"statusCode": 204, "headers": CORS_HEADERS, "body": ""}

    if method == "GET" and raw_path in ("/", "/index.html"):
        html = load_web_ui()
        if html is not None:
            return html_response(200, html)
        return response(404, {"error": "web UI not found"})

    valid_route, item_id = parse_route(event)
    if not valid_route:
        return response(404, {"error": "route not found"})

    try:
        # CREATE
        if method == "POST" and not item_id:
            data = parse_json_object(event)
            name = data.get("name")
            category = data.get("category")
            if (
                not isinstance(name, str)
                or not name.strip()
                or not isinstance(category, str)
                or not category.strip()
            ):
                return response(400, {"error": "name and category are required"})
            if category not in VALID_CATEGORY:
                return response(
                    400,
                    {
                        "error": (
                            "category must be microcontroller, sensor, "
                            "measurement, power, component, or tool"
                        )
                    },
                )
            asset_tag = data.get("assetTag", "")
            condition = data.get("condition", "good")
            if not isinstance(asset_tag, str) or not isinstance(condition, str):
                return response(400, {"error": "field values must be strings"})
            if condition not in VALID_CONDITION:
                return response(
                    400, {"error": "condition must be good, fair, or damaged"}
                )

            item = {
                "id": str(uuid.uuid4()),
                "name": name.strip(),
                "category": category,
                "assetTag": asset_tag.strip(),
                "condition": condition,
                "status": "available",
                "borrower": "",
                "dueDate": "",
                "createdAt": datetime.now(timezone.utc).isoformat(),
            }
            save_equipment_item(item)
            return response(201, item)

        # READ
        if method == "GET":
            if item_id:
                item = get_equipment_item(item_id)
                if item is not None:
                    return response(200, item)
                return response(404, {"error": "equipment not found"})
            return response(200, list_equipment_items())

        # UPDATE (edit data, borrow, return, maintenance)
        if method == "PUT" and item_id:
            data = parse_json_object(event)
            allowed = (
                "name",
                "category",
                "assetTag",
                "condition",
                "status",
                "borrower",
                "dueDate",
            )
            fields = {k: data[k] for k in allowed if k in data}
            if not fields:
                return response(400, {"error": "no valid fields to update"})
            if not all(isinstance(v, str) for v in fields.values()):
                return response(400, {"error": "field values must be strings"})
            if "name" in fields:
                fields["name"] = fields["name"].strip()
                if not fields["name"]:
                    return response(400, {"error": "name cannot be empty"})
            if "assetTag" in fields:
                fields["assetTag"] = fields["assetTag"].strip()
            if "borrower" in fields:
                fields["borrower"] = fields["borrower"].strip()
            if "dueDate" in fields:
                fields["dueDate"] = fields["dueDate"].strip()

            if "category" in fields and fields["category"] not in VALID_CATEGORY:
                return response(
                    400,
                    {
                        "error": (
                            "category must be microcontroller, sensor, "
                            "measurement, power, component, or tool"
                        )
                    },
                )
            if "status" in fields and fields["status"] not in VALID_STATUS:
                return response(
                    400,
                    {"error": "status must be available, borrowed, or maintenance"},
                )
            if "condition" in fields and fields["condition"] not in VALID_CONDITION:
                return response(
                    400, {"error": "condition must be good, fair, or damaged"}
                )
            if fields.get("status") == "borrowed" and not fields.get("borrower"):
                return response(
                    400, {"error": "borrower is required when status is borrowed"}
                )
            if fields.get("status") in ("available", "maintenance"):
                fields["borrower"] = ""
                fields["dueDate"] = ""

            existing = get_equipment_item(item_id)
            if existing is None:
                return response(404, {"error": "equipment not found"})

            merged = {**existing, **fields}
            if merged.get("status") == "borrowed" and not merged.get("borrower", "").strip():
                return response(
                    400, {"error": "borrower is required when status is borrowed"}
                )

            save_equipment_item(merged)
            return response(200, merged)

        # DELETE
        if method == "DELETE" and item_id:
            s3.delete_object(Bucket=get_bucket_name(), Key=item_key(item_id))
            return response(200, {"deleted": item_id})

        return response(400, {"error": "unsupported request"})

    except json.JSONDecodeError:
        return response(400, {"error": "invalid JSON body"})
    except ValueError as e:
        return response(400, {"error": str(e)})
    except Exception as e:
        print("ERROR:", str(e))
        return response(500, {"error": "internal server error"})
