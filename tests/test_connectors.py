import pytest

from app.connectors import demo_connectors
from app.connectors.github_mcp import GitHubMCPConnector
from app.connectors.notion_mcp import NotionMCPConnector
from app.connectors.slack_mcp import SlackMCPConnector


async def test_demo_connectors_are_wired_by_name():
    bundle = demo_connectors()
    assert (bundle.github.name, bundle.notion.name, bundle.slack.name) == (
        "github",
        "notion",
        "slack",
    )


@pytest.mark.parametrize(
    "connector", [GitHubMCPConnector(), NotionMCPConnector(), SlackMCPConnector()]
)
async def test_healthchecks_report_demo_mode(connector):
    assert await connector.healthcheck() == {"connector": connector.name, "status": "demo"}


async def test_create_repo_returns_demo_coordinates():
    result = await GitHubMCPConnector().create_repo("my-repo", "description", approved=True)
    assert result == {
        "full_name": "demo-org/my-repo",
        "url": "https://github.com/demo-org/my-repo",
    }


async def test_create_issue_url_matches_issue_number():
    result = await GitHubMCPConnector().create_issue(
        "demo-org/my-repo", "Task", "Body", approved=True
    )
    assert result["title"] == "Task"
    assert result["url"].endswith(f"/demo-org/my-repo/issues/{result['number']}")


async def test_create_issue_requires_approval():
    with pytest.raises(PermissionError):
        await GitHubMCPConnector().create_issue("repo", "Task", "Body", approved=False)


async def test_standards_retrieval_is_read_only_and_includes_pattern():
    standards = await NotionMCPConnector().get_relevant_standards("document_generation")
    assert len(standards) == 3
    assert standards[-1]["title"] == "Delivery pattern: document_generation"
    assert all(item["source"].startswith("demo://notion/") for item in standards)


async def test_slack_status_requires_a_state_change():
    with pytest.raises(PermissionError):
        await SlackMCPConnector().send_status("done", state_changed=False)
    assert await SlackMCPConnector().send_status("done", state_changed=True) == {
        "channel": "demo-ai-delivery",
        "ts": "demo",
        "message": "done",
    }
