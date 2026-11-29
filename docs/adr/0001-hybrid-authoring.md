# ADR 0001: Hybrid authoring (template library + pluggable author)

Status: accepted (2026-11-24)

## Context
Every video needs a script, a storyboard and animations. Quality and variety matter, but the pipeline must stay testable and cheap to run daily on one laptop.

## Decision
A library of Manim scene kinds is the backbone. A pluggable `Author` (Claude Code headless by default, Gemini as fallback, a deterministic `FakeAuthor` for tests) emits a storyboard validated against a Pydantic schema. Only when no template fits may the author emit a custom Manim scene; it is accepted only after a static AST guard (allowlisted imports) and a successful sandboxed render.

## Alternatives
- **A. Bespoke scene per video written by Claude Code.** Most variety, but non-deterministic, hard to test and heavy on quota.
- **B. Gemini fills a JSON storyboard for fixed templates.** Deterministic and fast, but every video looks alike and each new format is new code.

## Consequences
- The core (schema, scene kinds, renderer) is unit-testable without any LLM.
- Authors can be swapped or chained (`AUTHOR_ORDER`); Gemini is spent only when Claude fails.
- Custom scenes are guarded and sandboxed, but their source is still LLM-generated: the guard reduces risk, it is not a proof of safety.
- More moving parts than A or B alone.
