#!/usr/bin/env python3
"""Save coding-agent sessions on this Mac that the lab's Hindsight does not have.

Runs on the Mac (LaunchAgent, see hindsight-catchup-install.sh), every 15 minutes.
It covers every bank in ~/.hindsight/coding-agent.json that uses the top-level
server (jwst): autolab, cosmos, qnta, mahir. A path with its own server under
"paths" (Paradigm Prints) is left to that server's own job.

Why: the plugin saves live only when it can. Hindsight may be unreachable (Mac
off the tailnet), Codex runs no hook until it is approved in Codex, and the
OpenCode plugin never saves sessions run inside T3 Code (its prompt hook and
session-finished event never arrive there; `opencode run` in a terminal works).

- Claude Code and Codex: the session goes through the plugin's Stop hook for
  that agent, which keeps a cursor per session and skips what it saved.
- OpenCode: `opencode session export`, sent in the plugin's format under the
  plugin's document id (`conversation:<session id>`); a resend replaces it.

Reads the server and key from ~/.hindsight/coding-agent.json; holds no secret.
"""

import argparse
import json
import os
import re
import sqlite3
import subprocess
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

HOME = Path.home()
PLUGIN = HOME / ".hindsight" / "coding-agents" / "dist"
PLUGIN_CONFIG = HOME / ".hindsight" / "coding-agent.json"
STATE_FILE = HOME / ".hindsight" / "autolab-catchup.json"
OPENCODE_DB = HOME / ".local" / "share" / "opencode" / "opencode.db"
IDLE_SECONDS = 30 * 60  # touched in the last 30 minutes: may still be running

# From @vectorize-io/hindsight-coding-agents 0.9.1, so OpenCode sessions look like
# the ones the plugin saves itself.
RETAIN_CONTEXT = (
    "conversation between the user and you (the coding agent): user turns are the user's words "
    "and decisions, assistant turns are yours. When an assistant turn says something is fixed, "
    "passes or works, record it as the agent's claim (\"the agent reported X fixed\"), not as an "
    "established fact."
)
MEMORY_TAG_RE = re.compile(
    r"<(hook_prompt|task-notification|system-reminder|hindsight_memory|hindsight_memories|"
    r"hindsight_bank|relevant_memories|user_feedback|hindsight_pages|hindsight_page_refresh|"
    r"hindsight_knowledge|hindsight_knowledge_refresh)\b[\s\S]*?</\1>"
)
TARGET_KEYS = ["file_path", "path", "notebook_path", "command", "pattern", "query", "url", "name", "id"]


def log(msg):
    print(f"{time.strftime('%Y-%m-%dT%H:%M:%S')} {msg}", flush=True)


def under(path, root):
    return bool(path) and (path == root or path.startswith(root.rstrip("/") + "/"))


def lab_roots(cfg):
    """{root: bank} for mapped paths that use the top-level server."""
    paths = cfg.get("paths", {})
    roots = {}
    for root, bank in cfg.get("mapPathToBank", {}).items():
        own = [p for p, o in paths.items() if under(root, p) and (o.get("apiUrl") or o.get("disabled"))]
        if not own:
            roots[root] = bank
    return roots


def bank_for(cwd, roots):
    """The bank of the most specific root holding `cwd`, or None."""
    hits = [r for r in roots if under(cwd, r)]
    return roots[max(hits, key=len)] if hits else None


class Server:
    def __init__(self, url, token):
        self.url, self.token = url.rstrip("/"), token

    def call(self, method, path, body=None, timeout=60):
        """Status code; 0 when the server does not answer."""
        req = urllib.request.Request(
            self.url + path, method=method,
            data=json.dumps(body).encode() if body is not None else None,
            headers={"Authorization": f"Bearer {self.token}", "Content-Type": "application/json"},
        )
        try:
            with urllib.request.urlopen(req, timeout=timeout) as r:
                return r.status
        except urllib.error.HTTPError as e:
            return e.code
        except (urllib.error.URLError, TimeoutError, OSError):
            return 0

    def has_session(self, bank, sid):
        doc = urllib.parse.quote(f"conversation:{sid}", safe="")
        return self.call("GET", f"/v1/default/banks/{bank}/documents/{doc}") == 200


# ---- finding sessions ----------------------------------------------------------------------

def cursor_path(harness, sid):
    return Path(os.environ.get("TMPDIR", "/tmp")) / f"hindsight-{harness}" / f"{sid}.retain.json"


def cursor(harness, sid):
    try:
        return json.loads(cursor_path(harness, sid).read_text())
    except (OSError, json.JSONDecodeError):
        return None


def cursor_clean(harness, sid, bank):
    c = cursor(harness, sid)
    return bool(c) and c.get("bank") == bank and not c.get("dirty") and not c.get("pending")


def first_cwd(path):
    with open(path, encoding="utf-8", errors="replace") as f:
        for line in f:
            if '"cwd"' in line:
                try:
                    cwd = json.loads(line).get("cwd")
                except json.JSONDecodeError:
                    continue
                if cwd:
                    return cwd
    return None


def claude_sessions():
    for path in sorted((HOME / ".claude" / "projects").glob("*/*.jsonl")):
        cwd = first_cwd(path)
        if cwd:
            yield path.stem, path, cwd


def codex_sessions():
    for path in sorted((HOME / ".codex" / "sessions").glob("*/*/*/rollout-*.jsonl")):
        try:
            with open(path, encoding="utf-8", errors="replace") as f:
                meta = json.loads(f.readline()).get("payload", {})
        except (OSError, json.JSONDecodeError):
            continue
        if meta.get("id") and meta.get("cwd"):
            yield meta["id"], path, meta["cwd"]


def opencode_sessions():
    if not OPENCODE_DB.exists():
        return
    db = sqlite3.connect(f"file:{OPENCODE_DB}?mode=ro", uri=True)
    try:
        rows = db.execute("select id, directory, time_updated from session where parent_id is null").fetchall()
    finally:
        db.close()
    for sid, directory, updated in rows:
        if directory:
            yield sid, int(updated) / 1000, directory


# ---- saving --------------------------------------------------------------------------------

def hook_save(node, harness, hook, sid, path, cwd, bank):
    event = {"hook_event_name": "Stop", "session_id": sid, "transcript_path": str(path), "cwd": cwd}
    r = subprocess.run(
        [node, str(PLUGIN / hook)], input=json.dumps(event), text=True, capture_output=True,
        timeout=180, cwd=cwd if os.path.isdir(cwd) else str(HOME),
    )
    if r.returncode == 0 and cursor_clean(harness, sid, bank):
        return None
    return f"exit {r.returncode} {(r.stdout + r.stderr).strip()[-300:]}"


def iso(ms):
    return time.strftime("%Y-%m-%dT%H:%M:%S", time.gmtime(ms / 1000)) + f".{int(ms) % 1000:03d}Z"


def opencode_turns(export):
    """The plugin's renderMessage for OpenCode 2 messages, without its per-tool text rules."""
    turns = []
    for m in export.get("messages", []):
        role = m.get("type")
        if role not in ("user", "assistant"):
            continue
        created = (m.get("time") or {}).get("created")
        ts = {"timestamp": iso(created)} if created else {}
        texts = [m["text"]] if isinstance(m.get("text"), str) else []
        actions = []
        for c in m.get("content") or []:
            if not isinstance(c, dict):
                continue
            if c.get("type") == "text" and isinstance(c.get("text"), str):
                texts.append(c["text"])
            elif c.get("type") == "tool" and isinstance(c.get("name"), str):
                inp, target = (c.get("state") or {}).get("input"), ""
                if isinstance(inp, dict):
                    for k in TARGET_KEYS:
                        if isinstance(inp.get(k), str) and inp[k].strip():
                            target = inp[k].strip().split("\n")[0]
                            break
                elif isinstance(inp, str):
                    target = inp.strip().split("\n")[0]
                if len(target) > 100:
                    target = target[:100] + "…"
                actions.append({"role": "action", "content": f"{c['name']} {target}".strip(), **ts})
        joined = MEMORY_TAG_RE.sub("", "\n".join(texts)).strip()
        if joined:
            turns.append({"role": role, "content": joined, **ts})
        turns.extend(actions)
    return turns


def opencode_item(sid, turns):
    ref = f"conversation:{sid}"
    start = turns[0].get("timestamp") or time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
    lines = [{"role": "system", "content": f"REF-ID: {ref}", "timestamp": start}] + turns
    return {
        "content": "\n".join(json.dumps(t, ensure_ascii=False) for t in lines),
        "context": RETAIN_CONTEXT, "document_id": ref,
        "tags": ["source:chat", "harness:opencode2"], "strategy": "conversation",
        "observation_scopes": "shared", "timestamp": start,
        "metadata": {"source": "chat", "session_id": sid, "ref_id": ref, "harness": "opencode2"},
    }


def opencode_save(server, opencode, sid, bank):
    r = subprocess.run([opencode, "session", "export", sid], capture_output=True, text=True, timeout=180, cwd=str(HOME))
    if r.returncode != 0:
        return f"export failed: {r.stderr.strip()[-300:]}"
    turns = opencode_turns(json.loads(r.stdout))
    if not turns:
        return None
    code = server.call("POST", f"/v1/default/banks/{bank}/memories", {"items": [opencode_item(sid, turns)], "async": True})
    return None if 200 <= code < 300 else f"retain answered {code}"


# ---- main ----------------------------------------------------------------------------------

def main():
    p = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    p.add_argument("--node", default=os.environ.get("NODE", "node"))
    p.add_argument("--opencode", default=os.environ.get("OPENCODE", "opencode"))
    p.add_argument("--max", type=int, default=25, help="sessions saved per run, to spread the load")
    p.add_argument("--dry-run", action="store_true", help="say what would be saved, save nothing")
    a = p.parse_args()

    cfg = json.loads(PLUGIN_CONFIG.read_text())
    if not cfg.get("apiUrl") or not cfg.get("apiToken"):
        sys.exit(f"no top-level apiUrl/apiToken in {PLUGIN_CONFIG}")
    server = Server(cfg["apiUrl"], cfg["apiToken"])
    roots = lab_roots(cfg)
    state = json.loads(STATE_FILE.read_text()) if STATE_FILE.exists() else {}
    now = time.time()

    todo = []  # (key, mark, harness, sid, bank, save, no_cursor)
    for harness, hook, sessions in (
        ("claude-code", "claude-stop-hook.js", claude_sessions()),
        ("codex", "codex-stop-hook.js", codex_sessions()),
    ):
        for sid, path, cwd in sessions:
            bank = bank_for(cwd, roots)
            if not bank:
                continue
            st = path.stat()
            key, mark = f"{harness}:{sid}", {"size": st.st_size, "mtime": int(st.st_mtime)}
            if state.get(key) == mark or now - st.st_mtime < IDLE_SECONDS:
                continue
            if cursor_clean(harness, sid, bank) and st.st_mtime <= cursor_path(harness, sid).stat().st_mtime + 300:
                state[key] = mark  # saved live, nothing written since
                continue
            todo.append((key, mark, harness, sid, bank,
                         lambda h=harness, k=hook, s=sid, pa=path, cw=cwd, b=bank: hook_save(a.node, h, k, s, pa, cw, b),
                         cursor(harness, sid) is None))
    for sid, updated, directory in opencode_sessions():
        bank = bank_for(directory, roots)
        if not bank:
            continue
        key, mark = f"opencode:{sid}", {"updated": int(updated)}
        if state.get(key) == mark or now - updated < IDLE_SECONDS:
            continue
        if cursor_clean("opencode2", sid, bank) and updated <= cursor_path("opencode2", sid).stat().st_mtime + 300:
            state[key] = mark  # saved live by the plugin (terminal runs)
            continue
        todo.append((key, mark, "opencode", sid, bank,
                     lambda s=sid, b=bank: opencode_save(server, a.opencode, s, b), False))

    def save_state():
        if not a.dry_run:
            STATE_FILE.write_text(json.dumps(state, indent=1, sort_keys=True))

    if not todo:
        save_state()
        return
    if server.call("GET", "/health", timeout=10) != 200:
        log(f"Hindsight not reachable; {len(todo)} session(s) wait for next run")
        if a.dry_run:
            for _, _, harness, sid, bank, _, _ in todo:
                log(f"  {bank:8} {harness:12} {sid}")
        save_state()
        return

    done = 0
    for key, mark, harness, sid, bank, save, no_cursor in todo:
        if done >= a.max:
            log(f"{len(todo) - done} more wait for the next run (--max {a.max})")
            break
        if no_cursor and server.has_session(bank, sid):
            state[key] = mark
            continue
        done += 1
        if a.dry_run:
            log(f"{bank} {harness} {sid}: would save")
            continue
        err = save()
        if err is None:
            log(f"{bank} {harness} {sid}: saved")
            state[key] = mark
        else:
            log(f"{bank} {harness} {sid}: not saved yet ({err})")
    save_state()


if __name__ == "__main__":
    main()
