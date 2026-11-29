"""The decision ledger keeps argument keys and lengths, not values, on a real PostgreSQL.

Runs under run_local_suite.py --pg (disposable database with init.sql). Writes through the real
core._record_decision, reads the row back, verifies the audit chain over it and asks pac's
unconfirmed-write lookup for the same and for different arguments.
"""
from __future__ import annotations

import asyncio
import json
import uuid

from app import core, db, pac
from termination_lab_support import Checks, apply_schema

CHECKS = Checks("감사 원장 인자 값 미보관")
SECRETS = ("alice.kim@example.com", "ghp_" + "a1B2" * 9, "본문 원문")
ARGUMENTS = {"to": SECRETS[0], "token": SECRETS[1], "body": SECRETS[2] * 200, "count": 3, "draft": True,
             "labels": ["x", "yy"], "meta": {"note": None}}


async def record(arguments):
    return await core._record_decision({
        "request_id": str(uuid.uuid4()), "trace_id": "audit-arguments", "user_token": "audit-args-user",
        "role": "employee", "server_id": "gitea", "tool_name": "create_issue", "data_class": "nonimportant",
        "action": "w", "decision": "Allow", "policy_id": "P-ALLOW-001", "reason": "시험",
        "upstream_executed": False, "upstream_attempted": True,
        "request_payload": {"server_id": "gitea", "tool": "create_issue", "arguments": arguments},
    })


async def main() -> int:
    await apply_schema()
    decision_id = await record(ARGUMENTS)
    row = await db.fetch_one("SELECT request_payload FROM decisions WHERE id=%s", (decision_id,))
    stored = row["request_payload"]
    text = json.dumps(stored, ensure_ascii=False)
    CHECKS.ok("값 원문 없음", not any(secret in text for secret in SECRETS), stored=stored)
    CHECKS.ok("키와 길이", stored["arguments"] == {
        "to": "[21자]", "token": "[40자]", "body": f"[{len(ARGUMENTS['body'])}자]", "count": "[숫자]", "draft": True,
        "labels": ["[1자]", "[2자]"], "meta": {"note": None}}, arguments=stored["arguments"])
    CHECKS.ok("서버·도구 유지", stored["server_id"] == "gitea" and stored["tool"] == "create_issue")
    CHECKS.ok("키 있는 요약값", stored["arguments_digest"] == pac.arguments_digest(ARGUMENTS)
              and len(stored["arguments_digest"]) == 64)
    chain = await core.verify_audit_chain()
    CHECKS.ok("원장 사슬 검증", chain.get("intact") is True, chain=chain)
    CHECKS.ok("같은 인자의 미확인 쓰기 찾음",
              await pac.unconfirmed_write("audit-args-user", "gitea", "create_issue", dict(ARGUMENTS)) is not None)
    CHECKS.ok("다른 인자는 못 찾음",
              await pac.unconfirmed_write("audit-args-user", "gitea", "create_issue", {**ARGUMENTS, "to": "b@example.com"}) is None)
    # A row from before the change (values in place, no digest) still answers the same question.
    await db.execute("""INSERT INTO decisions(request_id, trace_id, user_token, role, tool_name, data_class, action,
                          decision, policy_id, reason, upstream_executed, upstream_attempted, server_id, request_payload)
                        VALUES (%s,'legacy','audit-args-user','employee','create_issue','nonimportant','w','Allow',
                          'P-ALLOW-001','시험',false,true,'gitea',%s)""",
                     (str(uuid.uuid4()), json.dumps({"server_id": "gitea", "tool": "create_issue",
                                                     "arguments": {"title": "old"}})))
    CHECKS.ok("이전 형식 행도 찾음",
              await pac.unconfirmed_write("audit-args-user", "gitea", "create_issue", {"title": "old"}) is not None)
    return CHECKS.finish()


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
