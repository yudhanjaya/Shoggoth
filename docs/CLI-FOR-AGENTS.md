---
name: shoggoth
description: Hand coding or writing work to the local models in a running Shoggoth through its `shoggoth` command line, and follow, approve and apply it. Use when the user asks to run something on a local model, through Shoggoth, or to start, watch or manage a Shoggoth job.
---

# Drive Shoggoth from another agent

This document is for agents, such as Claude Code, that can run shell commands. The `shoggoth` command controls the Shoggoth instance that runs on this computer. The work runs on local models.

To use this document as a Claude Code skill, copy this file to `~/.claude/skills/shoggoth/SKILL.md`.

Always pass `--json` and read the result. Human output can change. The JSON keys in this document are stable.

## Exit codes

| Code | Meaning | Action |
| --- | --- | --- |
| 0 | Done | Read the result. |
| 1 | Failed | Read `error`. |
| 2 | Invalid command | Correct the command. |
| 3 | Waiting for an answer, or a job is paused for the user | See [Questions](#questions). |
| 4 | Shoggoth is not running | Ask the user to start Shoggoth, or run `shoggoth start --no-window`. |

With `--json`, every error is `{"ok": false, "error": "...", "code": N, "running": bool}`.

## Inspect status

```bash
shoggoth status --json     # {running, version, port, engine{installed,running,version,backend}, model{loaded,ctx,loading}, jobs[], waiting_for_you}
shoggoth models --json     # {models: [{id, title, engine, loaded, ctx, tools, vision, reasoning}], loaded, loading}
shoggoth tasks --json      # {chats: [{id, title, folder, mode, model, state, running, need, doing, jobs: [job...]}]}
```

A model that is not loaded loads at first use. Loading can take time. To load a model now, run `shoggoth models load ID`.

## Ask a quick question in a chat

```bash
shoggoth chat "Summarise what src/ does" --folder /path/to/project --json
# {chat, state: "done"|"asking"|"error", reply, question, error}
shoggoth chat "And the tests?" --chat CHAT_ID --json        # continue the same chat
```

If you do not pass `--folder`, the chat works in the home folder. Use `--mode ask|edits|auto|plan` to set the approval mode. The default is `ask`.

- Use `plan` for read-only review.
- Do not use `auto` unless the user asked for it.
- Use `-` as the message to read it from standard input.

## Run real work as a job

A job runs in rounds until its check passes or it reaches its limits. Prefer a command check. Shoggoth runs the command after every round.

### Start a job

```bash
shoggoth job start "Make the failing tests in tests/test_parser.py pass" \
  --folder /path/to/project --check "python3 -m pytest -q tests/test_parser.py" \
  --rounds 8 --time 1h --allow "python3 -m pytest" --json
# {id, chat, state, round, rounds_max, seconds_max, check, check_kind, in_place, origin, ...}
```

- By default, the job works on a copy of the folder. The original folder stays unchanged until you apply changes. Use `--in-place` only if the user asked for it.
- `--allow KEY` permits a command, such as `python3 -m pytest` or `npm test`, to run without asking. Shoggoth remembers this key for that folder, the same as **Always allow**.
- Before you add `--allow`, ask the user. Shoggoth refuses keys for commands that can do anything, such as `rm`, `curl`, or `sh`.
- `--review` pauses after each round for approval.
- A text check, such as `--check "the README explains every option"`, lets the model judge completion.

### Watch a job

```bash
shoggoth job watch JOB_ID --json      # one JSON line per change: {..., event: "update"}; last line is "end" or "waiting"
shoggoth job show JOB_ID --json       # {..., results: [{n, ok, metric, summary, note}], notes, origin, cwd}
```

`watch` exits 0 when the job is done, 1 when it stopped or failed (`stop_reason` gives the reason), and 3 when it needs an answer or is paused.

### Control a job

```bash
shoggoth job note JOB_ID "The parser lives in src/parse.py, not lib/"   # read now, or at the start of the next round
shoggoth job pause|resume|stop JOB_ID
shoggoth job fresh JOB_ID     # only when paused: clear job memory, keep files, add a note on what was tried
```

When two rounds in a row do not move the check closer, the job pauses with `wait_reason: "stuck"` and a `stuck_msg`. For a small model, `fresh` is often better than `resume`.

### Review and apply changes

1. List changed files.
2. Examine the diff for each file that you intend to apply.
3. Apply the reviewed changes.
4. If necessary, apply only selected files.

```bash
shoggoth job changes JOB_ID --json    # {mode: "copy"|"live"|"none", files: [{path, change: added|changed|deleted, added, removed, binary}]}
shoggoth job diff JOB_ID PATH --json  # {diff, truncated}
shoggoth job apply JOB_ID --json      # {applied: [...], skipped: [{path, reason}], remaining}
shoggoth job apply JOB_ID --only src/parse.py --only tests/test_parser.py
shoggoth job discard JOB_ID           # remove the copy
```

Read the diff before you apply it. If the user changed a file in the original folder after the job started, Shoggoth skips that file and does not overwrite it.

## Questions

The agent asks before it edits outside the job, runs a command, or reads outside its folder. A chat that asks returns `state: "asking"` and exit code 3. `job watch` returns `event: "waiting"` with `questions`.

```bash
shoggoth pending --json
# {pending: [{id, task, kind: chat|job, task_title, method, tool, what, outside, folder, key, risks, options}]}
shoggoth answer QUESTION_ID allow --json     # or: session, always (only when `key` is set), deny
shoggoth chat CHAT_ID --wait --json          # then read the rest of a chat reply
shoggoth job watch JOB_ID --json             # or keep watching the job
```

These questions are a safety control. Answer `allow` only for actions that the user request clearly covers. Read `what` and `risks` first. If you are not sure, ask the user or answer `deny`. Do not answer `always` unless the user asked for it.

## Use the models directly

```bash
shoggoth endpoint --json    # {url: "http://127.0.0.1:PORT/v1", key, enabled, running}
```

This is an OpenAI-compatible server (`/v1/chat/completions`, `/v1/models`) for local models. Use it for one-off completions that do not need files or tools.

## Limits

- The CLI controls only the Shoggoth instance on this computer, for the same user. It reads the key in the Shoggoth settings folder.
- When the CLI runs inside a Shoggoth agent, it can inspect status but it cannot answer questions, start work, change work, or load a model.
- You can shorten IDs to a unique prefix.
