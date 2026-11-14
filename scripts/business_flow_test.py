#!/usr/bin/env python3
"""Exercise the writable learning flow and remove the temporary test data."""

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
from django.core.cache import cache

from api.views.calculate import accurate
from app01.models import (
    ProblemRecords,
    OutboxEvent,
    Problems,
    ProblemsRecommendation,
    ProblemsTest,
    ShareData,
    SubmissionJob,
    TestRecord,
    TestReport,
    UserInfo,
    Users2Concepts,
)


USERNAME = "__kt_business_flow__"
PASSWORD = "LocalSmokeTest123!"


def post_json(client, url, payload):
    return client.post(url, data=json.dumps(payload), content_type="application/json")


def require(name, condition, detail=""):
    if not condition:
        raise AssertionError(f"{name} failed: {detail}")
    print(f"PASS {name}{': ' + detail if detail else ''}")


def main():
    UserInfo.objects.filter(username=USERNAME).delete()
    temporary_user_id = None
    client = Client(raise_request_exception=False, HTTP_HOST="localhost")
    common_ids = list(
        ProblemsTest.objects.filter(
            testCategory=1,
            problem_id__in=Problems.objects.values("nid"),
        )
        .values_list("problem_id", flat=True)
        .distinct()[:15]
    )
    require("common test data", len(common_ids) >= 10, f"questions={len(common_ids)}")
    problems = list(Problems.objects.filter(nid__in=common_ids).order_by("nid"))
    snapshots = {problem.nid: (problem.submit_count, problem.pass_count) for problem in problems}

    try:
        response = post_json(
            client,
            "/api/sign/",
            {
                "name": USERNAME,
                "pwd": PASSWORD,
                "re_pwd": PASSWORD,
                "code": "123",
            },
        )
        require("registration", response.status_code == 200 and response.json().get("code") == 0)
        user = UserInfo.objects.get(username=USERNAME)
        temporary_user_id = user.nid

        response = client.get(f"/problemset/{problems[0].nid}?from=problemset")
        page_html = response.content.decode("utf-8")
        require(
            "problem result and intelligent action UI",
            response.status_code == 200
            and 'id="judgement-result"' in page_html
            and "智能分析" in page_html
            and "智能测试" in page_html,
        )

        # 新用户首次在题库提交也必须成功，不能被 KT 的 10 道历史门槛拦截。
        first_problem = problems[0]
        first_answer = accurate(first_problem.equation[2:])
        response = post_json(
            client,
            "/api/aceProblemExecute/",
            {
                "prob_test": "prob",
                "submit_execute": "prob_submit",
                "time": int(time.time() * 1000),
                "cppStr_list": [f"{first_problem.equation}\n{first_answer}"],
                "prob_nid_list": [first_problem.nid],
            },
        )
        require(
            "first standalone problem submission",
            response.status_code == 200
            and response.json().get("code") == 200
            and response.json().get("data", [{}])[0].get("pass") == "AC",
            response.json().get("msg", ""),
        )
        ProblemRecords.objects.filter(user=user, test__isnull=True).delete()
        first_problem.submit_count, first_problem.pass_count = snapshots[first_problem.nid]
        first_problem.save(update_fields=["submit_count", "pass_count"])

        timestamp = int(time.time() * 1000)
        result_by_problem = {}
        for problem in problems:
            answer = accurate(problem.equation[2:])
            response = post_json(
                client,
                "/api/aceProblemExecute/",
                {
                    "prob_test": "test",
                    "submit_execute": "test_submit",
                    "time": timestamp,
                    "cppStr_list": [f"{problem.equation}\n{answer}"],
                    "prob_nid_list": [problem.nid],
                },
            )
            payload = response.json()
            require(
                f"submit problem {problem.id}",
                response.status_code == 200
                and payload.get("code") == 200
                and payload.get("data", [{}])[0].get("pass") == "AC",
            )
            result_by_problem[problem.nid] = "AC"

        final_payload = {
            "prob_test": "test",
            "submit_execute": "final_submit",
            "time": timestamp,
            "cppStr_list": [result_by_problem[problem.nid] for problem in problems],
            "prob_nid_list": [problem.nid for problem in problems],
        }
        final_started_at = time.monotonic()
        response = post_json(client, "/api/aceProblemExecute/", final_payload)
        final_response_seconds = time.monotonic() - final_started_at
        payload = response.json()
        require(
            "final test submission and KT inference",
            response.status_code == 200 and payload.get("code") == 200,
            payload.get("msg", ""),
        )
        job_id = payload.get("analysis_job_id")
        duplicate_response = post_json(client, "/api/aceProblemExecute/", final_payload)
        duplicate_payload = duplicate_response.json()
        require(
            "idempotent duplicate submission",
            duplicate_response.status_code == 200
            and duplicate_payload.get("analysis_job_id") == job_id
            and SubmissionJob.objects.filter(user=user).count() == 1,
        )
        if job_id and payload.get("analysis_status") in {"queued", "running"}:
            deadline = time.monotonic() + 120
            status_payload = {}
            while time.monotonic() < deadline:
                status_response = client.get(f"/api/submissionStatus/?job_id={job_id}")
                status_payload = status_response.json().get("data") or {}
                if status_payload.get("status") in {"succeeded", "failed"}:
                    break
                time.sleep(0.25)
            require(
                "asynchronous analysis job",
                status_payload.get("status") == "succeeded",
                json.dumps(status_payload, ensure_ascii=False),
            )
        elif job_id:
            require(
                "synchronous analysis job",
                SubmissionJob.objects.filter(nid=job_id, status="succeeded").exists(),
            )
        print(f"METRIC final_submit_response_seconds={final_response_seconds:.3f}")
        require(
            "valid test record",
            TestRecord.objects.filter(user=user, category=1).exists(),
        )
        require(
            "problem records",
            ProblemRecords.objects.filter(user=user).count() == len(problems),
        )
        require(
            "mastery records",
            Users2Concepts.objects.filter(user=user).count() == 5,
        )
        require(
            "recommendations",
            ProblemsRecommendation.objects.filter(user=user).exists(),
        )
        require("test report", TestReport.objects.filter(user=user).exists())

        response = client.get("/report/")
        require("generated report page", response.status_code == 200)
        response = client.get("/api/report/")
        require(
            "generated report API",
            response.status_code == 200 and response.json().get("code") == 200,
        )

        response = client.get("/simulation/?type=1")
        require("simulation paper page", response.status_code == 200)
        require("simulation sharing data", ShareData.objects.filter(user=user).exists())
        response = client.get("/api/simulationProbNid/")
        require(
            "simulation paper API",
            response.status_code == 200
            and response.json().get("code") == 200
            and len(response.json().get("data", [])) > 0,
        )

        problem = problems[0]
        response = post_json(
            client,
            "/api/intell_analy/",
            {
                "prob_test": "prob",
                "submit_execute": "execute",
                "time": int(time.time() * 1000),
                "cppStr_list": [f"{problem.equation}\n{accurate(problem.equation[2:])}"],
                "prob_nid_list": [problem.nid],
            },
        )
        data = response.json().get("data", [{}])
        require(
            "intelligent analysis",
            response.status_code == 200
            and response.json().get("code") == 200
            and bool(data[0].get("aly"))
            and bool(data[0].get("ques")),
        )

        client.get("/logout/")
        response = client.get("/api/problemset/?query=&pagenum=1&pagesize=5")
        require("logout and access guard", response.status_code == 401)
        print("SUMMARY complete learning flow passed")
        return 0
    finally:
        client.logout()
        if temporary_user_id is not None:
            job_ids = SubmissionJob.objects.filter(user_id=temporary_user_id).values_list("nid", flat=True)
            for job_id in job_ids:
                cache.delete(f"submission-job:{temporary_user_id}:{job_id}")
                cache.delete(f"submission-job:{job_id}")  # 清理旧版键格式
            OutboxEvent.objects.filter(event_key=str(temporary_user_id)).delete()
        UserInfo.objects.filter(username=USERNAME).delete()
        to_restore = list(Problems.objects.filter(nid__in=snapshots))
        for problem in to_restore:
            problem.submit_count, problem.pass_count = snapshots[problem.nid]
        Problems.objects.bulk_update(
            to_restore,
            ["submit_count", "pass_count"],
        )


if __name__ == "__main__":
    raise SystemExit(main())
