---
name: ralph-agent-loop
description: Operate the Ralph autonomous agent loop repo (snarktank/ralph). Run ralph.sh with Amp or Claude, manage prd.json or progress.txt, edit prompt.md or CLAUDE.md, and run/build the flowchart app. Use when a user asks about Ralph, the agent loop, PRD-driven automation, ralph.sh, or the Ralph flowchart.
---

# Ralph Agent Loop

## Overview

Operate and customize a local Ralph repo to execute a PRD-driven agent loop. Prefer repo docs for canonical commands and conventions.

## Workflow

1. Locate the repo and read `AGENTS.md` and `README.md` for authoritative commands and expectations.
2. Prepare the PRD in `prd.json` (start from `prd.json.example`). Keep stories small and independently completable.
3. Choose the tool and run the loop.
4. Review changes and iterate on the PRD or prompts.
5. Update `AGENTS.md` with new patterns discovered during iterations.

## Run The Loop

- Use Amp by default: `./ralph.sh [max_iterations]`.
- Use Claude Code when requested: `./ralph.sh --tool claude [max_iterations]`.
- If `max_iterations` is not specified, ask or pick a small safe default (3 to 5).

## Customize Behavior

- Edit `prompt.md` to change Amp behavior.
- Edit `CLAUDE.md` to change Claude Code behavior.
- Prefer small, targeted edits and re-run a short iteration to validate.

## Flowchart

- Run the flowchart dev server from `flowchart/` using the repo instructions.
- Build the flowchart from `flowchart/` using the repo instructions.

## Output Expectations

- Summarize what changed (PRD edits, prompt edits, code changes).
- Provide the exact command to run next.
- Call out any risks or follow-ups needed before the next iteration.
