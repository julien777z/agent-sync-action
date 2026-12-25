import re
from pathlib import Path
from typing import Final

import yaml

DRY_RUN_FLAG: Final[str] = "${{ inputs.dry-run == 'true' && '--dry-run' || '' }}"
FLAG_VARIABLE: Final[re.Pattern[str]] = re.compile(r'(--[a-z-]+) "\$([A-Z_]+)"')

STEP_INPUTS: Final[dict[str, tuple[str, dict[str, str], dict[str, str]]]] = {
    "Decide external-resource refresh": (
        'python "$GITHUB_ACTION_PATH/.github/scripts/refresh_external_resources.py"',
        {
            "--force": "${{ inputs.refresh-external-resources }}",
            "--event": "${{ github.event_name }}",
            "--before": "${{ github.event.before }}",
            "--agents-dir": "${{ inputs.agents-dir }}",
        },
        {},
    ),
    "Refresh external resources": (
        "python -m agent_sync refresh-external-resources",
        {"--agents-dir": "${{ inputs.agents-dir }}"},
        {"AGENT_SYNC_SKILLS_CLI_VERSION": "${{ inputs.skills-cli-version }}"},
    ),
    "Run agent sync": (
        "python -m agent_sync mirror-harnesses",
        {"--agents-dir": "${{ inputs.agents-dir }}", "--output-dir": "${{ inputs.output-dir }}"},
        {},
    ),
    "Persist changes": (
        'python "$GITHUB_ACTION_PATH/.github/scripts/persist_changes.py"',
        {
            "--agents-dir": "${{ inputs.agents-dir }}",
            "--output-dir": "${{ inputs.output-dir }}",
            "--mode": "${{ inputs.mode }}",
            "--ref": "${{ github.ref_name }}",
        },
        {
            "AGENT_SYNC_SKILLS_CLI_VERSION": "${{ inputs.skills-cli-version }}",
            "GH_TOKEN": "${{ inputs.github-token }}",
        },
    ),
    "Verify sync idempotence": (
        "python -m agent_sync mirror-harnesses",
        {"--agents-dir": "${{ inputs.agents-dir }}", "--output-dir": "${{ inputs.output-dir }}"},
        {},
    ),
}


class TestAction:
    """Test that the reusable action and repository workflow keep their contract."""

    def test_uses_unique_marketplace_name(self) -> None:
        """Test that the action publishes under its complete product name."""

        action = yaml.safe_load(Path("action.yml").read_text(encoding="utf-8"))

        assert action["name"] == "Agent Sync Action"

    def test_keeps_the_public_input_contract(self) -> None:
        """Test that action inputs and defaults keep their documented contract."""

        action = yaml.safe_load(Path("action.yml").read_text(encoding="utf-8"))

        assert action["inputs"] == {
            "github-token": {
                "description": "Token used to commit and push changes (or open a pull request).",
                "default": "${{ github.token }}",
            },
            "refresh-external-resources": {
                "description": "Force vendoring external skills and resources from the registry before mirroring.",
                "default": "false",
            },
            "skills-cli-version": {
                "description": (
                    "Version of the skills CLI used to update external skills; empty uses the version "
                    "tested with this release."
                ),
                "default": "",
            },
            "mode": {
                "description": "How to persist changes — commit (push to the branch) or pull-request.",
                "default": "commit",
            },
            "agents-dir": {
                "description": (
                    "Source-of-truth directory name; the external registry is read from this directory."
                ),
                "default": ".agents",
            },
            "output-dir": {
                "description": (
                    "Directory holding generated harness trees, relative to the repository "
                    "root; empty writes them at the root."
                ),
                "default": "",
            },
            "dry-run": {
                "description": (
                    "Report changes without writing; harness mirror drift fails while external updates "
                    "remain informational."
                ),
                "default": "false",
            },
        }

    def test_steps_receive_their_inputs(self) -> None:
        """Test that each step running repository code passes on every action input it depends on."""

        steps = yaml.safe_load(Path("action.yml").read_text(encoding="utf-8"))["runs"]["steps"]
        received: dict[str, tuple[str, dict[str, str], dict[str, str]]] = {}

        for step in steps:
            command, _, arguments = step.get("run", "").partition(" --")

            if "agent_sync " not in command and "/.github/scripts/" not in command:
                continue

            variables = dict(step["env"])
            flags = {
                flag: variables.pop(variable, "")
                for flag, variable in FLAG_VARIABLE.findall(f"--{arguments}")
            }

            received[step["name"]] = (command, flags, variables)

        assert received == STEP_INPUTS

    def test_keeps_configurable_values_out_of_the_scripts(self) -> None:
        """Test that a consumer's value reaches bash as data rather than as script text."""

        steps = yaml.safe_load(Path("action.yml").read_text(encoding="utf-8"))["runs"]["steps"]
        scripts = [step["run"].replace(DRY_RUN_FLAG, "") for step in steps if "run" in step]

        assert scripts
        assert not [script for script in scripts if "${{" in script]

    def test_pull_requests_run_current_checkout(self) -> None:
        """Test that pull-request CI invokes the action from the current checkout."""

        workflow_text = Path(".github/workflows/test.yml").read_text(encoding="utf-8")

        assert "uv run --locked python -m agent_sync mirror-harnesses" in workflow_text
        assert "uses: ./" in workflow_text
        assert 'refresh-external-resources: "true"' in workflow_text

    def test_sets_up_node_when_vendoring_may_run(self) -> None:
        """Test that Node setup covers initial and post-rebase vendoring."""

        steps = yaml.safe_load(Path("action.yml").read_text(encoding="utf-8"))["runs"]["steps"]
        node_steps = [step for step in steps if step.get("uses", "").startswith("actions/setup-node@")]

        assert [(step["if"], step["with"]) for step in node_steps] == [
            (
                "${{ steps.refresh.outputs.enabled == 'true' || inputs.mode == 'commit' }}",
                {"node-version-file": "${{ github.action_path }}/.nvmrc"},
            )
        ]

    def test_agent_sync_workflow_runs_on_feature_branches(self) -> None:
        """Test that repository mirroring is not restricted to the default branch."""

        workflow = yaml.safe_load(Path(".github/workflows/agent-sync.yml").read_text(encoding="utf-8"))

        # YAML 1.1 reads the bare key `on` as true.
        assert "branches" not in workflow[True]["push"]
        assert "./" in [step.get("uses") for step in workflow["jobs"]["sync"]["steps"]]
