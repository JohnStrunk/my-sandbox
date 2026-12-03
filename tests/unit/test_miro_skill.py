"""Regression test for the staged Miro MCP skill.

Proves the VM stages a small local Miro skill that tells a fresh agent
session how to use the Miro MCP server safely and read-only by default,
without vendoring the upstream miroapp/miro-ai skills.
"""

import re
from pathlib import Path

import pytest
import yaml

SKILL_RELPATH = Path("lima") / "agent-skills" / "miro" / "SKILL.md"


def _skill_text(repo_root: Path) -> str:
    path = repo_root / SKILL_RELPATH
    assert path.is_file(), f"missing skill file: {path}"
    return path.read_text(encoding="utf-8")


def _frontmatter(text: str) -> dict:
    match = re.match(r"^---\n(.*?)\n---\n", text, re.DOTALL)
    assert match, "SKILL.md must begin with YAML frontmatter"
    parsed = yaml.safe_load(match.group(1))
    assert isinstance(parsed, dict), "frontmatter must be a YAML mapping"
    return parsed


def _normalized(text: str) -> str:
    # Collapse whitespace so the check is robust to how the prose is re-wrapped.
    return " ".join(text.lower().split())


@pytest.mark.unit
def test_miro_skill_file_exists(repo_root: Path):
    assert (repo_root / SKILL_RELPATH).is_file()


@pytest.mark.unit
def test_miro_skill_frontmatter(repo_root: Path):
    frontmatter = _frontmatter(_skill_text(repo_root))
    assert frontmatter["name"] == "miro"
    description = frontmatter["description"]
    assert isinstance(description, str) and description.strip()
    for term in (
        "miro",
        "board",
        "mcp",
        "url",
        "frame",
        "widget",
        "scrum",
        "table",
    ):
        assert term in description.lower(), (
            f"description is missing trigger term: {term!r}"
        )


@pytest.mark.unit
@pytest.mark.parametrize(
    "needle",
    [
        # Identity first, read-only default.
        "user_who_am_i",
        "default to read-only",
        "prefer read operations",
        # Full board URL rule; no guessing, no search-by-name tool.
        "full board url",
        "movetowidget",
        "guess a board id",
        "search-by-name",
        # Frame scoping.
        "frame scoping",
        "more than a few hundred widgets",
        "do not fetch the whole board first",
        # Write safety.
        "write safety",
        "scratch board",
        "ask the user before destructive work",
        # canvas_update_from_svg deletes items missing from the document.
        "canvas_update_from_svg",
        "data-miro-id",
        "deletes items that the new document does not contain",
        # Recovery via board history.
        "board history",
        # One team per connection.
        "one team per connection",
        "a second authorization replaces the first",
        "different team than your current authorization",
        # Daily caps.
        "2,000",
        "10,000",
        # 2026 tool renames and removals.
        "context_",
        "layout_",
        "diagram_",
        "doc_",
        "table_",
        # Authentication and logout, VM-only.
        "opencode mcp auth miro",
        "opencode mcp logout miro",
        "--standalone",
        # Logout removes only the local credential; the grant survives.
        "does not revoke the grant",
        "miro account settings",
        # Data handling.
        "rh-restricted",
        # Fallback.
        "miro web ui",
        "no api token",
    ],
)
def test_miro_skill_encodes_required_rules(repo_root: Path, needle: str):
    normalized = _normalized(_skill_text(repo_root))
    assert needle.lower() in normalized, (
        f"miro skill is missing a required rule: {needle!r}"
    )


@pytest.mark.unit
def test_miro_skill_is_staged_for_opencode_discovery(repo_root: Path):
    # Credential-free discovery contract: a global OpenCode skill resolves
    # from its path (<home>/.agents/skills/<name>/SKILL.md). The path sets
    # the skill ID; the frontmatter name is a display label. This test does
    # not call `opencode` or any network; it checks the staging script and
    # the source layout only.
    script = (repo_root / "lima" / "provision-user.sh").read_text(encoding="utf-8")
    assert "for skill in devbox-tools miro; do" in script
    assert 'cp -R "$skill_src" "$skill_dst"' in script

    # The staged tree is a copy of lima/agent-skills/miro, so the guest path
    # is <home>/.agents/skills/miro/SKILL.md.
    assert (repo_root / SKILL_RELPATH).is_file()


@pytest.mark.unit
def test_readmes_describe_miro_guidance_and_point_to_staged_skill(repo_root: Path):
    for readme in ("README.md", "lima/README.md"):
        text = _normalized((repo_root / readme).read_text(encoding="utf-8"))
        assert "miro" in text, f"{readme} does not mention the Miro guidance"
        assert ".agents/skills/miro/skill.md" in text, (
            f"{readme} does not point to the staged miro skill"
        )
