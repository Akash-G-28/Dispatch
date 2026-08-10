import pytest

from app.core.policies import assert_tool_allowed


def test_read_tools_need_no_approval():
    assert_tool_allowed("notion.search")
    assert_tool_allowed("github.read_repo")


def test_unknown_tools_are_denied_by_default():
    with pytest.raises(PermissionError, match="disabled"):
        assert_tool_allowed("github.delete_repo")


def test_explicitly_disabled_tool_is_denied():
    with pytest.raises(PermissionError, match="disabled"):
        assert_tool_allowed("playwright.browser_run_code_unsafe")


def test_write_tool_requires_approval():
    with pytest.raises(PermissionError, match="approval required"):
        assert_tool_allowed("github.create_issue")
    assert_tool_allowed("github.create_issue", approved=True)


def test_notification_tool_requires_state_change():
    with pytest.raises(PermissionError, match="State change required"):
        assert_tool_allowed("slack.send_message", approved=True)
    assert_tool_allowed("slack.send_message", state_changed=True)
