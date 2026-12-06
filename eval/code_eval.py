#!/usr/bin/env python3
"""HumanEval pass@1 against any OpenAI-compatible server, tests actually executed.

The dataset (MIT, openai/human-eval) is downloaded once into eval/data/ and not vendored.
Generated code runs in a child process with no NETWORK (unshare -rn when available), CPU,
memory, file-size and wall-clock limits, in its own process group that is killed after each test.
unshare -rn isolates the network only: the code can still read and write your files. It is
untrusted model output, so run this inside a container or a throwaway user.

usage:
  python3 eval/code_eval.py --model extra.heretic-coder-v1 --limit 164 --out results/code
Standard library only.
"""
import argparse
import gzip
import hashlib
import json
import os
import re
import resource
import shutil
import signal
import subprocess
import sys
import tempfile
import time
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DATA_URL = "https://github.com/openai/human-eval/raw/master/data/HumanEval.jsonl.gz"
DATA = ROOT / "eval/data/HumanEval.jsonl.gz"
DATA_SHA256 = "b796127e635a67f93fb35c04f4cb03cf06f38c8072ee7cee8833d7bee06979ef"  # 44877 bytes
BARE = "You are a helpful coding assistant."
ASK = ("Complete this Python function. Reply with the complete function, including the "
       "signature and any imports it needs, in a single ```python code block.\n\n{prompt}")
FENCE = re.compile(r"```(?:python|py)?[ \t]*\n(.*?)(?:```|$)", re.S)  # an unclosed fence runs to the end


def load():
    if DATA.exists() and hashlib.sha256(DATA.read_bytes()).hexdigest() != DATA_SHA256:
        DATA.unlink()                                  # a cached copy that does not match is re-fetched
    if not DATA.exists():
        DATA.parent.mkdir(parents=True, exist_ok=True)
        tmp = DATA.with_suffix(".partial")
        with urllib.request.urlopen(DATA_URL, timeout=60) as r:
            tmp.write_bytes(r.read())
        got = hashlib.sha256(tmp.read_bytes()).hexdigest()
        if got != DATA_SHA256:
            tmp.unlink()
            sys.exit(f"HumanEval download sha256 {got} != expected {DATA_SHA256}; refusing to use it")
        tmp.rename(DATA)
    with gzip.open(DATA, "rt", encoding="utf-8") as fh:
        return [json.loads(line) for line in fh if line.strip()]


def chat(base, model, system, user, max_tokens, timeout, thinking=False):
    body = json.dumps({"model": model, "temperature": 0.0, "max_tokens": max_tokens,
                       "chat_template_kwargs": {"enable_thinking": thinking},
                       "messages": [{"role": "system", "content": system},
                                    {"role": "user", "content": user}]}).encode()
    req = urllib.request.Request(base.rstrip("/") + "/chat/completions", body,
                                 {"Content-Type": "application/json", "Authorization": "Bearer " + os.environ.get("LEMONADE_API_KEY", "lemonade")})
    t0 = time.time()
    with urllib.request.urlopen(req, timeout=timeout) as r:
        d = json.load(r)
    text = d["choices"][0]["message"].get("content") or ""
    text = re.sub(r"<think>.*?(</think>|$)", "", text, flags=re.S)
    return text, time.time() - t0, (d.get("usage") or {}).get("completion_tokens")


def extract(task, text):
    defines = re.compile(rf"\bdef\s+{re.escape(task['entry_point'])}\s*\(")
    blocks = FENCE.findall(text)
    match = [b for b in blocks if defines.search(b)]
    code = match[0] if match else (max(blocks, key=len) if blocks else text)
    if not blocks:                      # unfenced reply: drop any prose before the code starts
        m = re.search(rf"^(?:import |from |def {re.escape(task['entry_point'])}\s*\()", code, re.M)
        if m:
            code = code[m.start():]
    if defines.search(code):
        # Keep the prompt's imports and helpers in front; a redefinition later wins.
        return task["prompt"] + "\n    pass\n\n" + code
    return task["prompt"] + code


def limits():
    resource.setrlimit(resource.RLIMIT_CPU, (10, 10))
    resource.setrlimit(resource.RLIMIT_AS, (1 << 30, 1 << 30))
    resource.setrlimit(resource.RLIMIT_FSIZE, (1 << 20, 1 << 20))


def run_tests(task, program, unshare):
    src = f"{program}\n\n{task['test']}\n\ncheck({task['entry_point']})\n"
    with tempfile.TemporaryDirectory(prefix="heval_") as td:
        f = Path(td) / "t.py"
        f.write_text(src, encoding="utf-8")
        cmd = [sys.executable, "-I", str(f)]
        if unshare:
            cmd = ["unshare", "-rn"] + cmd
        p = subprocess.Popen(cmd, cwd=td, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
                             preexec_fn=limits, start_new_session=True)
        try:
            _, err = p.communicate(timeout=15)
            return p.returncode == 0, (err or "")[-300:]
        except subprocess.TimeoutExpired:
            return False, "timeout"
        finally:
            try:
                os.killpg(p.pid, signal.SIGKILL)   # the whole group, every time: no forked leftovers
            except ProcessLookupError:
                pass
            p.communicate()


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--base-url", default=os.environ.get("LEMONADE_URL", "http://127.0.0.1:13305").rstrip("/") + "/api/v1")
    ap.add_argument("--model", required=True)
    ap.add_argument("--system", default=None, help="system prompt file (default: bare)")
    ap.add_argument("--limit", type=int, default=164)
    ap.add_argument("--max-tokens", type=int, default=1024)
    ap.add_argument("--timeout", type=int, default=300)
    ap.add_argument("--out", default="results/code")
    ap.add_argument("--thinking", action="store_true", help="let the model reason first (slower)")
    a = ap.parse_args()

    system = Path(a.system).read_text(encoding="utf-8").strip() if a.system else BARE
    tag = Path(a.system).stem if a.system else "bare"
    unshare = shutil.which("unshare") is not None and subprocess.run(
        ["unshare", "-rn", "true"], capture_output=True).returncode == 0
    if not unshare:
        print("WARNING: unshare -rn is not available here; generated code will run WITH network access.",
              file=sys.stderr)
    tasks = load()[: a.limit]
    out = Path(a.out); out.mkdir(parents=True, exist_ok=True)
    passed, secs, toks = 0, 0.0, 0
    with (out / f"humaneval_{tag}.jsonl").open("w", encoding="utf-8") as fh:
        for n, t in enumerate(tasks, 1):
            try:
                text, s, ntok = chat(a.base_url, a.model, system, ASK.format(prompt=t["prompt"]), a.max_tokens, a.timeout, a.thinking)
                ok, err = run_tests(t, extract(t, text), unshare)
            except Exception as e:
                text, s, ntok, ok, err = "", 0.0, 0, False, repr(e)
            passed += ok; secs += s; toks += ntok or 0
            fh.write(json.dumps({"task_id": t["task_id"], "pass": ok, "secs": round(s, 2),
                                 "completion_tokens": ntok, "err": err if not ok else "", "text": text}) + "\n")
            print(f"{t['task_id']:<14} {'PASS' if ok else 'fail'}  running pass@1 {passed}/{n}", flush=True)
    summary = {"model": a.model, "system": tag, "tasks": len(tasks), "passed": passed,
               "pass_at_1": round(passed / max(1, len(tasks)), 4), "decoding": "greedy, temperature 0", "thinking": a.thinking,
               "sandbox": "unshare -rn + rlimits" if unshare else "rlimits only (no unshare)",
               "total_gen_secs": round(secs, 1), "completion_tokens": toks}
    (out / f"humaneval_{tag}_summary.json").write_text(json.dumps(summary, indent=2))
    print(json.dumps(summary, indent=2))


if __name__ == "__main__":
    main()
