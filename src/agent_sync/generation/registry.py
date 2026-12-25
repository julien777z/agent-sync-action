from typing import Final

from agent_sync.generation.agents import generate_agents
from agent_sync.generation.hooks import generate_codex_hooks, generate_cursor_hooks, generate_hook_files
from agent_sync.generation.instructions import generate_instructions, generate_shared_instructions
from agent_sync.generation.rules import generate_codex_rules, generate_rule_mirrors
from agent_sync.generation.settings import (
    generate_claude_code_settings,
    generate_codex_settings,
)
from agent_sync.generation.skills import generate_skills
from agent_sync.models.generation import ArtifactRegistration, GenerationContext
from agent_sync.models.output import ArtifactKind, Harness, HarnessAdapter, Manifest
from agent_sync.utils import AgentSyncError
from agent_sync.workspace import SKILLS_DIRNAME

ARTIFACT_REGISTRY: Final[dict[ArtifactKind, ArtifactRegistration]] = {
    ArtifactKind.SKILL: ArtifactRegistration(
        owned_directory=SKILLS_DIRNAME,
        owned_files=HarnessAdapter(claude=(), cursor=(), codex=()),
        handlers=HarnessAdapter(claude=generate_skills, cursor=generate_skills, codex=generate_skills),
    ),
    ArtifactKind.AGENT: ArtifactRegistration(
        owned_directory="agents",
        owned_files=HarnessAdapter(claude=(), cursor=(), codex=()),
        handlers=HarnessAdapter(claude=generate_agents, cursor=generate_agents, codex=None),
    ),
    ArtifactKind.RULE: ArtifactRegistration(
        owned_directory="rules",
        owned_files=HarnessAdapter(claude=(), cursor=(), codex=()),
        handlers=HarnessAdapter(
            claude=generate_rule_mirrors, cursor=generate_rule_mirrors, codex=generate_codex_rules
        ),
    ),
    ArtifactKind.HOOK: ArtifactRegistration(
        owned_directory="hooks",
        owned_files=HarnessAdapter(claude=(), cursor=("hooks.json",), codex=("hooks.json",)),
        handlers=HarnessAdapter(
            claude=generate_hook_files, cursor=generate_cursor_hooks, codex=generate_codex_hooks
        ),
    ),
    ArtifactKind.SETTING: ArtifactRegistration(
        owned_directory=None,
        owned_files=HarnessAdapter(claude=("settings.json",), cursor=(), codex=("config.toml",)),
        handlers=HarnessAdapter(
            claude=generate_claude_code_settings, cursor=None, codex=generate_codex_settings
        ),
    ),
    ArtifactKind.INSTRUCTIONS: ArtifactRegistration(
        owned_directory=None,
        owned_files=HarnessAdapter(claude=(), cursor=(), codex=("AGENTS.md",)),
        handlers=HarnessAdapter(claude=None, cursor=None, codex=generate_shared_instructions),
    ),
}


def reject_unused_model_overrides(context: GenerationContext) -> None:
    """Reject an agent model override for a harness that has no agents to apply it to."""

    agents = ARTIFACT_REGISTRY[ArtifactKind.AGENT].handlers

    for slug, override in context.source_config.model_overrides.items():
        for harness in Harness:
            if agents.for_harness(harness) is None and override.for_harness(harness) is not None:
                raise AgentSyncError(
                    f"Agent {slug!r} overrides the {harness.value} model, which has no agents"
                )


def generate_manifest(context: GenerationContext) -> Manifest:
    """Generate the complete desired harness-output manifest from one run's loaded sources."""

    reject_unused_model_overrides(context)

    harness_outputs = [
        output
        for registration in ARTIFACT_REGISTRY.values()
        for harness in Harness
        if (handler := registration.handlers.for_harness(harness)) is not None
        for output in handler(context, harness)
    ]

    return Manifest(outputs=[*generate_instructions(context), *harness_outputs])


def owned_harness_directories() -> tuple[tuple[Harness, str], ...]:
    """Return every harness directory fully owned by the registry."""

    return tuple(
        (harness, registration.owned_directory)
        for registration in ARTIFACT_REGISTRY.values()
        if registration.owned_directory is not None
        for harness in Harness
        if registration.handlers.for_harness(harness) is not None
    )


def owned_harness_files() -> tuple[tuple[Harness, str], ...]:
    """Return every file directly under a harness directory that the registry owns."""

    return tuple(
        (harness, filename)
        for registration in ARTIFACT_REGISTRY.values()
        for harness in Harness
        for filename in registration.owned_files.for_harness(harness)
    )
