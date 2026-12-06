#!/usr/bin/env python3
"""Reproducible OpenAI tool-calling orchestrator over AMD Lemonade Server.

Uses a planner/orchestrator model (`--big-model`) through Lemonade's unified
`/api/v1/chat/completions` endpoint with `tools` enabled to delegate work to:
  1. `delegate_fast_coder`: fast speculative coder (`--fast-model`, e.g., E4B+MTP)
  2. `delegate_peer`: either a second Lemonade fleet model (`--peer-model`, e.g.,
     an edge 3B node or secondary endpoint) or an optional external CLI command
     (`--specialist-cmd`).

Standard library only. Apache-2.0.
"""

import argparse
import json
import os
import shlex
import subprocess
import time
import urllib.error
import urllib.request
from pathlib import Path

DEFAULT_PROMPT = (
    "Call BOTH tools now: "
    "(1) delegate_fast_coder with prompt 'Write a 1-line Python expression that reverses a string s. Output only the expression.'; "
    "(2) delegate_peer with prompt 'In one short sentence, why pair a larger local planner with a small speculative MTP coder?'. "
    "Then return a concise 2-sentence summary citing both results."
)

TOOLS = [
    {
        "type": "function",
        "function": {
            "name": "delegate_fast_coder",
            "description": "Delegate a fast coding subtask to the speculative MTP coder model served via Lemonade.",
            "parameters": {
                "type": "object",
                "properties": {"prompt": {"type": "string"}},
                "required": ["prompt"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "delegate_peer",
            "description": "Consult a peer model on Lemonade or an external specialist CLI for a concise answer or review.",
            "parameters": {
                "type": "object",
                "properties": {"prompt": {"type": "string"}},
                "required": ["prompt"],
            },
        },
    },
]


def post_chat(base_url, key, model, messages, tools=None, max_tokens=512, timeout=120, thinking=False):
    """Send one `/chat/completions` request with retry on transient server errors."""
    payload = {
        "model": model,
        "temperature": 0.2,
        "top_p": 0.95,
        "top_k": 64,
        "repeat_penalty": 1.08,
        "max_tokens": max_tokens,
        "chat_template_kwargs": {"enable_thinking": thinking},
        "messages": messages,
    }
    if tools:
        payload["tools"] = tools

    req = urllib.request.Request(
        base_url.rstrip("/") + "/chat/completions",
        data=json.dumps(payload).encode("utf-8"),
        headers={
            "Authorization": "Bearer " + key,
            "Content-Type": "application/json",
        },
    )
    t0 = time.monotonic()
    last_err = None
    data = None
    for attempt in range(3):
        try:
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                data = json.load(resp)
            break
        except (urllib.error.HTTPError, urllib.error.URLError, TimeoutError) as exc:
            last_err = exc
            time.sleep(1.0 * (attempt + 1))
    if data is None:
        raise RuntimeError(f"Lemonade request failed for model={model}: {last_err}")
    return data, round(time.monotonic() - t0, 3)


def extract_metrics(data, wall_s):
    """Extract throughput and draft acceptance metrics cleanly when reported."""
    tm = data.get("timings") or {}
    dn = tm.get("draft_n")
    da = tm.get("draft_n_accepted")
    acc = round(da / dn, 4) if dn else None
    return {
        "wall_s": wall_s,
        "gen_tok_s": tm.get("predicted_per_second"),
        "prompt_tok_s": tm.get("prompt_per_second"),
        "draft_n": dn,
        "draft_n_accepted": da,
        "draft_acceptance": acc,
    }


def exec_tool(name, args, cfg, key):
    """Execute one orchestrator tool call over Lemonade HTTP or an optional external CLI."""
    prompt = str(args.get("prompt") or "")
    if name == "delegate_fast_coder":
        data, wall = post_chat(
            cfg.base_url,
            key,
            cfg.fast_model,
            [
                {"role": "system", "content": "You are a concise, accurate coding model. Follow instructions strictly."},
                {"role": "user", "content": prompt},
            ],
            max_tokens=256,
            timeout=cfg.timeout,
            thinking=False,
        )
        msg = (data.get("choices") or [{}])[0].get("message") or {}
        return {
            "target": cfg.fast_model,
            "output": (msg.get("content") or "").strip(),
            **extract_metrics(data, wall),
        }

    if name == "delegate_peer":
        if cfg.specialist_cmd:
            t0 = time.monotonic()
            cmd = shlex.split(cfg.specialist_cmd) + [prompt]
            proc = subprocess.run(cmd, capture_output=True, text=True, timeout=cfg.timeout)
            return {
                "target": cmd[0],
                "rc": proc.returncode,
                "wall_s": round(time.monotonic() - t0, 3),
                "output": (proc.stdout or proc.stderr or "").strip(),
            }
        data, wall = post_chat(
            cfg.base_url,
            key,
            cfg.peer_model,
            [
                {"role": "system", "content": "Answer concisely and directly."},
                {"role": "user", "content": prompt},
            ],
            max_tokens=256,
            timeout=cfg.timeout,
            thinking=False,
        )
        msg = (data.get("choices") or [{}])[0].get("message") or {}
        return {
            "target": cfg.peer_model,
            "output": (msg.get("content") or "").strip(),
            **extract_metrics(data, wall),
        }

    return {"target": name, "wall_s": 0.0, "output": f"Unknown tool: {name}"}


def run_orchestrator(args):
    """Drive the multi-step OpenAI `tools` loop and return the structured trace."""
    key = os.environ.get("LEMONADE_API_KEY", "lemonade")
    messages = [
        {
            "role": "system",
            "content": (
                "You are the orchestrator running through AMD Lemonade Server. "
                "When asked to delegate tasks, issue tool calls first and then synthesize a concise answer."
            ),
        },
        {"role": "user", "content": args.prompt},
    ]

    steps = []
    final_reply = ""
    for step in range(1, args.max_steps + 1):
        allow_tools = step < args.max_steps
        data, wall = post_chat(
            args.base_url,
            key,
            args.big_model,
            messages,
            tools=(TOOLS if allow_tools else None),
            max_tokens=512,
            timeout=args.timeout,
            thinking=False,
        )
        ch = (data.get("choices") or [{}])[0]
        msg = ch.get("message") or {}
        tcs = msg.get("tool_calls") or []
        content = (msg.get("content") or "").strip()
        metrics = extract_metrics(data, wall)
        rec = {
            "step": step,
            "finish_reason": ch.get("finish_reason"),
            **metrics,
            "tool_calls": tcs,
            "content": content,
        }
        steps.append(rec)
        messages.append(msg)

        print(
            f"[step {step}] finish={rec['finish_reason']} wall={wall}s "
            f"tok/s={rec['gen_tok_s']} tool_calls={len(tcs)}",
            flush=True,
        )
        if not tcs:
            final_reply = content
            break

        tool_results = []
        for idx, tc in enumerate(tcs):
            fn_obj = tc.get("function") or {}
            fn = fn_obj.get("name") or ""
            raw_args = fn_obj.get("arguments") or "{}"
            try:
                parsed_args = json.loads(raw_args) if isinstance(raw_args, str) else (raw_args or {})
            except json.JSONDecodeError:
                parsed_args = {"prompt": str(raw_args)}
            res = exec_tool(fn, parsed_args, args, key)
            tool_results.append({"tool": fn, **res})
            print(
                f"  -> {fn} ({res.get('target')}) wall={res.get('wall_s')}s "
                f"tok/s={res.get('gen_tok_s')}: {res.get('output', '')[:100]}",
                flush=True,
            )
            messages.append(
                {
                    "role": "tool",
                    "tool_call_id": tc.get("id") or f"call_{step}_{idx}",
                    "content": json.dumps(res),
                }
            )
        rec["tool_results"] = tool_results

    if not final_reply and steps:
        final_reply = steps[-1].get("content", "")

    trace = {
        "base_url": args.base_url,
        "orchestrator_model": args.big_model,
        "fast_model": args.fast_model,
        "peer_model": args.peer_model,
        "specialist_cmd_set": bool(args.specialist_cmd),
        "steps": steps,
        "final_synthesis": final_reply,
    }
    print("\nFINAL SYNTHESIS:\n" + final_reply, flush=True)
    if args.out:
        out_p = Path(args.out)
        out_p.parent.mkdir(parents=True, exist_ok=True)
        out_p.write_text(json.dumps(trace, indent=2), encoding="utf-8")
        print(f"WROTE: {out_p}", flush=True)
    return trace


def main():
    ap = argparse.ArgumentParser(description="OpenAI tools orchestrator demo over AMD Lemonade Server")
    ap.add_argument(
        "--base-url",
        default=os.environ.get("LEMONADE_URL", "http://127.0.0.1:13305").rstrip("/") + "/api/v1",
    )
    ap.add_argument("--big-model", default="rdna4-host.gemma-4-12b-fable5")
    ap.add_argument("--fast-model", default="user.heretic-coder-v1-MTP")
    ap.add_argument("--peer-model", default="laptop.llama3.2:3b")
    ap.add_argument("--specialist-cmd", default=None, help="Optional CLI prefix to run instead of --peer-model")
    ap.add_argument("--prompt", default=DEFAULT_PROMPT)
    ap.add_argument("--max-steps", type=int, default=4)
    ap.add_argument("--timeout", type=int, default=120)
    ap.add_argument("--out", default=None, help="Optional path to save JSON execution trace")
    args = ap.parse_args()
    run_orchestrator(args)


if __name__ == "__main__":
    main()
