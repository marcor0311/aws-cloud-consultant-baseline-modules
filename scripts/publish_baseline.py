#!/usr/bin/env python3
"""Publish an independently reviewed baseline using the LangGraph context."""

import argparse
import json
import re
import subprocess
import sys
from pathlib import Path


SOURCE_REPO = "marcor0311/aws-cloud-consultant-agent"
ISSUE_NUMBER = 19
ISSUE_URL = f"https://github.com/{SOURCE_REPO}/issues/{ISSUE_NUMBER}"
CATALOG_REPO = "marcor0311/aws-cloud-consultant-baseline-modules"
OWNER = CATALOG_REPO.split("/")[0]
FIELDS = "number,url,state,headRefOid,assignees,reviewRequests,statusCheckRollup"


def github(*args):
    return subprocess.run(
        ["gh", *args], check=True, capture_output=True, text=True,
    ).stdout.strip()


def context_architect(context):
    architect = context.get("architect") if isinstance(context, dict) else None
    if not isinstance(architect, str) or not re.fullmatch(
        r"[A-Za-z0-9](?:-?[A-Za-z0-9]){0,38}", architect
    ):
        raise ValueError("El contexto de LangGraph requiere un usuario GitHub en 'architect'.")
    return architect


def pr_state(number):
    return json.loads(github("pr", "view", str(number), "-R", CATALOG_REPO, "--json", FIELDS))


def contains_login(accounts, login):
    return any(account.get("login", "").casefold() == login.casefold() for account in accounts)


def publish(context, module, commit, body_path, base="main"):
    architect = context_architect(context)
    if not re.fullmatch(r"[a-z][a-z0-9-]+", module):
        raise ValueError("El módulo requiere un identificador del catálogo.")
    if not re.fullmatch(r"[0-9a-f]{40}", commit):
        raise ValueError("Se requiere el SHA completo de la revisión validada.")
    body = Path(body_path).read_text(encoding="utf-8")
    if ISSUE_URL not in body:
        raise ValueError(f"Incluye una referencia al issue de origen: {ISSUE_URL}")
    branch = f"feat/poc-{module}"
    issue = json.loads(github(
        "issue", "view", str(ISSUE_NUMBER), "-R", SOURCE_REPO, "--json", "title,url,state",
    ))
    if issue["url"] != ISSUE_URL or issue["state"] != "OPEN":
        raise ValueError("El issue de origen debe corresponder al objetivo activo.")
    github("api", f"repos/{CATALOG_REPO}/assignees/{architect}")
    remote = github("api", f"repos/{CATALOG_REPO}/git/ref/heads/{branch}", "--jq", ".object.sha")
    if remote != commit:
        raise ValueError(f"La rama publicada no coincide con la revisión validada {commit}.")
    previous = json.loads(github(
        "api", "--method", "GET", f"repos/{CATALOG_REPO}/pulls",
        "-f", "state=all", "-f", f"head={OWNER}:{branch}",
    ))
    if len(previous) > 1:
        raise ValueError(f"Hay varios PRs para la rama {branch}.")
    if previous:
        number = previous[0]["number"]
    else:
        url = github(
            "pr", "create", "-R", CATALOG_REPO, "--base", base, "--head", branch,
            "--title", f"Agregar baseline {module} para el PoC", "--body-file", str(body_path),
        )
        number = int(url.rsplit("/", 1)[-1])
    pr = pr_state(number)
    if pr["headRefOid"] != commit or pr["state"] != "OPEN":
        raise ValueError(f"El PR #{number} debe estar abierto en la revisión validada.")
    if not contains_login(pr["assignees"], architect):
        github("pr", "edit", str(number), "-R", CATALOG_REPO, "--add-assignee", architect)
    review_error = None
    if not contains_login(pr["reviewRequests"], architect):
        try:
            github(
                "api", "--method", "POST", f"repos/{CATALOG_REPO}/pulls/{number}/requested_reviewers",
                "-f", f"reviewers[]={architect}",
            )
        except subprocess.CalledProcessError as error:
            review_error = error.stderr.strip()
    pr = pr_state(number)
    return {
        "issue": issue,
        "architect": architect,
        "reused": bool(previous),
        "assignment_verified": contains_login(pr["assignees"], architect),
        "review_request_verified": contains_login(pr["reviewRequests"], architect),
        "review_error": review_error,
        "head_verified": pr["headRefOid"] == commit,
        "pull_request": pr,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--context", required=True, type=Path)
    parser.add_argument("--module", required=True)
    parser.add_argument("--commit", required=True)
    parser.add_argument("--body-file", required=True, type=Path)
    parser.add_argument("--base", default="main")
    args = parser.parse_args()
    try:
        context = json.loads(args.context.read_text(encoding="utf-8"))
        result = publish(context, args.module, args.commit, args.body_file, args.base)
    except (ValueError, OSError, subprocess.CalledProcessError) as error:
        print(getattr(error, "stderr", None) or str(error), file=sys.stderr)
        return 1
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0 if all(
        result[field] for field in ("assignment_verified", "review_request_verified", "head_verified")
    ) else 2


if __name__ == "__main__":
    sys.exit(main())
