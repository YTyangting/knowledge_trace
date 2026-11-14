#!/usr/bin/env python3
"""Measure representative authenticated requests and their SQL query counts."""

import json
import os
import sys
import time
from pathlib import Path


BASE_DIR = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(BASE_DIR))
os.environ.setdefault("DJANGO_SETTINGS_MODULE", "knowledge_trace.settings")

import django

django.setup()

from django.db import connection
from django.test import Client
from django.test.utils import CaptureQueriesContext

from app01.models import Problems


def measure(client, name, url):
    started_at = time.perf_counter()
    with CaptureQueriesContext(connection) as queries:
        response = client.get(url)
    elapsed = time.perf_counter() - started_at
    print(
        f"METRIC {name} status={response.status_code} "
        f"seconds={elapsed:.3f} sql_queries={len(queries)}"
    )
    if response.status_code != 200:
        raise AssertionError(f"{name} returned HTTP {response.status_code}")


def main():
    client = Client(raise_request_exception=False, HTTP_HOST="localhost")
    response = client.post(
        "/api/login/",
        data=json.dumps({"name": "admin", "pwd": "123", "code": "123"}),
        content_type="application/json",
    )
    if response.status_code != 200 or response.json().get("code") != 0:
        raise AssertionError("admin login failed")

    list_url = "/api/problemset/?query=&pagenum=1&pagesize=5"
    measure(client, "problem_list_cold", list_url)
    measure(client, "problem_list_warm", list_url)
    measure(client, "weakness_test", "/test/?type=weakness")
    measure(client, "report_api", "/api/report/")

    problem_id = Problems.objects.order_by("nid").values_list("nid", flat=True).first()
    measure(client, "problem_detail", f"/problemset/{problem_id}?from=problemset")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
