#!/usr/bin/env python3
"""
operator_io.py - non-blocking operator prompts for jobs that must keep a link serviced while they wait
(HFP: the call and the AT channel go on; AVRCP: button presses keep arriving).

A prompt is emitted as a JSON line {"m":"prompt","id":"p1","text":...,"choices":[...],"timeout":s}; the web server
writes the operator's answer to the job's stdin as {"prompt":"p1","answer":"yes"}; when the prompt is answered or
times out, {"m":"prompt_done","id":"p1","answer":...} is emitted (same format as the conformance runner).
With enabled=False nothing is asked and every answer is None (nobody at the bench).
"""
import json
import os
import select
import sys
import time


class Operator:
    def __init__(self, enabled, emit, stream=None):
        self.enabled = enabled
        self.emit = emit
        self.fd = (stream or sys.stdin).fileno() if enabled else None
        self.n = 0
        self.open = {}              # id -> {"choices", "deadline"}
        self.answers = {}           # id -> answer or None (timed out)
        self.log = []
        self._buf = b""
        self._eof = False

    def ask(self, text, choices, timeout=120):
        """Show a prompt; returns its id at once (None when no operator)."""
        if not self.enabled:
            return None
        self.n += 1
        pid = "p%d" % self.n
        self.open[pid] = {"choices": list(choices), "deadline": time.time() + timeout, "text": text}
        self.emit(m="prompt", id=pid, text=text, choices=list(choices), timeout=timeout)
        return pid

    def _finish(self, pid, answer):
        p = self.open.pop(pid, None)
        if p is None:
            return
        self.answers[pid] = answer
        self.log.append({"id": pid, "text": p["text"], "answer": answer})
        self.emit(m="prompt_done", id=pid, answer=answer)

    def poll(self):
        """Read any answers that arrived and expire prompts past their deadline. Never blocks."""
        if not self.open:
            return
        while not self._eof:
            try:
                r, _, _ = select.select([self.fd], [], [], 0)
            except (OSError, ValueError):
                self._eof = True
                break
            if not r:
                break
            try:
                chunk = os.read(self.fd, 4096)
            except OSError:
                chunk = b""
            if not chunk:
                self._eof = True                        # stdin closed: nobody can answer any more
                break
            self._buf += chunk
        while b"\n" in self._buf:
            line, self._buf = self._buf.split(b"\n", 1)
            try:
                msg = json.loads(line.decode("utf-8", "replace"))
            except ValueError:
                continue
            pid = msg.get("prompt") if isinstance(msg, dict) else None
            if pid in self.open:
                ans = msg.get("answer")
                self._finish(pid, ans if ans in self.open[pid]["choices"] else None)
        now = time.time()
        for pid in [p for p, v in self.open.items() if now >= v["deadline"] or self._eof]:
            self._finish(pid, None)

    def answered(self, pid):
        return pid is None or pid in self.answers

    def answer(self, pid):
        return self.answers.get(pid)

    def wait(self, pid, service=None, step=0.1):
        """Block until `pid` is answered or expires, calling service() (e.g. the AT-channel pump) meanwhile."""
        while pid is not None and pid in self.open:
            self.poll()
            if service:
                service()
            else:
                time.sleep(step)
        return self.answers.get(pid)

    def cancel_all(self):
        for pid in list(self.open):
            self._finish(pid, None)
