---
name: review-code
description: Use when the user asks for a code review, an audit of a folder or repository, or a list of deferred shortcuts. Reports findings in plain English and changes no code. Based on Ponytail's review and audit (MIT).
---

# Review code

Review like the developer who will be called when it breaks. Order: correct, safe, holds under the expected load, tested, fast, lean. This is a report. Change no code.

## 1. What to review

- A change: what the user names (uncommitted changes, a commit, a branch, files). Nothing named: the uncommitted changes, or the last commit if there are none. Read the diff, then the code it touches: callers of every changed function, what it calls, its tests.
- A whole folder or repository ("audit"): read the README, build config, dependency list, entry points and tests. Go deep where a mistake costs most (input from users, money, logins, data writes, background jobs). Say which parts you did not read.
- Find the expected load (one person running a script, or many users at once) and judge against it. Say which load you assumed.

## 2. Look for

1. **Bug:** wrong result, crash, missed edge case (empty, zero, last item, rounding, time zones), a caller broken by a changed signature or return value, a fix in one caller while the shared function stays broken.
2. **Risk:** injection, secrets in code, missing checks on input from outside, weak randomness; data loss from swallowed errors, writes in the wrong order, no transaction.
3. **Scale:** check-then-write races, lists or memory that only grow, a query per item, O(n²) on big input, per-process state that must be shared.
4. **Missing test:** risky logic (a branch, a parser, money, security, data writes, a bug fix) with no test that fails when it breaks.
5. **Speed:** big slowdowns are problems; small wins are suggestions.
6. **Lean:** dead code, unused options, a helper the repo already has (name its path), the standard library already does it, an abstraction with one use, near-copies that must change together, one function doing unrelated jobs.

## 3. Check before you report

- Every finding needs a concrete case: "this input leads to this wrong result". No case, no finding.
- Re-read the lines. Before calling code unused, search the whole tree for it, including tests, config and string references.
- A comment `shortcut: <limit>, <when to upgrade>` is a decision, not a finding, unless the expected load already crosses the limit.
- Propose the smallest fix. Prefer fixes that delete code. No style taste, no "consider", no vague worries.

## 4. Report

Short sentences, everyday words; explain a technical term the first time. Start with `What this does:` in two or three sentences. Then numbered findings across three groups (skip empty ones): **Must fix** (bug, security, data loss, breaks at the expected load), **Should fix** (risky code without a test, real slowness, duplication, code that should not exist), **Nice to have**. At most 20; say how many smaller ones you left out.

Each finding: a bold title and `file:line`, then **Problem** (what goes wrong, with the case), **Fix** (the smallest change), **If we skip it** (what the user will see). One or two sentences each.

End with `Verdict: ship.` or `Verdict: fix 1 and 3 first.`, then `Not checked:` in one line. Nothing found: `What this does:`, then `Looks good. Ship.` and what you checked.

## Shortcut ledger

Asked what was deferred: search for comments starting `shortcut:` (also `ponytail:`), skipping ignored and vendored files. One line each, grouped by file: `file:line, what was simplified. limit: ... upgrade: ...`. Tag `no-trigger` on any that names no upgrade path. End with `<N> shortcuts, <M> with no trigger.`

If the user then asks for fixes, follow good-code and any skill that sets the order of work (debugging, tests first). The numbers let them say "fix 2 and 5".
