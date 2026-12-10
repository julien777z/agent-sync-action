# Agent Sync Action

## Canonical Configuration

Define each shared capability once in `.agents/` using provider-neutral fields. Harness adapters
translate each supported part into discoverable native configuration. Declare whatever differs by
harness once per item, as one model with a field for every harness holding what that harness does,
or `None` where it cannot express the item, which it silently omits; never as a constant, map or
branch kept for one harness. Keep those parts in the canonical source so adding adapter support later
requires no configuration changes. Extend the canonical schema and adapters whenever Agent Sync
can represent a capability. Preserve native trust and approval requirements: Agent Sync approves
hooks only when the canonical hooks config sets `approved`, and records that approval through each
harness's own approval mechanism, never by writing a harness's approval state itself.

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
