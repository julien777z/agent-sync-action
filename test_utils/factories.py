from polyfactory.factories.pydantic_factory import ModelFactory

from agent_sync.models.document import RuleFrontMatter, SkillFrontMatter
from agent_sync.models.hooks import CommandHook, HookMatcher, HooksConfig
from agent_sync.models.registry import ExternalDirectory, ExternalSkill
from agent_sync.models.settings import SkillScriptCommand


class SkillFrontMatterFactory(ModelFactory[SkillFrontMatter]):
    """Build valid canonical skill metadata."""

    __model__ = SkillFrontMatter
    __by_name__ = True
    __use_defaults__ = True

    name = "sample-skill"
    description = "Does a thing."


class RuleFrontMatterFactory(ModelFactory[RuleFrontMatter]):
    """Build canonical rule metadata with deterministic defaults."""

    __model__ = RuleFrontMatter
    __by_name__ = True

    description = "A rule."
    paths = None
    always_apply = True
    starlark = None


class HooksConfigFactory(ModelFactory[HooksConfig]):
    """Build shared lifecycle registration with deterministic matcher groups."""

    __model__ = HooksConfig

    description = "Workspace initialization"
    approved = False

    @classmethod
    def hooks(cls) -> dict[str, list[HookMatcher]]:
        """Register one command for session startup and resume."""

        return {
            "SessionStart": [
                HookMatcher(
                    hooks=[
                        CommandHook(
                            type="command",
                            command='python3 "$(git rev-parse --show-toplevel)/.agents/hooks/session/start.py"',
                            timeout=3,
                        )
                    ]
                )
            ]
        }


class SkillScriptCommandFactory(ModelFactory[SkillScriptCommand]):
    """Build permission entries naming one script of the sample skill."""

    __model__ = SkillScriptCommand

    skill = SkillFrontMatterFactory.name
    script = "scripts/collect.py"
    interpreter = ["python3"]
    arguments: list[str] = []


class ExternalSkillFactory(ModelFactory[ExternalSkill]):
    """Build valid external-skill registrations."""

    __model__ = ExternalSkill
    __use_defaults__ = True

    name = "sample"
    repo = "example/repository"
    update_on_sync = True


class ExternalDirectoryFactory(ModelFactory[ExternalDirectory]):
    """Build valid external-reference registrations."""

    __model__ = ExternalDirectory

    name = "sample-reference"
    repo = "example/reference"
    source_path = "guides"
    update_on_sync = True
