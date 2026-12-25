from pathlib import Path

import pytest
from pydantic import ValidationError

from agent_sync.models.registry import ExternalDirectory, ExternalSkill, ResourcesRegistry
from tests.factories import ExternalSkillFactory


class TestExternalSkillModel:
    """Test that external-skill registry validation and defaults work."""

    def test_upstream_slug_defaults_to_registry_name(self) -> None:
        """Test that an omitted upstream selector uses the registry name."""

        skill = ExternalSkillFactory.build(name="sample-skill")

        assert skill.upstream_skill == "sample-skill"

    @pytest.mark.parametrize("name", ["Bad Name", "UPPER", "-leading", "sample\n"])
    def test_invalid_skill_names_fail(self, name: str) -> None:
        """Test that unsafe external skill names are rejected."""

        with pytest.raises(ValidationError):
            ExternalSkillFactory.build(name=name)

    @pytest.mark.parametrize("skill", ["Bad Name", "UPPER", "../escape"])
    def test_invalid_upstream_skill_names_fail(self, skill: str) -> None:
        """Test that unsafe upstream skill selectors are rejected."""

        with pytest.raises(ValidationError):
            ExternalSkillFactory.build(skill=skill)

    @pytest.mark.parametrize(
        ("category", "expected"),
        [(None, Path("sample")), ("review", Path("review/sample")), ("web/react", Path("web/react/sample"))],
    )
    def test_category_places_the_skill(self, category: str | None, expected: Path) -> None:
        """Test that the declared folder becomes the skill's path under the skills directory."""

        skill = ExternalSkillFactory.build(category=category)

        assert skill.relative_path == expected

    @pytest.mark.parametrize(
        "category", ["", "Review", "../escape", "review/", "/review", "review//web", "a b"]
    )
    def test_invalid_categories_fail(self, category: str) -> None:
        """Test that unsafe or malformed grouping folders are rejected."""

        with pytest.raises(ValidationError):
            ExternalSkillFactory.build(category=category)

    def test_unknown_key_fails(self) -> None:
        """Test that a registry entry holding an unsupported key is rejected."""

        with pytest.raises(ValidationError, match="Extra inputs are not permitted"):
            ExternalSkill.model_validate({**ExternalSkillFactory.build().model_dump(), "folder": "review"})

    def test_unsupported_version_fails(self) -> None:
        """Test that a registry written for another format version is rejected."""

        with pytest.raises(ValidationError, match="version\n  Input should be 1"):
            ResourcesRegistry.model_validate({"version": 2})

    @pytest.mark.parametrize("skill_name_override", ["Bad Name", "UPPER", "../escape"])
    def test_invalid_skill_name_overrides_fail(self, skill_name_override: str) -> None:
        """Test that invalid local skill names are rejected."""

        with pytest.raises(ValidationError):
            ExternalSkillFactory.build(skill_name_override=skill_name_override)

    def test_update_on_sync_is_required(self) -> None:
        """Test that every registry entry chooses its update behavior explicitly."""

        with pytest.raises(ValidationError, match="update_on_sync"):
            ExternalSkill.model_validate({"name": "sample", "repo": "example/sample"})

    def test_duplicate_local_skill_names_fail(self) -> None:
        """Test that entries cannot silently overwrite one local skill directory."""

        with pytest.raises(ValidationError, match="names must be unique"):
            ResourcesRegistry(
                resources=[
                    ExternalSkillFactory.build(repo="example/first"),
                    ExternalSkillFactory.build(repo="example/second"),
                ]
            )

    def test_override_name_sets_local_path_without_changing_upstream_selector(self) -> None:
        """Test that a local name override preserves the upstream selector."""

        skill = ExternalSkillFactory.build(
            name="no-ai-slop",
            repo="example/writing",
            skill_name_override="no-text-ai-slop",
            category="review",
        )

        assert skill.upstream_skill == "no-ai-slop"
        assert skill.local_name == "no-text-ai-slop"
        assert skill.relative_path == Path("review/no-text-ai-slop")

    def test_duplicate_override_names_fail(self) -> None:
        """Test that duplicate local names are rejected."""

        with pytest.raises(ValidationError, match="names must be unique"):
            ResourcesRegistry(
                resources=[
                    ExternalSkillFactory.build(
                        name="original", repo="example/one", skill_name_override="shared"
                    ),
                    ExternalSkillFactory.build(name="shared", repo="example/two"),
                ]
            )

    @pytest.mark.parametrize("nested_first", [False, True])
    def test_overlapping_skill_destinations_fail(self, nested_first: bool) -> None:
        """Test that a skill cannot also be another skill's category directory."""

        parent = ExternalSkillFactory.build(name="review", repo="example/one")
        child = ExternalSkillFactory.build(name="child", repo="example/two", category="review")
        resources: list[ExternalSkill | ExternalDirectory] = (
            [child, parent] if nested_first else [parent, child]
        )

        with pytest.raises(ValidationError, match="destinations overlap"):
            ResourcesRegistry(resources=resources)
