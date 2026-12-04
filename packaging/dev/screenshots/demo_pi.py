#!/usr/bin/env python3
"""A stand-in for `pi --mode rpc`, for screenshots only (SHOGGOTH_PI=<this file>). It speaks Pi's JSON lines like
tests/fixtures/fake_pi.py, but plays a realistic session through Shoggoth's real chat page:

- A chat opens with its saved conversation: $SHOGGOTH_DEMO_DIR/histories/<chat id>.json (seed.py writes them).
- A prompt in a chat plays out a working session: it reads the code, runs the tests, edits the bug, then asks before it runs the
  tests again (Shoggoth's approval card). On Allow it runs them and answers.
- A job's round (prompts that start "Goal:" or "Round ") answers with that round's note; the job's own check, a real command in
  the sample folder, decides how the job is going.
"""
import json
import os
import sys
import threading
import time

DEMO = os.environ.get("SHOGGOTH_DEMO_DIR", "")
SID = os.path.basename(sys.argv[sys.argv.index("--session-dir") + 1].rstrip("/")) if "--session-dir" in sys.argv else ""
MODEL = sys.argv[sys.argv.index("--model") + 1] if "--model" in sys.argv else "Gemma-4-12B-it-MTP-GGUF"
lock = threading.Lock()
cond = threading.Condition()
answers = {}
n = [0]
try:
    with open(os.path.join(DEMO, "histories", SID + ".json")) as f:
        history = json.load(f)
except (OSError, ValueError):
    history = []


def emit(rec):
    with lock:
        sys.stdout.write(json.dumps(rec) + "\n")
        sys.stdout.flush()


def pause(s):
    time.sleep(s * float(os.environ.get("SHOGGOTH_DEMO_SPEED", "1")))


def assistant(content):
    msg = {"role": "assistant", "content": content}
    emit({"type": "message_start", "message": {"role": "assistant", "content": []}})
    for c in content:
        if c.get("type") == "text":
            for i in range(0, len(c["text"]), 24):
                emit({"type": "message_update", "assistantMessageEvent": {"type": "text_delta", "delta": c["text"][i:i + 24]}})
    history.append(msg)
    emit({"type": "message_end", "message": msg})


def tool(name, args, out="", details=None, ms=400, ask=None):
    n[0] += 1
    cid = "call_%d_%d" % (os.getpid(), n[0])
    history.append({"role": "assistant", "content": [{"type": "toolCall", "id": cid, "name": name, "arguments": args}]})
    emit({"type": "tool_execution_start", "toolCallId": cid, "toolName": name, "args": args})
    if ask:
        qid = "q%d-%d" % (os.getpid(), n[0])
        emit({"type": "extension_ui_request", "id": qid, "method": "select", "title": json.dumps(ask),
              "options": ["Allow", "Always allow %s" % ask.get("key", ""), "Don't allow"] if ask.get("key") else ["Allow", "Don't allow"]})
        with cond:
            while qid not in answers:
                cond.wait()
        value = str(answers.pop(qid).get("value", ""))
        if not (value == "Allow" or value.startswith("Always")):
            out = "The user did not allow this."
    pause(ms / 1000)
    res = {"content": [{"type": "text", "text": out}], "details": details or {}}
    history.append({"role": "toolResult", "toolCallId": cid, "toolName": name, "content": res["content"], "details": res["details"], "isError": False, "durationMs": ms})
    emit({"type": "tool_execution_end", "toolCallId": cid, "toolName": name, "result": res, "isError": False, "durationMs": ms})
    return out


def chat_turn(message):
    cwd = os.getcwd()
    assistant([{"type": "thinking", "thinking": "The user says the tests fail. Read the code and run the tests before changing anything."},
               {"type": "text", "text": "Let me look at the code and run the tests first."}])
    pause(0.6)
    tool("read", {"path": os.path.join(cwd, "receipts.py")}, open(os.path.join(cwd, "receipts.py")).read() if os.path.exists(os.path.join(cwd, "receipts.py")) else "")
    pause(0.4)
    tool("bash", {"command": "python3 -m unittest -q 2>&1 | tail -6"},
         "FAIL: test_subtotal_counts_quantities\nAssertionError: 5.5 != 8.0\nFAIL: test_total_adds_tax\nAssertionError: 5.94 != 8.64\n\nRan 4 tests\nFAILED (failures=2)", ms=900)
    pause(0.5)
    assistant([{"type": "thinking", "thinking": "subtotal() adds the prices but never multiplies by the quantity. total() is fine; it only gets a wrong subtotal."},
               {"type": "text", "text": "Both failures trace to one line: `subtotal()` adds the prices but ignores the quantity."}])
    pause(0.5)
    old, new = "    return sum(price for name, price, qty in items)", "    return sum(price * qty for name, price, qty in items)"
    tool("edit", {"path": os.path.join(cwd, "receipts.py"), "oldText": old, "newText": new}, "Edited receipts.py",
         {"diff": " def subtotal(items):\n     \"\"\"items is a list of (name, price, quantity).\"\"\"\n-" + old[1:] + "\n+" + new[1:] + "\n \n \n def total(items, tax_rate=0.08):\n     return round(subtotal(items) * (1 + tax_rate), 2)"})
    pause(0.4)
    out = tool("bash", {"command": "python3 -m unittest -v 2>&1 | tail -8"},
               "test_empty_receipt ... ok\ntest_single_item ... ok\ntest_subtotal_counts_quantities ... ok\ntest_total_adds_tax ... ok\n\nRan 4 tests in 0.001s\n\nOK",
               ms=1100, ask={"tool": "bash", "what": "python3 -m unittest -v 2>&1 | tail -8", "outside": False, "folder": cwd, "key": "python3", "risks": []})
    if "did not allow" in out:
        assistant([{"type": "text", "text": "You did not allow it, so I have not run the tests. The fix is in place; run `python3 -m unittest` when you are ready."}])
        return
    assistant([{"type": "text", "text": "Fixed. All 4 tests pass.\n\n| Test | Got | Expected | Why |\n|---|---|---|---|\n| `test_subtotal_counts_quantities` | 5.5 | 8.00 | `2.50 + 3.00`, quantities ignored |\n| `test_total_adds_tax` | 5.94 | 8.64 | the same bug, carried into the total |\n\n**The fix**, one line, at the source:\n\n```python\n# receipts.py\n-    return sum(price for name, price, qty in items)\n+    return sum(price * qty for name, price, qty in items)\n```\n\n`total()` was left as it was: its maths was right, it was only given a wrong subtotal."}])


ROUND_NOTES = ["Read the code and the failing tests, then multiplied price by quantity in subtotal().",
               "Passed the quantities through to total() as well.",
               "Made the tax round to the cent once, at the end.",
               "Fixed the last two tests: an empty receipt now totals 0.00.",
               "Tidied up and ran the whole suite once more."]


def job_turn(message):
    import re
    m = re.match(r"Round (\d+)", message)
    r = int(m.group(1)) if m else 1
    if "Sinhala" in message:                                   # the job that is still working when the pictures are taken
        pause(float(os.environ.get("SHOGGOTH_DEMO_SLOW", "120")))
    if os.path.exists("receipts.py"):                         # real changes, so a finished job has something to review
        if r == 1:
            src = open("receipts.py").read().replace("sum(price for name, price, qty in items)", "sum(price * qty for name, price, qty in items)")
            open("receipts.py", "w").write(src)
        if r == 3:
            open("CHANGELOG.md", "w").write("# Changes\n\n- subtotal() counts quantities.\n- Tax is rounded once, at the end.\n")
    assistant([{"type": "thinking", "thinking": "Look at what the check says and fix the next thing."},
               {"type": "text", "text": ROUND_NOTES[(r - 1) % len(ROUND_NOTES)]}])


def turn(message):
    history.append({"role": "user", "content": [{"type": "text", "text": message}]})
    emit({"type": "agent_start"})
    pause(0.3)
    try:
        if message.startswith("Goal:") or message.startswith("Round ") or "This is a fresh start" in message:
            job_turn(message)
        else:
            chat_turn(message)
    finally:
        emit({"type": "agent_settled"})


for raw in sys.stdin:
    try:
        cmd = json.loads(raw)
    except ValueError:
        continue
    kind, cid = cmd.get("type"), cmd.get("id")
    if kind == "get_messages":
        emit({"type": "response", "id": cid, "command": "get_messages", "success": True, "data": {"messages": list(history)}})
    elif kind == "get_state":
        emit({"type": "response", "id": cid, "command": "get_state", "success": True,
              "data": {"model": {"id": MODEL, "reasoning": True}, "thinkingLevel": "medium", "isStreaming": False}})
    elif kind == "get_session_stats":
        emit({"type": "response", "id": cid, "command": "get_session_stats", "success": True,
              "data": {"contextUsage": {"tokens": 9400 + 600 * len(history), "contextWindow": 131072, "percent": (9400 + 600 * len(history)) / 1310.72}}})
    elif kind == "prompt":
        threading.Thread(target=turn, args=(str(cmd.get("message", "")),), daemon=True).start()
    elif kind == "extension_ui_response":
        with cond:
            answers[cid] = cmd
            cond.notify_all()
    elif kind == "abort":
        emit({"type": "agent_settled"})
    elif cid:
        emit({"type": "response", "id": cid, "command": kind, "success": True, "data": {}})
