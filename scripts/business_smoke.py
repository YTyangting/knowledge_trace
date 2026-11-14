#!/usr/bin/env python3
"""Run a non-destructive smoke test against the configured Django database."""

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

from django.test import Client

from api.views.calculate import accurate
from app01.models import Problems


def show(name, response, expected=(200,)):
    ok = response.status_code in expected
    detail = ""
    content_type = response.headers.get("Content-Type", "")
    if "application/json" in content_type:
        try:
            payload = response.json()
            detail = f" api_code={payload.get('code')} msg={payload.get('msg')}"
        except (ValueError, AttributeError):
            detail = " invalid_json"
    print(f"{'PASS' if ok else 'FAIL'} {name}: HTTP {response.status_code}{detail}")
    return ok


def main():
    client = Client(raise_request_exception=False, HTTP_HOST="localhost")
    results = []

    response = client.post(
        "/api/login/",
        data=json.dumps({"name": "admin", "pwd": "123", "code": "123"}),
        content_type="application/json",
    )
    results.append(show("login", response))

    pages = [
        ("home", "/dl_index/", (200,)),
        ("problem library", "/problemset/", (200,)),
        ("common test", "/test/?type=common", (200,)),
        ("weakness test", "/test/?type=weakness", (200,)),
        ("improvement test", "/test/?type=improve", (200,)),
        ("welcome", "/welcome/", (200,)),
        ("report page", "/report/", (200, 302)),
        ("simulation page", "/simulation/?type=1", (200, 302)),
    ]
    for name, url, expected in pages:
        results.append(show(name, client.get(url), expected))

    apis = [
        ("problem list API", "/api/problemset/?query=&pagenum=1&pagesize=5"),
        ("report API", "/api/report/"),
        ("concept options API", "/api/reportConcept/?type=init"),
        ("clock API", "/api/clockCardInfo/"),
        ("test count API", "/api/testRecords/?type=count"),
        ("recent analysis jobs API", "/api/submissionJobs/?limit=5"),
    ]
    for name, url in apis:
        response = client.get(url)
        passed = show(name, response)
        if passed and "application/json" in response.headers.get("Content-Type", ""):
            passed = response.json().get("code") == 200
        results.append(passed)

    problem = Problems.objects.exclude(equation__isnull=True).exclude(equation="").first()
    if problem:
        results.append(
            show(
                "problem page",
                client.get(f"/problemset/{problem.nid}?from=problemset"),
            )
        )
        answer = accurate(problem.equation[2:])
        response = client.post(
            "/api/aceProblemExecute/",
            data=json.dumps(
                {
                    "prob_test": "prob",
                    "submit_execute": "execute",
                    "time": int(time.time() * 1000),
                    "cppStr_list": [f"{problem.equation}\n{answer}"],
                    "prob_nid_list": [problem.nid],
                }
            ),
            content_type="application/json",
        )
        passed = show("answer execution API", response)
        if passed:
            payload = response.json()
            passed = payload.get("code") == 200 and payload.get("data", [{}])[0].get("pass") == "AC"
        results.append(passed)

    concept_response = client.get("/api/reportConcept/?type=init")
    if concept_response.status_code == 200 and concept_response.json().get("data"):
        concept_nid = concept_response.json()["data"][0]["value"]
        response = client.post(
            "/api/reportConcept/",
            data=json.dumps({"concept_nid": concept_nid}),
            content_type="application/json",
        )
        results.append(show("concept report API", response))

    results.append(
        show(
            "upload validation API",
            client.post("/api/problemUpload/", data={}),
        )
    )

    failed = len([result for result in results if not result])
    print(f"SUMMARY passed={len(results) - failed} failed={failed}")
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
