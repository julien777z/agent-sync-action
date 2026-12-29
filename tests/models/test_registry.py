from pathlib import Path

import pytest
from pydantic import ValidationError

from agent_sync.models.registry import ExternalDirectory, ExternalSkill, ResourcesRegistry
from test_utils.factories import ExternalDirectoryFactory, ExternalSkillFactory


class TestResourcesRegistry:
    """Test that registry entries are validated and resolve their names."""

    def test_upstream_slug_defaults_to_name(self) -> None:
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
        ids=["uncategorized", "category", "nested-category"],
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

    def test_override_keeps_upstream_selector(self) -> None:
        """Test that a local name override sets the local path and leaves the upstream selector alone."""

        skill = ExternalSkillFactory.build(
            name="upstream-skill", skill_name_override="local-skill", category="review"
        )

        assert skill.upstream_skill == "upstream-skill"
        assert skill.local_name == "local-skill"
        assert skill.relative_path == Path("review/local-skill")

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

    @pytest.mark.parametrize("source_path", ["/absolute", "../escape", "guides/../../escape", ""])
    def test_source_path_stays_in_repository(self, source_path: str) -> None:
        """Test that paths cannot escape the upstream snapshot."""

        with pytest.raises(ValidationError):
            ExternalDirectoryFactory.build(source_path=source_path)

    def test_duplicate_directory_names_fail(self) -> None:
        """Test that registrations cannot target the same directory."""

        with pytest.raises(ValidationError, match="names must be unique"):
            ResourcesRegistry(
                resources=[
                    ExternalDirectoryFactory.build(),
                    ExternalDirectoryFactory.build(repo="example/other-reference"),
                ]
            )

    @pytest.mark.parametrize("kind", ["unknown", None], ids=["invalid", "missing"])
    def test_invalid_kind_and_missing_kind_fail(self, kind: str | None) -> None:
        """Test that every resource selects a supported vendoring behavior."""

        resource = ExternalDirectoryFactory.build().model_dump()
        if kind is None:
            del resource["kind"]
        else:
            resource["kind"] = kind

        with pytest.raises(ValidationError):
            ResourcesRegistry.model_validate({"resources": [resource]})
