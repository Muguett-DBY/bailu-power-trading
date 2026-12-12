import json
from pathlib import Path
import subprocess
import unittest
from unittest.mock import patch

import repair_publish as publisher


BASE, OLD, PATCH = "1" * 40, "2" * 40, "3" * 40
BRANCH = "bailu-repair/report-lost-row-1234"


class Provider:
    def __init__(self, platform, *, fork=False):
        self.host, self.owner, self.origin = publisher.SERVICES[platform]
        self.login = "agent-fix-user" if fork else self.owner
        self.upstream = f"{self.owner}/bailu-power-trading"
        self.target = f"{self.login}/bailu-power-trading"
        self.route = f"/repos/{self.upstream}"
        self.main = BASE
        self.remote = ""
        self.pull = None
        self.forked = False
        self.writes = []

    def api(self, origin, token, route, *, method="GET", body=None):
        assert origin == self.origin and token == "fixture-token"
        if method == "POST":
            self.writes.append((route, body))
        if route == "/user":
            return {"login": self.login}
        if route == self.route:
            return {"full_name": self.upstream, "private": False, "default_branch": "main",
                    "permissions": {"push": self.upstream == self.target}}
        if route == f"/repos/{self.target}":
            if not self.forked:
                raise publisher.ApiError(404, method, route)
            return {"full_name": self.target, "private": False, "fork": True,
                    "parent": {"full_name": self.upstream}}
        if route == self.route + "/forks":
            self.forked = True
            return {"full_name": self.target}
        if route.startswith(self.route + "/pulls?"):
            return [self.pull] if self.pull else []
        if route == self.route + "/pulls":
            assert body["draft"] is True and body["base"] == "main"
            assert body["head"] == (BRANCH if self.target == self.upstream else f"{self.login}:{BRANCH}")
            assert self.remote == PATCH
            self.pull = self.make_pull(self.remote)
            return self.pull
        raise AssertionError(route)

    def make_pull(self, sha, state="open"):
        return {"number": 12, "state": state, "base": {"ref": "main"},
                "head": {"ref": BRANCH, "repo": {"full_name": self.target}, "sha": sha}}

    def git(self, _, command, *args, config=()):
        if command == "rev-parse":
            return PATCH
        if command == "merge-base":
            assert args[-2:] in {(BASE, PATCH), (OLD, PATCH)}
            return ""
        if command == "ls-remote":
            if args[-1] == "refs/heads/main":
                assert args[-2] == f"https://{self.host}/{self.upstream}.git"
                return f"{self.main}\t{args[-1]}"
            assert args[-2] == f"https://{self.host}/{self.target}.git"
            assert args[-1] == f"refs/heads/{BRANCH}"
            return f"{self.remote}\t{args[-1]}" if self.remote else ""
        if command == "push":
            assert args[-2:] == (f"https://{self.host}/{self.target}.git", f"{PATCH}:refs/heads/{BRANCH}")
            assert "--force" not in args and "--no-follow-tags" in args
            self.writes.append(("push", args[-1]))
            self.remote = PATCH
            if self.pull:
                self.pull["head"]["sha"] = PATCH
            return ""
        raise AssertionError(command)


class PublishTests(unittest.TestCase):
    def publish(self, platform, provider, branch=BRANCH):
        with (patch.object(publisher, "access_token", return_value="fixture-token"),
              patch.object(publisher, "api", side_effect=provider.api),
              patch.object(publisher, "git", side_effect=provider.git)):
            return publisher.publish(Path.cwd(), platform, branch, BASE, "Fixture title", "Fixture body")

    def test_github_pr_is_created_once_and_reused_after_main_advances(self):
        provider = Provider("github")
        result = self.publish("github", provider)
        self.assertEqual(result, {"status": "created", "platform": "github", "state": "open",
                                  "url": "https://github.com/Muguett-DBY/bailu-power-trading/pull/12"})
        provider.main = "4" * 40
        repeated = self.publish("github", provider)
        self.assertEqual(repeated, {**result, "status": "existing"})
        self.assertEqual(len(provider.writes), 2)

    def test_gitee_uses_a_public_fork_and_qualified_head_for_contributor(self):
        provider = Provider("gitee", fork=True)
        result = self.publish("gitee", provider)
        self.assertEqual(result, {"status": "created", "platform": "gitee", "state": "open",
                                  "url": "https://gitee.com/Muguett/bailu-power-trading/pulls/12"})
        self.assertEqual([key for key, _ in provider.writes],
                         [provider.route + "/forks", "push", provider.route + "/pulls"])

    def test_verified_follow_up_fast_forwards_the_open_pr_branch(self):
        provider = Provider("github")
        provider.remote = OLD
        provider.pull = provider.make_pull(OLD)
        self.assertEqual(self.publish("github", provider)["status"], "existing")
        self.assertEqual(provider.writes, [("push", f"{PATCH}:refs/heads/{BRANCH}")])
        provider.pull["state"] = "closed"
        closed = self.publish("github", provider)
        self.assertEqual((closed["state"], closed["status"]), ("closed", "pending"))
        provider.pull = provider.make_pull(OLD, "merged")
        self.assertEqual(self.publish("github", provider)["status"], "pending")
        provider.pull = provider.make_pull(PATCH, "merged")
        self.assertEqual(self.publish("github", provider)["status"], "existing")
        self.assertEqual(len(provider.writes), 1)

    def test_mirror_lag_and_unsafe_branch_never_mutate(self):
        provider = Provider("gitee")
        provider.main = "0" * 40
        self.assertIn("镜像", self.publish("gitee", provider)["reason"])
        self.assertEqual(self.publish("gitee", provider, "main")["status"], "pending")
        self.assertEqual(provider.writes, [])

    def test_lost_creation_response_resolves_by_rechecking_the_same_pr(self):
        provider = Provider("gitee")
        post = provider.api

        def interrupted(*args, **kwargs):
            result = post(*args, **kwargs)
            if kwargs.get("method") == "POST":
                raise publisher.PublishError("connection closed after publication")
            return result

        provider.api = interrupted
        self.assertEqual(self.publish("gitee", provider)["status"], "existing")
        self.assertEqual(len(provider.writes), 2)

    def test_lost_push_response_verifies_branch_before_creating_pr(self):
        provider = Provider("gitee")
        original = provider.git

        def interrupted(repo, command, *args, **kwargs):
            result = original(repo, command, *args, **kwargs)
            if command == "push":
                raise publisher.PublishError("remote disconnected after accepting push")
            return result

        provider.git = interrupted
        self.assertEqual(self.publish("gitee", provider)["status"], "created")
        self.assertEqual([key for key, _ in provider.writes], ["push", provider.route + "/pulls"])

    def test_github_remote_status_reports_failed_checks_for_the_recorded_pr(self):
        provider = Provider("github")
        provider.pull = provider.make_pull(PATCH)
        response = subprocess.CompletedProcess([], 1, '[{"name":"Verify Windows","bucket":"fail"}]')
        url = "https://github.com/Muguett-DBY/bailu-power-trading/pull/12"
        with (patch.object(publisher, "api", return_value=provider.pull) as api,
              patch.object(publisher, "process", return_value=response)):
            status = publisher.inspect_pull(Path.cwd(), "github", url)
        self.assertEqual(status, {"platform": "github", "status": "ok", "state": "open", "url": url,
                                  "head": PATCH, "checks": "failed", "failed_checks": ["Verify Windows"]})
        self.assertEqual(api.call_args.args[-1], "/repos/Muguett-DBY/bailu-power-trading/pulls/12")

    def test_anonymous_pr_read_uses_the_signed_in_cli_when_the_public_quota_is_exhausted(self):
        provider = Provider("github")
        response = subprocess.CompletedProcess([], 0, json.dumps(provider.make_pull(PATCH, "merged")))
        route = "/repos/Muguett-DBY/bailu-power-trading/pulls/12"
        with (patch.object(publisher, "environment_token", return_value=""),
              patch.object(publisher, "api", side_effect=publisher.ApiError(403, "GET", route)),
              patch.object(publisher, "process", return_value=response) as cli):
            status = publisher.inspect_pull(Path.cwd(), "github", "https://github.com/Muguett-DBY/bailu-power-trading/pull/12")
        self.assertEqual(status["state"], "merged")
        cli.assert_called_once_with(Path.cwd(), ["gh", "api", "--hostname", "github.com", route])

    def test_github_remote_status_falls_back_to_checks_api_when_gh_is_missing(self):
        provider = Provider("github")
        provider.pull = provider.make_pull(PATCH)
        ci = {"check_runs": [{"name": "Verify Linux", "status": "completed", "conclusion": "success"}]}
        url = "https://github.com/Muguett-DBY/bailu-power-trading/pull/12"
        with (patch.object(publisher, "api", side_effect=[provider.pull, ci]) as api,
              patch.object(publisher, "process", side_effect=FileNotFoundError)):
            status = publisher.inspect_pull(Path.cwd(), "github", url)
        self.assertEqual(status["checks"], "passed")
        self.assertIn(f"/commits/{PATCH}/check-runs", api.call_args.args[-1])

    def test_gitee_reads_pr_state_and_refuses_unrelated_repositories(self):
        provider = Provider("gitee")
        pull = provider.make_pull(PATCH, "merged")
        url = "https://gitee.com/Muguett/bailu-power-trading/pulls/12"
        with patch.object(publisher, "api", return_value=pull) as api:
            self.assertEqual(publisher.inspect_pull(Path.cwd(), "gitee", url), {"platform": "gitee", "status": "ok",
                             "state": "merged", "url": url, "head": PATCH, "checks": "unavailable"})
            unrelated = url.replace("Muguett/", "Other/")
            self.assertEqual(publisher.inspect_pull(Path.cwd(), "gitee", unrelated)["status"], "pending")
        api.assert_called_once()


if __name__ == "__main__":
    unittest.main()
