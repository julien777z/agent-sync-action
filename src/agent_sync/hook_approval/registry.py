from collections.abc import Callable
from typing import Final

from agent_sync.hook_approval.codex import approve_codex_hooks
from agent_sync.models.hooks import HooksConfig
from agent_sync.models.output import Harness
from agent_sync.models.settings import Workspace
from agent_sync.utils import load_json_model
from agent_sync.workspace import agents_dir

type HookApprover = Callable[[Workspace, HooksConfig], None]

HOOK_APPROVERS: Final[dict[Harness, HookApprover]] = {
    Harness.CODEX: approve_codex_hooks,
}


def approve_hooks(workspace: Workspace) -> None:
    """Record the owner's approval of the registered hooks in every harness that requires one."""

    config = load_json_model(agents_dir(workspace) / "hooks/hooks.json", HooksConfig)

    if config is None or not config.approved:
        return

    for approve in HOOK_APPROVERS.values():
        approve(workspace, config)
