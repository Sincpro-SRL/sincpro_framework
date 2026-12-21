"""Every skill's frontmatter is YAML a strict reader loads, naming the skill it heads.

What it protects: Claude Code's loader forgives an unquoted `description` holding `: `, but the
knowledge base regenerates its prompts from these skills with a strict YAML reader
(`make sync-framework` in sincpro_internal_mcp), and one such description stops that sync for
every release after it (#486).
"""

from pathlib import Path

import pytest
import yaml

SKILLS = Path(__file__).resolve().parents[2] / ".claude" / "skills"


@pytest.mark.parametrize(
    "skill", sorted(SKILLS.glob("*/SKILL.md")), ids=lambda skill: skill.parent.name
)
def test_a_skill_frontmatter_is_yaml_that_names_its_skill(skill: Path):
    text = skill.read_text(encoding="utf-8")
    assert text.startswith("---\n"), f"{skill.parent.name} has no frontmatter"

    frontmatter = yaml.safe_load(text.split("---\n")[1])

    assert frontmatter["name"] == skill.parent.name
    assert isinstance(frontmatter["description"], str) and frontmatter["description"]
