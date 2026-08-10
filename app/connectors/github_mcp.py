import hashlib

from app.connectors.base import BaseConnector
from app.core.policies import assert_tool_allowed
from app.core.sentry_setup import traced

DEMO_ORG = "demo-org"


def demo_repo_payload(repo_name: str) -> dict:
    full_name = f"{DEMO_ORG}/{repo_name}"
    return {"full_name": full_name, "url": f"https://github.com/{full_name}"}


def demo_issue_payload(repo: str, title: str) -> dict:
    digest = hashlib.sha256(f"{repo}\0{title}".encode()).digest()
    number = int.from_bytes(digest[:4], "big") % 10000
    return {"number": number, "title": title, "url": f"https://github.com/{repo}/issues/{number}"}


class GitHubMCPConnector(BaseConnector):
    name = "github"

    async def create_repo(self, repo_name: str, description: str, *, approved: bool) -> dict:
        assert_tool_allowed("github.create_repo", approved=approved)
        with traced("connector.github", "Create starter repository"):
            return demo_repo_payload(repo_name)

    async def create_issue(self, repo: str, title: str, body: str, *, approved: bool) -> dict:
        assert_tool_allowed("github.create_issue", approved=approved)
        with traced("connector.github", "Create starter issue"):
            return demo_issue_payload(repo, title)
