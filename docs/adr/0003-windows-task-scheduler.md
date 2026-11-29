# ADR 0003: Windows Task Scheduler for orchestration

Status: accepted (2026-11-24)

## Context
The batch must read local files, render video and talk to a phone-facing panel. It calls `claude -p` as an author, which depends on the local Claude Code login.

## Decision
Two scheduled tasks registered by `scripts/register-tasks.ps1`: `BSCode Studio Batch` (daily 02:00, wake to run, run after a missed start) and `BSCode Studio Panel` (at logon, runs `serve`: panel, serial job queue and publisher loop in one process). Both run as the current user with no stored password.

## Alternatives
- **Cloud-scheduled Claude Code or CI cron.** Cannot see local media, renders or the panel, and cannot reach the phone over the tailnet.
- **A long-running service manager.** More setup for a single-user tool.

## Consequences
- No extra infrastructure and no cost.
- The laptop must be on (or wake) for the batch; `StartWhenAvailable` covers missed runs.
- Windows-first: the scripts are PowerShell. CI runs on Ubuntu, so the scripts are only parse-checked, not exercised there.
