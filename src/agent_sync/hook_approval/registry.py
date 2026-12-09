from collections.abc import Callable
from typing import Final

from agent_sync.hook_approval.codex import approve_codex_hooks
from agent_sync.models.hooks import HooksConfig
from agent_sync.models.output import Harness
from agent_sync.models.workspace import Workspace

type HookApprover = Callable[[Workspace, HooksConfig], None]

HOOK_APPROVERS: Final[dict[Harness, HookApprover]] = {
    Harness.CODEX: approve_codex_hooks,
}


def approve_hooks(workspace: Workspace, config: HooksConfig | None) -> None:
    """Record the owner's approval of a run's hook registration in every harness that requires one."""

    if config is None or not config.approved:
        return

    for approve in HOOK_APPROVERS.values():
        approve(workspace, config)
