"""Submit a verified framework repair to the official GitHub or Gitee repository."""

import base64
from http.client import HTTPException
import json
import os
from pathlib import Path
import re
import subprocess
import time
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode
from urllib.request import HTTPRedirectHandler, Request, build_opener

if __package__:
    from .bootstrap import git_executable
else:
    from bootstrap import git_executable


REPOSITORY = "bailu-power-trading"
SERVICES = {
    "github": ("github.com", "Muguett-DBY", "https://api.github.com"),
    "gitee": ("gitee.com", "Muguett", "https://gitee.com/api/v5"),
}
TOKEN_KEYS = {"github": ("GH_TOKEN", "GITHUB_TOKEN"), "gitee": ("GITEE_TOKEN", "GITEE_ACCESS_TOKEN")}
REPAIR_BRANCH = re.compile(r"bailu-repair/[a-z0-9][a-z0-9-]{0,95}")
COMMIT = re.compile(r"[0-9a-f]{40}")
LOGIN = re.compile(r"[A-Za-z0-9_-]{1,80}")


class PublishError(ValueError):
    pass


class ApiError(PublishError):
    def __init__(self, status: int, method: str, route: str):
        self.status = status
        super().__init__(f"{method} {route} 返回 HTTP {status}")


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


def api(origin: str, token: str, route: str, *, method: str = "GET", body: dict | None = None):
    headers = {"Accept": "application/json", "User-Agent": "Bailu-Repair"}
    if token:
        headers["Authorization"] = f"Bearer {token}"
    if body is not None:
        headers["Content-Type"] = "application/json"
    request = Request(origin + route, json.dumps(body).encode() if body is not None else None,
                      headers, method=method)
    opener = build_opener(NoRedirect())
    # Retry reads once. A lost creation response is reconciled by looking up the branch.
    attempts = 2 if method == "GET" else 1
    for attempt in range(attempts):
        try:
            with opener.open(request, timeout=12) as stream:
                return json.load(stream)
        except HTTPError as error:
            error.close()
            if attempt + 1 == attempts or error.code not in (408, 500, 502, 503, 504):
                raise ApiError(error.code, method, route.partition("?")[0]) from None
        except (URLError, TimeoutError, ConnectionError, HTTPException, json.JSONDecodeError):
            if attempt + 1 == attempts:
                raise PublishError(f"{method} {route.partition('?')[0]} 连接失败或响应无效") from None
        time.sleep(0.35)


def process(repo: Path, command: list[str], *, input_text: str | None = None,
            config: tuple[tuple[str, str], ...] = ()) -> subprocess.CompletedProcess:
    env = {key: value for key, value in os.environ.items()
           if not key.startswith(("GIT_TRACE", "GIT_CONFIG_")) and key not in
           {"GIT_CURL_VERBOSE", "GIT_DIR", "GIT_WORK_TREE", "GIT_INDEX_FILE"}}
    env.update(GIT_TERMINAL_PROMPT="0", GCM_INTERACTIVE="never")
    if config:
        env.update(GIT_CONFIG_NOSYSTEM="1", GIT_CONFIG_GLOBAL=os.devnull)
        env["GIT_CONFIG_COUNT"] = str(len(config))
        for i, (key, value) in enumerate(config):
            env[f"GIT_CONFIG_KEY_{i}"] = key
            env[f"GIT_CONFIG_VALUE_{i}"] = value
    return subprocess.run(command, cwd=repo, env=env, input=input_text, capture_output=True, text=True,
                          encoding="utf-8", errors="replace", timeout=90)


def environment_token(platform: str) -> str:
    for key in TOKEN_KEYS[platform]:
        if token := os.environ.get(key, "").strip():
            return token
    return ""


def access_token(repo: Path, platform: str) -> str:
    if token := environment_token(platform):
        return token
    if platform == "github":
        try:
            auth = process(repo, ["gh", "auth", "token", "--hostname", "github.com"])
        except FileNotFoundError:
            raise PublishError("未配置 GitHub 登录。可使用 gh 或 GH_TOKEN") from None
        token = auth.stdout.strip() if not auth.returncode else ""
    else:
        auth = process(repo, [git_executable(), "-c", "credential.interactive=false", "credential", "fill"],
                       input_text="protocol=https\nhost=gitee.com\n\n")
        token = next((line.removeprefix("password=") for line in auth.stdout.splitlines()
                      if line.startswith("password=")), "") if not auth.returncode else ""
    if not token:
        raise PublishError(f"未配置 {platform} 登录")
    return token


def git(repo: Path, *arguments: str, config: tuple[tuple[str, str], ...] = ()) -> str:
    result = process(repo, [git_executable(), "--no-replace-objects", *arguments], config=config)
    if result.returncode:
        raise PublishError(f"Git {arguments[0]} 未完成。请检查对应仓库的访问、分支写入权限和网络")
    return result.stdout.strip()


def remote_ref(repo: Path, url: str, ref: str, config: tuple[tuple[str, str], ...]) -> str:
    response = git(repo, "ls-remote", "--refs", url, ref, config=config)
    return next((row.split("\t", 1)[0] for row in response.splitlines() if row.endswith("\t" + ref)), "")


def public_repository(record: dict, expected: str) -> bool:
    return (record.get("full_name", "").casefold() == expected.casefold()
            and record.get("private") is False and not record.get("internal")
            and record.get("visibility", "public") == "public")


def fork_repository(request, route: str, upstream: str, fork: str) -> None:
    try:
        record = request(f"/repos/{fork}")
    except ApiError as error:
        if error.status != 404:
            raise
        request(route + "/forks", method="POST", body={})
        try:
            record = request(f"/repos/{fork}")
        except ApiError as ready:
            if ready.status != 404:
                raise
            raise PublishError("已请求创建派生仓库。初始化完成后重试同一补丁") from None
    parents = [item.get("full_name", "").casefold() for key in ("parent", "source")
               if isinstance(item := record.get(key), dict)]
    if not public_repository(record, fork) or record.get("fork") is not True or upstream.casefold() not in parents:
        raise PublishError("派生仓库尚未确认属于官方项目")


def find_pull(request, route: str, branch: str, source: str) -> dict | None:
    owner = source.split("/", 1)[0]
    query = urlencode({"state": "all", "base": "main", "head": f"{owner}:{branch}", "per_page": 50})
    pulls = request(f"{route}/pulls?{query}")
    if not isinstance(pulls, list):
        raise PublishError("无法核对已有 PR")
    for pull in pulls:
        head = pull.get("head") or {}
        head_repo = head.get("repo") or {}
        base = pull.get("base") or {}
        if (head.get("ref") == branch and base.get("ref") == "main"
                and (head_repo.get("full_name", "").casefold() == source.casefold()
                     or not head_repo and head.get("label", "").casefold() == f"{owner}:{branch}".casefold())):
            return pull
    return None


def result_for(platform: str, host: str, upstream: str, pull: dict, status: str) -> dict:
    number = pull.get("number")
    if type(number) is not int or number <= 0:
        raise PublishError("平台未返回可核对的 PR 编号")
    path = "pull" if platform == "github" else "pulls"
    state = "merged" if pull.get("merged_at") else pull.get("state", "open")
    return {"platform": platform, "status": status, "state": state,
            "url": f"https://{host}/{upstream}/{path}/{number}"}


def submission(platform: str, host: str, upstream: str, pull: dict, status: str, head: str) -> dict:
    result = result_for(platform, host, upstream, pull, status)
    remote = (pull.get("head") or {}).get("sha")
    if result["state"] == "closed" or (result["state"] == "merged" and remote != head):
        result.update(status="pending", reason="原 PR 已结束，未接纳当前补丁。请在最新基线上用新编号复现并验证。")
    elif remote != head:
        result.update(status="pending", reason="PR 尚未显示已验证的提交。请稍后用原编号重新核对。")
    return result


def summarize_checks(checks: list[tuple[str, str]]) -> dict:
    failed = [name for name, state in checks if state in {"fail", "cancel"}]
    if failed:
        return {"checks": "failed", "failed_checks": failed[:10]}
    if any(state == "pending" for _, state in checks) or not any(state == "pass" for _, state in checks):
        return {"checks": "pending"}
    return {"checks": "passed"}


def github_checks(repo: Path, url: str, origin: str, token: str, upstream: str, pull: dict, head: str) -> dict:
    try:
        response = process(repo, ["gh", "pr", "checks", url, "--json", "name,bucket"])
        rows = json.loads(response.stdout) if response.stdout.strip() else []
    except (OSError, subprocess.TimeoutExpired, json.JSONDecodeError):
        rows = []
    if isinstance(rows, list) and rows:
        return summarize_checks([(row["name"], row["bucket"]) for row in rows])

    checks = []
    merge = pull.get("merge_commit_sha") or ""
    for sha in dict.fromkeys((head, merge)):
        if not COMMIT.fullmatch(sha):
            continue
        try:
            runs = api(origin, token, f"/repos/{upstream}/commits/{sha}/check-runs?per_page=100&filter=latest")
        except PublishError:
            if sha == head:
                return {"checks": "unavailable"}
            continue  # The platform does not always have an available test-merge commit.
        if not isinstance(runs, dict):
            return {"checks": "unavailable"}
        for run in runs.get("check_runs", []):
            if run.get("status") != "completed":
                state = "pending"
            else:
                conclusion = run.get("conclusion")
                state = {"success": "pass", "neutral": "skipping", "skipped": "skipping"}.get(conclusion, "fail")
            checks.append((run["name"], state))
    return summarize_checks(checks)


def inspect_pull(repo: Path, platform: str, url: str) -> dict:
    """Read the official PR state and the check status exposed by its platform."""
    try:
        if platform not in SERVICES:
            raise PublishError("无法确认 PR 的平台")
        host, owner, origin = SERVICES[platform]
        upstream = f"{owner}/{REPOSITORY}"
        path = "pull" if platform == "github" else "pulls"
        prefix = f"https://{host}/{upstream}/{path}/"
        matched = re.fullmatch(re.escape(prefix) + r"([1-9][0-9]*)", url, re.IGNORECASE)
        if not matched:
            raise PublishError("PR 地址不属于官方仓库")
        token = environment_token(platform)
        route = f"/repos/{upstream}/pulls/{matched[1]}"
        try:
            pull = api(origin, token, route)
        except ApiError as error:
            # Public reads share a small IP quota. Reuse a signed-in GitHub CLI
            # for this one read without exporting its credential to the process.
            if platform != "github" or token or error.status != 403:
                raise
            try:
                reply = process(repo, ["gh", "api", "--hostname", host, route])
                if reply.returncode:
                    raise error
                pull = json.loads(reply.stdout)
            except (OSError, subprocess.TimeoutExpired, json.JSONDecodeError):
                raise error from None
        if not isinstance(pull, dict) or pull.get("number") != int(matched[1]):
            raise PublishError("平台未返回对应的 PR")
        result = result_for(platform, host, upstream, pull, "ok")
        head = (pull.get("head") or {}).get("sha") or ""
        result.update(head=head, checks="unavailable")
        if platform == "github" and result["state"] == "open" and COMMIT.fullmatch(head):
            result.update(github_checks(repo, result["url"], origin, token, upstream, pull, head))
        return result
    except (PublishError, OSError, subprocess.TimeoutExpired) as error:
        reason = str(error) if isinstance(error, PublishError) else "暂时无法读取 PR"
        return {"platform": platform, "status": "pending", "reason": reason}


def publish(repo: Path, platform: str, branch: str, base_sha: str, title: str, body: str) -> dict:
    """Publish a previously verified branch. Return created/existing (url, state) or pending (reason)."""
    try:
        if platform not in SERVICES or not REPAIR_BRANCH.fullmatch(branch) or not COMMIT.fullmatch(base_sha):
            raise PublishError("发布需要官方平台、修复分支和完整的已核验基线提交")
        head = git(repo, "rev-parse", "--verify", f"refs/heads/{branch}^{{commit}}")
        if head == base_sha:
            raise PublishError("修复分支尚无补丁提交")
        git(repo, "merge-base", "--is-ancestor", base_sha, head)
        host, owner, origin = SERVICES[platform]
        token = access_token(repo, platform)

        def request(path, **kwargs):
            data = api(origin, token, path, **kwargs)
            expected = list if "?" in path else dict
            if not isinstance(data, expected):
                raise PublishError("平台返回了无法核对的响应")
            return data

        upstream = f"{owner}/{REPOSITORY}"
        route = f"/repos/{upstream}"
        project = request(route)
        if not public_repository(project, upstream) or project.get("default_branch") != "main":
            raise PublishError("无法确认官方仓库的公开 main 分支")
        login = request("/user").get("login", "")
        if not LOGIN.fullmatch(login):
            raise PublishError("无法确认发布账户")
        permissions = project.get("permissions") or project.get("permission") or {}
        can_push = permissions.get("push", login.casefold() == owner.casefold())
        target = upstream if can_push else f"{login}/{REPOSITORY}"
        pull = find_pull(request, route, branch, target)
        if pull is not None and (pull.get("state") in {"closed", "merged"} or pull.get("merged_at")
                                 or pull["head"].get("sha") == head):
            return submission(platform, host, upstream, pull, "existing", head)

        public_config = (("http.followRedirects", "false"), ("core.hooksPath", os.devnull))
        upstream_url = f"https://{host}/{upstream}.git"
        if remote_ref(repo, upstream_url, "refs/heads/main", public_config) != base_sha:
            raise PublishError("官方 main 已变化或镜像尚未同步。请核对基线后重试")
        if target != upstream:
            fork_repository(request, route, upstream, target)
        git_login = "x-access-token" if platform == "github" else login
        basic = base64.b64encode(f"{git_login}:{token}".encode()).decode("ascii")
        config = (*public_config, ("credential.helper", ""),
                  (f"http.https://{host}/.extraHeader", f"Authorization: Basic {basic}"))
        target_url = f"https://{host}/{target}.git"
        ref = f"refs/heads/{branch}"
        old = remote_ref(repo, target_url, ref, config)
        if old and old != head:
            git(repo, "merge-base", "--is-ancestor", old, head)
        if old != head:
            try:
                git(repo, "push", "--porcelain", "--no-follow-tags", "--recurse-submodules=no", target_url,
                    f"{head}:{ref}", config=config)
            except (PublishError, subprocess.TimeoutExpired):
                if remote_ref(repo, target_url, ref, config) != head:
                    raise
            else:
                if remote_ref(repo, target_url, ref, config) != head:
                    raise PublishError("远端修复分支与已核验提交不一致")
        if pull is not None:
            refreshed = find_pull(request, route, branch, target)
            return submission(platform, host, upstream, refreshed or pull, "existing", head)

        source_ref = branch if target == upstream else f"{login}:{branch}"
        try:
            pull = request(route + "/pulls", method="POST",
                           body={"head": source_ref, "base": "main", "title": title, "body": body, "draft": True})
        except PublishError:
            # A response can be lost after the host creates the PR.
            if existing := find_pull(request, route, branch, target):
                return submission(platform, host, upstream, existing, "existing", head)
            raise
        return submission(platform, host, upstream, pull, "created", head)
    except (PublishError, OSError, subprocess.TimeoutExpired, SystemExit) as error:
        reason = str(error) if isinstance(error, (PublishError, SystemExit)) else "发布命令暂不可用或超时"
        return {"platform": platform, "status": "pending", "reason": reason}
