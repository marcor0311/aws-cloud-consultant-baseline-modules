import importlib.util
import json
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch


SPEC = importlib.util.spec_from_file_location(
    "publish_baseline", Path(__file__).resolve().parents[1] / "scripts/publish_baseline.py"
)
publisher = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(publisher)


class SimulatedGitHub:
    def __init__(self, commit, author=None):
        self.commit = commit
        self.author = author
        self.created = 0
        self.assignees = []
        self.reviewers = []
        self.calls = []

    def __call__(self, *args):
        self.calls.append(args)
        if args[:2] == ("issue", "view"):
            return json.dumps({"title": "Arquitectura", "url": publisher.ISSUE_URL, "state": "OPEN"})
        if args[:2] == ("api", "--method") and args[2] == "GET":
            return json.dumps([{"number": 8}] if self.created else [])
        if args[:2] == ("api", "--method") and args[2] == "POST":
            reviewer = args[-1].split("=", 1)[-1]
            if reviewer == self.author:
                raise subprocess.CalledProcessError(1, args, stderr="gh: Cannot request review from the author (HTTP 422)")
            self.reviewers.append({"login": reviewer})
            return ""
        if args[0] == "api" and "/assignees/" in args[1]:
            return ""
        if args[0] == "api" and "/git/ref/heads/" in args[1]:
            return self.commit
        if args[:2] == ("pr", "create"):
            self.created += 1
            return "https://github.com/fixture/baselines/pull/8"
        if args[:2] == ("pr", "edit"):
            self.assignees.append({"login": args[-1]})
            return ""
        if args[:2] == ("pr", "view"):
            return json.dumps({
                "number": 8,
                "state": "OPEN",
                "headRefOid": self.commit,
                "assignees": self.assignees,
                "reviewRequests": self.reviewers,
                "statusCheckRollup": [{"name": "Validación de baselines", "conclusion": "SUCCESS"}],
            })
        raise AssertionError(args)


class PublishBaselineTest(unittest.TestCase):
    commit = "a" * 40

    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.addCleanup(self.folder.cleanup)
        self.body_file = Path(self.folder.name, "body.md")
        self.body_file.write_text(f"Relacionado con {publisher.ISSUE_URL}\n", encoding="utf-8")

    def publish(self, context):
        return publisher.publish(context, "sqs", self.commit, self.body_file)

    def test_alternate_architect_is_assigned_and_requested_and_retry_reuses_pr(self):
        gh = SimulatedGitHub(self.commit)
        with patch.object(publisher, "github", gh):
            result = self.publish({"architect": "architect-example"})
            retry = self.publish({"architect": "architect-example"})
        self.assertTrue(result["assignment_verified"])
        self.assertTrue(result["review_request_verified"])
        self.assertTrue(result["head_verified"])
        self.assertEqual(result["pull_request"]["statusCheckRollup"][0]["conclusion"], "SUCCESS")
        self.assertEqual(gh.assignees, [{"login": "architect-example"}])
        self.assertEqual(gh.reviewers, [{"login": "architect-example"}])
        self.assertEqual(gh.created, 1)
        self.assertFalse(result["reused"])
        self.assertTrue(retry["reused"])

    def test_missing_or_invalid_architect_stops_before_github(self):
        with patch.object(publisher, "github") as gh:
            for context in ({}, {"architect": None}, {"architect": "--option"}):
                with self.subTest(context=context), self.assertRaises(ValueError):
                    self.publish(context)
            gh.assert_not_called()

    def test_blocked_review_preserves_assignment_and_error(self):
        gh = SimulatedGitHub(self.commit, author="author-example")
        with patch.object(publisher, "github", gh):
            result = self.publish({"architect": "author-example"})
        self.assertTrue(result["assignment_verified"])
        self.assertFalse(result["review_request_verified"])
        self.assertIn("HTTP 422", result["review_error"])

    def test_remote_head_must_equal_validated_revision(self):
        gh = SimulatedGitHub("b" * 40)
        with patch.object(publisher, "github", gh), self.assertRaises(ValueError):
            self.publish({"architect": "architect-example"})
        self.assertEqual(gh.created, 0)


if __name__ == "__main__":
    unittest.main()
