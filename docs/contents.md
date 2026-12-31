# Documentation contents

This document indexes the BeatCue documentation set and points readers to the
right source of truth for use, maintenance, design, and planning work.

## Index

- [Documentation contents](contents.md) - This index of repository
  documentation.
- [Users' guide](users-guide.md) - User-facing behaviour, expected workflows,
  and public-facing guarantees as BeatCue grows.
- [Developers' guide](developers-guide.md) - Maintainer workflows, development
  commands, and implementation practices.
- [Repository layout](repository-layout.md) - The purpose and ownership
  boundary of the main repository paths.
- [Documentation style guide](documentation-style-guide.md) - Writing,
  Markdown, roadmap, Architecture Decision Record (ADR), and Request for
  Comments (RFC) conventions for repository documentation.
- [Scripting standards](scripting-standards.md) - Standards for robust helper
  scripts, command execution, and command mocking.

## Design and review

- [BeatCue technical design](beatcue-technical-design.md) - The main system
  design, architecture, contracts, and planned evolution.
- [BeatCue Logisphere design stage review](beatcue-logisphere-design-stage-review.md)
  - Multi-perspective review notes for the design stage.
- [Complexity antipatterns and refactoring strategies](complexity-antipatterns-and-refactoring-strategies.md)
  - Refactoring guidance and complexity patterns relevant to the codebase.

## Vendored upstream guides

- [Cuprum users' guide](cuprum-users-guide.md) - Imported verbatim from Cuprum
  `v0.2.0-beta3`; the reference for every Cuprum API BeatCue uses.
- [Cuprum 0.2.0 migration guide](cuprum-v0-2-0-migration-guide.md) - Imported
  verbatim from Cuprum `v0.2.0-beta3`; changes between 0.1 and 0.2.0 and
  between the 0.2.0 betas.
- [Cuprum command runner adoption](cuprum-adoption.md) - Provenance, tag and
  digest verification, and how the vendored guides were imported.
- [CmdMox users' guide](cmd-mox-users-guide.md) - Imported verbatim from CmdMox
  `v0.3.0-beta1`; the reference for the CmdMox APIs BeatCue's tests use.
- [CmdMox 0.3.0 migration guide](cmd-mox-v0-3-0-migration-guide.md) - Imported
  verbatim from CmdMox `v0.3.0-beta1`; changes between 0.2.0 and 0.3.0.
- [CmdMox adoption record](cmd-mox-adoption.md) - Provenance, tag and digest
  verification, vendored guides, usage inventory, and migration assessment.

## Postmortems

- [Cuprum v0.2.0-beta3 adoption](postmortems/cuprum-v0-2-0-beta3-adoption.md) -
  Documentation, performance, API flexibility and ergonomics findings from the
  command-runner adoption, with measurements and upstream recommendations.
- [CmdMox v0.3.0-beta1 adoption](postmortems/cmd-mox-v0-3-0-beta1-adoption.md) -
  Documentation, performance, API flexibility and ergonomics findings from the
  command-mocking adoption, with measurements and upstream recommendations.

## Decision records

- [ADR 0001: Colourgram domain boundary](
  adrs/adr-0001-colourgram-domain-boundary.md)
  - Accepted boundary decision for colourgram domain ownership.
- [ADR 0002: V1 port surface](adrs/adr-0002-v1-port-surface.md) - Accepted v1
  port surface and integration boundary.
- [ADR 0003: Hexagonal architecture enforcement](
  adrs/adr-0003-hexagonal-architecture-enforcement.md)
  - Architecture enforcement policy for the Python package.
- [ADR 0004: Two-tier Python linting](adrs/adr-0004-two-tier-python-linting.md)
  - Historical two-tier decision with dated addenda for the current four-tier
    Python lint architecture and Skylos gate.
- [ADR 0005: Hecate architecture enforcement](
  adrs/adr-0005-hecate-architecture-enforcement.md)
  - Hecate-based enforcement decision for architecture boundaries.
- [ADR 0006: V1 local-only model and privacy policy](
  adrs/adr-0006-v1-local-only-model-and-privacy-policy.md)
  - Accepted local-only model and privacy decision.
- [ADR 0007: V1 BeatCue JSON schema](adrs/adr-0007-v1-beatcue-json-schema.md) -
  Accepted v1 BeatCue JSON schema decision.
- [ADR 0008: V1 object tracking boundary](
  adrs/adr-0008-v1-object-tracking-boundary.md)
  - Accepted object tracking ownership and extension boundary.
- [ADR 0009: Dependency extras and Python 3.14 markers](
  adrs/adr-0009-dependency-extras-and-python-314-markers.md)
  - Accepted dependency-extra layout, headless media stack, and temporary
    Python 3.14 markers for optional packages.
- [ADR 0010: `main` owns coverage publication](
  adrs/adr-0010-main-owns-coverage-publication.md)
  - Accepted split between the pull-request coverage ratchet and the
    CodeScene publisher on `main`.
- [ADR 0011: Walking-skeleton subprocess boundary and media-tools test tier](
  adrs/adr-0011-walking-skeleton-subprocess-boundary-and-media-tools-tier.md)
  - Accepted process boundary, proof-only frame sampler, and media-tools test
    tier for the real-I/O walking skeleton.

## Plans

- [Roadmap](roadmap.md) - Current delivery sequence and task breakdown.
- [Execution plans](execplans/) - Branch-level implementation plans for
  non-trivial workstreams.
  - [Record v1 schema decision for BeatCue JSON](execplans/1-1-1-record-v1-schema-decision-for-beat-cue-json.md)
    - Plan for the v1 JSON schema decision record.
  - [Record v1 object tracking boundary](execplans/1-1-2-record-v1-object-tracking-boundary.md)
    - Plan for the object tracking boundary decision record.
  - [Record local-only policy for v1](execplans/1-1-3-record-local-only-policy-for-v1.md)
    - Plan for the local-only model and privacy decision.
  - [Create package skeleton](execplans/1-2-1-create-package-skeleton.md) -
    Plan for the initial package skeleton.
  - [Wire required development dependencies](execplans/1-2-3-wire-required-development-dependencies.md)
    - Plan for wiring dependency extras, dev tooling, and Hecate import-name
      coverage.
  - [Adopt Hecate](execplans/adopt-hecate.md) - Plan for adopting Hecate
    architecture enforcement.
  - [Import hex architecture enforcement](execplans/import-hex-architecture-enforcement.md)
    - Plan for importing hexagonal architecture enforcement guidance.
  - [Resolve BeatCue Logisphere design stage review](execplans/resolve-beatcue-logisphere-design-stage-review.md)
    - Plan for resolving design-stage review findings.
  - [Implement the real-I/O walking skeleton](execplans/1-3-1-real-io-walking-skeleton.md)
    - Plan for probing, sampling, and writing one WebVTT cue through the
      hexagonal boundaries.
