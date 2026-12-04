#!/usr/bin/env python3
"""A stand-in for `pi --mode rpc`, for tests (SHOGGOTH_PI=<this file>). It speaks just enough of Pi's JSON lines to answer a prompt.

A prompt that mentions b.txt asks first, the way Shoggoth's approval gate does (a select with Allow / Always allow echo / Don't allow),
and on Allow writes "hello" into b.txt in its working folder. Any other prompt gets the answer "hi from the fake model".
"""
import json
import os
import sys
import threading

lock = threading.Lock()
history = []
answers = {}
cond = threading.Condition()
n = [0]


def emit(rec):
    with lock:
        sys.stdout.write(json.dumps(rec) + "\n")
        sys.stdout.flush()


def say(text):
    for word in text.split(" "):
        emit({"type": "message_update", "assistantMessageEvent": {"type": "text_delta", "delta": word + " "}})
    msg = {"role": "assistant", "content": [{"type": "text", "text": text}]}
    history.append(msg)
    emit({"type": "message_end", "message": msg})


def turn(message):
    history.append({"role": "user", "content": message})
    emit({"type": "agent_start"})
    if "b.txt" in message:
        n[0] += 1
        qid = "q%d-%d" % (os.getpid(), n[0])
        title = json.dumps({"tool": "bash", "what": "echo hello > b.txt", "outside": False, "folder": os.getcwd(), "key": "echo", "risks": []})
        emit({"type": "tool_execution_start", "toolName": "bash", "args": {"command": "echo hello > b.txt"}})
        emit({"type": "extension_ui_request", "id": qid, "method": "select", "title": title,
              "options": ["Allow", "Always allow echo", "Don't allow"]})
        with cond:
            while qid not in answers:
                cond.wait()
        value = str(answers.pop(qid).get("value", ""))
        if value == "Allow" or value.startswith("Always allow"):
            with open("b.txt", "w") as f:
                f.write("hello\n")
            emit({"type": "tool_execution_end", "toolName": "bash", "result": {}})
            say("I wrote b.txt.\nSTATUS: DONE")
        else:
            say("You did not allow it, so I left b.txt alone.")
    else:
        say("hi from the fake model")
    emit({"type": "agent_settled"})


for raw in sys.stdin:
    try:
        cmd = json.loads(raw)
    except ValueError:
        continue
    kind = cmd.get("type")
    if kind == "get_messages":
        emit({"type": "response", "id": cmd.get("id"), "success": True, "data": {"messages": list(history)}})
    elif kind == "get_state":
        emit({"type": "response", "id": cmd.get("id"), "success": True, "data": {}})
    elif kind == "prompt":
        threading.Thread(target=turn, args=(str(cmd.get("message", "")),), daemon=True).start()
    elif kind == "extension_ui_response":
        with cond:
            answers[cmd.get("id")] = cmd
            cond.notify_all()
    elif kind == "abort":
        emit({"type": "agent_settled"})
