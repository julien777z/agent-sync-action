# Agent Sync Action

Manage Claude Code, Cursor, and Codex configuration from one canonical `.agents/`
directory.

## Features

- Mirrors skills, rules, agents, hooks, and settings to Claude Code, Cursor, and Codex.
- Supports the common skill and rule options, including explicit invocation and file scoping, in each harness's own format.
- Installs registered [skills.sh](https://www.skills.sh/) skills and keeps them current.
- Generates `AGENTS.md` from root guidance, always-on rules, and pointers to scoped rules.
- Validates your configuration, then rewrites generated files so they always match `.agents/`.
- Writes generated files at the repository root or under a directory you choose.
- Supports direct commits, pull requests, and read-only dry runs.

## Examples

### Mirror Agent Configuration

Use this workflow to mirror `.agents/` whenever its configuration changes on
`main`.

```yaml
name: Agent Sync

on:
  push:
    branches: [main]
    paths:
      - ".agents/**"

permissions:
  contents: write

jobs:
  sync:
    runs-on: ubuntu-latest
    steps:
      - uses: actions/checkout@v7
      - uses: julien777z/agent-sync-action@v0
```

### Sync External Sources

Use this scheduled workflow to install registered external skills and reference
directories, then mirror any resulting skill changes.

```yaml
name: Sync External Sources

on:
  schedule:
    - cron: "0 6 * * 1" # every Monday

permissions:
  contents: write

jobs:
  sync:
    runs-on: ubuntu-latest
    steps:
      - uses: actions/checkout@v7
      - uses: julien777z/agent-sync-action@v0
        with:
          refresh-external-resources: true
```

## Layout

| Path | Purpose |
|---|---|
| `agents/` | Agent definitions mirrored to supported harnesses. |
| `hooks/` | Hook scripts and supporting text files mirrored recursively, with required event registration in `hooks.json`. |
| `models/` | Per-agent harness model overrides. |
| `global.md` | Optional guidance placed first in `AGENTS.md`, or in the `output-dir` trees. |
| `project.md` | Optional project guidance placed after always-on rules in `AGENTS.md`. |
| `rules/` | Rules placed in `AGENTS.md` (or the `output-dir` trees) when always-on, or mirrored to Claude Code and Cursor when scoped. |
| `settings/` | Harness settings and default model configuration. |
| `permissions.json` | Shared shell command prefixes and skill scripts for Claude Code and Codex. |
| `skills/` | Skill directories mirrored to each harness, grouped in folders when you want them sorted. |
| `external_resources.json` | Registry of external skills and reference directories that Agent Sync can update. |
| `resources/` | Vendored reference directories, preserved as files rather than mirrored as skills. |

Only the directories and files your repository uses are required.

Register a reference collection with a directory path inside its upstream repository:

```json
{
  "version": 1,
  "resources": [
    {
      "kind": "directory",
      "name": "design-reference",
      "repo": "example/design-reference",
      "source_path": "guides",
      "update_on_sync": true
    }
  ]
}
```

Agent Sync copies that directory and repository legal files to `resources/design-reference/`,
and records its source in a small marker file. It does not expose the directory as a skill or
generate harness skill mirrors.

Skills may sit in folders — `skills/review/lint-diff/` — and the folders are yours to organize
by. A directory holding a `SKILL.md` is a skill and everything beside it belongs to that skill;
anything else is a grouping folder and is searched for skills. The folders never reach a harness:
each skill still mirrors to `skills/<name>`, so its name stays unique across the whole tree and a
grouping folder cannot namespace two skills apart.

A grouping folder can be a symlink to another tree of skills, such as
`.agents/skills/shared -> ../../shared-checkout/.agents/skills`. Every skill inside it mirrors like a
local one, and a linked folder holding no skill is skipped. A link that resolves to a folder
already being searched, or to one enclosing it, is rejected. When a skill name is found more than
once and at least one copy sits inside a linked folder, every copy of that name is left out with a
warning naming each path, and the remaining skills still mirror. A name defined twice outside
linked folders is an error.

## Inputs

| Input | Default | Purpose |
|---|---|---|
| `github-token` | `${{ github.token }}` | Token used to commit, push, or open a pull request. |
| `refresh-external-resources` | `false` | Update registered external skills and resources before mirroring. |
| `skills-cli-version` | *(tested version)* | Version of the skills CLI used to update external skills, when you need a different one. |
| `mode` | `commit` | Persist changes with `commit` or `pull-request`. |
| `agents-dir` | `.agents` | Agent configuration source directory. |
| `output-dir` | *(root)* | Directory holding the generated harness trees. |
| `dry-run` | `false` | Report differences without writing or committing; mirror drift fails the run, external-skill differences are informational. |

## Options

Each option is declared once — as an action input, or in canonical front matter — and the action
applies it across every harness. A front-matter option reaches each harness in the format it
accepts, so you never write a per-harness block.

### Output Location

The generated `.claude/`, `.cursor/`, and `.codex/` trees land at the repository root, where each
harness looks. Point `output-dir` at a directory to gather them below it instead, for installing
into each user's own configuration. Global guidance and always-on rules then move into that
directory too, as Claude Code and Cursor rules and as `.codex/AGENTS.md`, so a session with them
installed does not load them twice. The root `AGENTS.md` keeps the project guidance and scoped rule
pointers, and the workflow commits it alongside `.agents/`.

The workflow fails, naming the files, when `.gitignore` excludes a generated or vendored file it has
to commit.

### Root Instructions

Agent Sync strips front matter from optional `.agents/global.md` and `.agents/project.md` and
generates `AGENTS.md` in this order: global guidance, `alwaysApply: true` rule bodies, project
guidance, then concise pointers to `alwaysApply: false` rules. With `output-dir` set, the first two
go to the generated trees instead. Scoped rule bodies appear only in
the Claude Code and Cursor mirrors. Each pointer includes the rule description, canonical path, and
file patterns. A scoped rule without file patterns is pointed to by topic; Claude Code loads a rule
without `paths` unconditionally. Codex document capacity is sized to the generated file. If there
are no instruction sources, Agent Sync removes a prior `AGENTS.md` only when its generated marker
proves ownership.
Agent Sync does not inspect or manage `CLAUDE.md`; a repository retaining one must arrange for
Claude Code to read `AGENTS.md` independently.

### Rule Scope

A rule applies to every task by default. Give it `paths` and set `alwaysApply: false` to load
its Claude Code and Cursor mirrors only while matching files are in play. `paths` is the canonical
file-scope key. Agent Sync generates each harness's rule file with its native scope metadata, and
Codex gets the same patterns in its `AGENTS.md` pointers. Without `paths`, a scoped rule is selected
by topic in `AGENTS.md`, and Claude Code loads its mirror unconditionally. See the
[Claude Code rules](https://code.claude.com/docs/en/memory) and
[Cursor rules](https://docs.cursor.com/context/rules) documentation for project rule files and
scope keys.

```markdown
---
description: Python conventions.
paths: "**/*.py"
alwaysApply: false
---
```

### Explicit Invocation

A skill can be offered when a model finds it useful. Set `disable-model-invocation: true` for one
that should run only after a user invokes it. Agent Sync links the same `SKILL.md` to each harness;
the skill must also state its direct-invocation rule in its instructions.

```markdown
---
name: deploy
description: Deploy the application after explicit user approval.
disable-model-invocation: true
---
```

### Lifecycle Hooks

Put scripts and their supporting text files in `.agents/hooks/`. Agent Sync mirrors this tree to
`.claude/hooks/`, `.cursor/hooks/`, and `.codex/hooks/`, preserving relative paths and executable
intent. Executable source files, shell scripts, and files with a shebang become executable outputs.
Hook sources must be regular files or directories; symlinks are rejected.

Register shared command hooks for the supported harnesses in `.agents/hooks/hooks.json`:

```json
{
  "hooks": {
    "SessionStart": [
      {
        "hooks": [
          {
            "type": "command",
            "command": "python3 \"$(git rev-parse --show-toplevel)/.agents/hooks/session/start.py\"",
            "timeout": 10
          }
        ]
      }
    ]
  }
}
```

Agent Sync writes these registrations to `.codex/hooks.json`, `.cursor/hooks.json`, and the
`hooks` field in `.claude/settings.json`. Other Claude Code settings come from
`.agents/settings/claude.json`; that settings source must omit `hooks`. Hook registration belongs
in the shared event map. Other harness settings remain independent of hook registration.

The canonical event names and their harness events are:

| Canonical Type | Purpose | Claude Code | Codex | Cursor |
|---|---|---|---|---|
| `SessionStart` | Initialize a session. | `SessionStart` | `SessionStart` | `sessionStart` (self-hosted workers) |
| `SessionEnd` | Clean up a session. | `SessionEnd` | `SessionEnd` | `sessionEnd` (self-hosted workers) |
| `PreToolUse` | Inspect a tool call before execution. | `PreToolUse` | `PreToolUse` | `preToolUse` |
| `PostToolUse` | Observe a completed tool call. | `PostToolUse` | `PostToolUse` | `postToolUse` |
| `PreCompact` | Observe context compaction. | `PreCompact` | `PreCompact` | `preCompact` |
| `UserPromptSubmit` | Inspect a submitted prompt. | `UserPromptSubmit` | `UserPromptSubmit` | `beforeSubmitPrompt` |
| `SubagentStop` | Observe a subagent completing. | `SubagentStop` | `SubagentStop` | `subagentStop` |
| `Stop` | Check an agent turn as it ends. | `Stop` | `Stop` | `stop` |

Cursor receives a native project registration because Cursor Cloud Agents load hooks from
`.cursor/hooks.json`. Cursor also imports the generated Claude Code registration when **Include
Third-Party Plugins, Skills, and Other Configs** is enabled, so disable that import to avoid running
the same command twice. Managed Cursor Cloud Agents have no editor-lifetime session boundary, so
they do not run `sessionStart` or `sessionEnd`; self-hosted workers do.

Command handlers accept `type: "command"`, `command`, and an optional positive integer `timeout` in
seconds. A top-level `description` and group-level `matcher` are optional. The command selects the
entrypoint and may include its interpreter and arguments. Cursor's native schema preserves commands,
matchers, and timeouts; it omits the unsupported description field. The canonical schema accepts only
these documented shared events and fields; unknown or harness-specific options fail validation before
outputs change. `SessionEnd` timeouts cannot exceed three seconds because Codex enforces that limit.
Harness-only settings retain their native contracts.

When hook sources exist, `hooks.json` is required. Each top-level file or folder under `hooks/`
needs at least one command registration referencing that file or an entrypoint inside that folder.
Helpers and resources inside a registered folder need no separate registration. Missing registration
fails before generated files change, including in dry runs.

Commands must reference an existing canonical file using its repository-relative path, absolute
path, or the quoted Git-root form shown above. Dynamic path variables and indirect launcher names
cannot establish registration coverage. Matchers are emitted unchanged, and so are commands that use
neither `{{harness}}` nor the shared protocol, both described below.

A hook folder can contain its entrypoint, imported modules and resources:

```text
.agents/hooks/session/
├── start.py
├── helpers.py
└── resources/
    └── context.md
```

The example command runs `session/start.py`, which can import `helpers.py` and locate resources
relative to `__file__`. Choose any entrypoint filename in `command`; Agent Sync copies the whole
folder without guessing which file to execute.
Python bytecode caches are excluded from the source tree being mirrored.

With the default protocol, input JSON, tool names, matcher semantics, outputs and lifecycle timing
are owned by each harness. Write the entrypoint for the events it handles using the
[Claude Code](https://code.claude.com/docs/en/hooks), [Codex](https://learn.chatgpt.com/docs/hooks), and
[Cursor](https://cursor.com/docs/hooks) contracts. For example, Cursor session hooks apply to local
IDE sessions, while its cloud agents do not expose that same session lifecycle.

Use `{{harness}}` in a command where the script needs the name of the calling harness. It expands
to `claude`, `codex`, or `cursor`.

Set `"protocol": "shared"` on a command hook to use one JSON input and output contract across
harnesses. The generated command requires Python 3.9 or later. The handler receives the event name
in `hook_event_name`, the conversation ID in `session_id`, and the available actions in
`hook_capabilities`. Input also includes event-specific fields such as `prompt`, `tool_input`, or
`stop_hook_active` when supplied by the harness. `agent_sync` includes `harness`, `project_dir`,
and any `edited_files` reported by supported post-tool edit events. The shared protocol keeps
native registration, including matcher syntax and trust review.

Write no output or `{}` to proceed. Where the event advertises the action, return
`{"decision":"block","reason":"..."}`, `{"decision":"ask","reason":"..."}`,
`{"additional_context":"..."}`, or `{"user_message":"..."}`. The runtime translates those
fields into native hook responses. A shared prompt or pre-tool handler that fails stops its
pending action.

Pointing commands to canonical scripts through the Git root keeps them usable from subdirectories
and with custom source or output directories. Adjust the canonical path when using `agents-dir`.
Relocated outputs must be installed where the harness discovers them.

Some harnesses run project hooks only after the user approves them; today that is Codex, which also
requires the project to be trusted. Agent Sync leaves that review to the harness unless the owner of
`.agents/` approves the registered hooks by setting `approved` in `hooks.json`:

```json
{
  "approved": true,
  "hooks": { "SessionStart": [] }
}
```

Each `mirror-harnesses` run that writes, rather than a dry run, then records that approval through
each harness's own approval mechanism, for the user running it. In Codex, Agent Sync uses the
installed `codex` app server to list the hooks Codex loads for the repository root. When every hook
in the generated `.codex/hooks.json` is already loaded and trusted, nothing is written; otherwise
Agent Sync trusts the root as a project and approves each unapproved hook at its current definition,
and fails when Codex does not end up loading and trusting each of them. Where a harness is not
installed, its approval is skipped. `approved` defaults to `false` and is never written to a
generated registration.

### Shared Command Permissions

Define command permissions in `.agents/permissions.json`. Each `allow`, `ask`, or `deny` entry is
a literal argument prefix. An `allow` entry can also name a [skill script](#skill-scripts):

```json
{
  "allow": [["npm", "run", "check"]],
  "ask": [["npm", "install"]],
  "deny": [["npm", "publish"]]
}
```

Agent Sync writes supported rules to Claude Code settings and Codex exec policy. Harnesses that
cannot express a rule omit it. The canonical file keeps the rule for any adapter that adds support.
If rules overlap, deny takes precedence over ask, and ask over allow. Codex allow rules run
matching commands outside its sandbox, so keep grants scoped to trusted commands and workspaces.

#### Skill Scripts

An `allow` entry can also name a script inside one of your skills, by its path relative to the
skill directory. `ask` and `deny` don't take skill scripts: Codex gets no rule for one, and on
Claude Code the script still runs without the rule matching from inside the skill directory or
through `env` or `uv run`, so such a rule wouldn't stop it:

```json
{
  "allow": [
    {
      "skill": "release-notes",
      "script": "scripts/collect.py",
      "interpreter": ["python3"],
      "arguments": []
    }
  ]
}
```

- `skill`: a skill under `.agents/skills/`.
- `script`: a file inside that skill. It must stay inside the skill directory after links resolve.
- `interpreter`: optional arguments placed before the script, such as `["python3"]` or
  `["uv", "run"]`. Omit it to run the script directly, which requires the script to be executable.
- `arguments`: optional leading arguments after the script. Any further arguments still match.

Every run fails when the skill or the file is missing.

Claude Code gets two rules, for the script on its own and with further arguments:

```text
Bash(python3 */skills/release-notes/scripts/collect.py)
Bash(python3 */skills/release-notes/scripts/collect.py *)
```

The `*` before the path lets the rule match the script wherever the skill is installed, in the
repository or in a user's own skills directory. It also matches any other text in that position,
so the rule approves any `python3` command in which `/skills/release-notes/scripts/collect.py` is
followed by a space or the end of the command. That includes
`python3 -c '…' x/skills/release-notes/scripts/collect.py`, which runs the inline code. Without an
`interpreter`, the `*` also stands in for the program, so the rule approves any command at all in
which that path is followed by a space or the end, such as `rm -rf build x/skills/…/collect.py` or
`bash -c '<anything>' x/skills/release-notes/scripts/collect.py`.
Claude Code keeps such a rule and warns about it at startup. A different skill name, a different
script and a longer file name such as `collect.py.evil` don't match.

The rule also approves any file whose path ends in `/skills/release-notes/scripts/collect.py`, not
only your skill's copy: for example `/tmp/x/skills/release-notes/scripts/collect.py`, or the same
path under a cloned repository's `.claude/skills/`. Anyone who can create or change a file at such a
path, anywhere the agent can reach, can have it run without a prompt.

Codex command rules compare exact arguments and have no wildcard, and Cursor has no command rules,
so neither gets a rule for a skill script.

## External Skills

To add an external skill, find it on [skills.sh](https://www.skills.sh/), then add it to
`.agents/external_resources.json`. Use its source repository and upstream slug, choose the local skill
directory name you want, and set `update_on_sync` to keep it current.

For example, this installs the
[React best-practices](https://www.skills.sh/vercel-labs/agent-skills/vercel-react-best-practices) skill as
`.agents/skills/react-best-practices`:

```json
{
  "version": 1,
  "resources": [
    {
      "kind": "skill",
      "name": "react-best-practices",
      "repo": "vercel-labs/agent-skills",
      "skill": "vercel-react-best-practices",
      "update_on_sync": true
    }
  ]
}
```

- `name`: skill name, used locally unless `skill_name_override` is set.
- `repo`: source GitHub repository in `owner/repo` form.
- `skill`: upstream slug when it differs from `name`.
- `source_path`: optional path to the exact upstream skill directory relative to the repository,
  useful when a repository has multiple copies of a skill. The directory must contain its
  `SKILL.md` and may not contain symlinks.
- `category`: optional grouping path under `.agents/skills/`, with `/` between nested categories.
  Omitted, the skill sits at the top level. Each refresh installs the skill in this category and
  moves it here from anywhere else in the tree.
- `skill_name_override`: optional local name for the skill directory and `SKILL.md` front matter.
  The upstream skill still comes from `skill` (or `name` when `skill` is omitted). A refresh
  moves an existing vendored skill from `name` to `skill_name_override`.
- `update_on_sync`: required. Set this to `true` to install the skill whenever external
  resources refresh: when `refresh-external-resources` is `true`, or after a push changes
  `.agents/external_resources.json`.

### Category Folders

Add `category` to keep a vendored skill beside the skills it belongs with. This entry installs the
same skill as `.agents/skills/frontend/react-best-practices`:

```json
{
  "kind": "skill",
  "name": "react-best-practices",
  "repo": "vercel-labs/agent-skills",
  "skill": "vercel-react-best-practices",
  "category": "frontend",
  "update_on_sync": true
}
```

Installed skills record their source URL and keep the upstream license files from the same revision.
A source repository holding a symlink that points outside itself is refused.

## Local Development

```bash
uv sync --locked
uv run --locked python -m agent_sync refresh-external-resources
uv run --locked python -m agent_sync mirror-harnesses
uv run --locked black .
uv run --locked pyright
uv run --locked pyright -p .github/scripts
uv run --locked pytest
```

Both `agent_sync` commands take `--root`, `--agents-dir` and `--dry-run`. `mirror-harnesses` also takes `--output-dir`.

## Versioning

Use `@v0` for the moving major release or pin an immutable `vX.Y.Z` tag.
