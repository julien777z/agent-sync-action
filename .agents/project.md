# Agent Sync Action

## Canonical Configuration

Agent Sync owns agent configuration in `.agents/` and generates usable configuration for each
supported harness. A capability is complete only when its generated output includes the wiring
needed for discovery and use. Do not rely on manually maintained harness configuration or assumed
harness behavior to supply missing wiring. Preserve native trust and approval requirements: Agent
Sync approves hooks only when the canonical hooks config sets `approved`, and records that approval
through each harness's own approval mechanism, never by writing a harness's approval state itself.

For example, hook scripts require canonical event registrations in `.agents/hooks/hooks.json`,
which Agent Sync generates for each supported harness. Copying scripts without their registrations
is incomplete configuration.

## Skill Metadata

`short_description` is optional local metadata for skill indexes. Agent Sync records the last
upstream value and whether the installed summary is a local edit in the skill's `metadata`, so local
edits survive vendor refreshes while unchanged upstream summaries can update. Agent harnesses do not
recognize this field as a skill feature, so keep it out of consumer-facing capability documentation.
An existing vendored summary without provenance must be classified before refresh: mark
`metadata.agent_sync_local_short_description: true` to keep it, or remove `short_description` to
accept the upstream value.
