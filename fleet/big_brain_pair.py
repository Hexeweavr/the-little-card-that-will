#!/usr/bin/env python3
"""Big Brain + Fast Hands over one AMD Lemonade Server endpoint.

Pairs a larger reasoning/planning model (e.g., 12B Gemma 4 Fable5 on RDNA 4)
with a fast speculative coder (e.g., E4B+MTP on RDNA 2) behind Lemonade :13305:
  - --mode logstats: Architect plan -> Fast Hands patch -> unittest gate -> Diff review
  - --mode humaneval-rescue: Escalate solo fast-coder HumanEval failures to Big Brain
    planning + Fast Hands implementation, executed with eval/code_eval.py's sandbox.

Standard library only. Apache-2.0.
"""

import argparse
import difflib
import importlib.util
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
FENCE_RE = re.compile(r"```(?:python|py)?[ \t]*\n(.*?)(?:```|$)", re.S)


def extract_python_block(text):
    blocks = FENCE_RE.findall(text or "")
    if blocks:
        return max(blocks, key=len).rstrip() + "\n"
    return (text or "").strip() + "\n"


def number_lines(text):
    return "\n".join(f"{i:2d}: {ln}" for i, ln in enumerate(text.splitlines(), 1))


def chat_completion(
    base_url,
    key,
    model,
    system,
    user,
    max_tokens,
    timeout,
    thinking,
    temperature=0.0,
    top_p=None,
    top_k=None,
    repeat_penalty=None,
):
    payload = {
        "model": model,
        "temperature": temperature,
        "max_tokens": max_tokens,
        "chat_template_kwargs": {"enable_thinking": thinking},
        "messages": [
            {"role": "system", "content": system},
            {"role": "user", "content": user},
        ],
    }
    if top_p is not None:
        payload["top_p"] = top_p
    if top_k is not None:
        payload["top_k"] = top_k
    if repeat_penalty is not None:
        payload["repeat_penalty"] = repeat_penalty

    req = urllib.request.Request(
        base_url.rstrip("/") + "/chat/completions",
        data=json.dumps(payload).encode("utf-8"),
        headers={
            "Content-Type": "application/json",
            "Authorization": "Bearer " + key,
        },
    )
    t0 = time.monotonic()
    last_err = None
    data = None
    for attempt in range(3):
        try:
            with urllib.request.urlopen(req, timeout=timeout) as r:
                data = json.load(r)
            break
        except (urllib.error.HTTPError, urllib.error.URLError, TimeoutError) as e:
            last_err = e
            time.sleep(1.5 * (attempt + 1))
    if data is None:
        raise RuntimeError(f"Lemonade request failed for model={model}: {last_err}")
    wall_s = round(time.monotonic() - t0, 3)

    ch = (data.get("choices") or [{}])[0]
    msg = ch.get("message") or {}
    content = (msg.get("content") or "").strip()
    reasoning = (msg.get("reasoning_content") or "").strip()
    timings = data.get("timings") or {}
    usage = data.get("usage") or {}

    truncated = False
    usable_text = content
    if not usable_text and reasoning:
        truncated = True
        usable_text = reasoning[-1500:].strip()

    meta = {
        "wall_s": wall_s,
        "finish_reason": ch.get("finish_reason"),
        "truncated": truncated,
        "completion_tokens": usage.get("completion_tokens") or timings.get("predicted_n"),
        "prompt_tokens": usage.get("prompt_tokens") or timings.get("prompt_n"),
        "gen_tok_s": timings.get("predicted_per_second"),
        "prompt_tok_s": timings.get("prompt_per_second"),
        "prompt_ms": timings.get("prompt_ms"),
        "draft_n": timings.get("draft_n"),
        "draft_n_accepted": timings.get("draft_n_accepted"),
    }
    return usable_text, content, reasoning, meta


def run_unittest(work_dir):
    p = subprocess.run(
        [sys.executable, "-m", "unittest", "-v"],
        cwd=str(work_dir),
        capture_output=True,
        text=True,
        timeout=30,
    )
    combined = ((p.stdout or "") + "\n" + (p.stderr or "")).strip()
    combined = combined.replace(str(work_dir), "<workdir>")
    return p.returncode, combined


def run_logstats_mode(args, key):
    task_dir = Path(args.task_dir)
    out_dir = Path(args.out)
    out_dir.mkdir(parents=True, exist_ok=True)

    big_kw = dict(temperature=0.2, top_p=0.95, top_k=64, repeat_penalty=1.08)

    with tempfile.TemporaryDirectory(prefix="pair_logstats_") as td:
        work = Path(td)
        for fn in ("TASK.md", "logstats.py", "test_logstats.py"):
            shutil.copy2(task_dir / fn, work / fn)

        orig_code = (work / "logstats.py").read_text(encoding="utf-8")
        task_md = (work / "TASK.md").read_text(encoding="utf-8")
        test_py = (work / "test_logstats.py").read_text(encoding="utf-8")

        base_rc, base_out = run_unittest(work)
        if base_rc == 0:
            raise RuntimeError("Expected baseline logstats unittest to fail, but it passed")

        # Stage 1: Big Brain Architect Plan (thinking ON, non-looping sampling)
        plan_sys = (
            "You are the Big Brain software architect. Keep internal thinking concise "
            "(under 200 words), then output a numbered Fix Plan naming every bug in "
            "the file, its exact root cause, and the exact fix invariant. "
            "Do NOT output the full rewritten file; leave implementation to Fast Hands. "
            "No tools are attached; do NOT emit <|tool_call> tags. Return plain text only."
        )
        plan_user = (
            f"Task:\n{task_md}\n\n"
            f"logstats.py (with line numbers):\n```python\n{number_lines(orig_code)}\n```\n\n"
            f"test_logstats.py:\n```python\n{test_py}```\n\n"
            f"Baseline unittest output:\n{base_out}\n"
        )
        plan_text, _, _, plan_meta = chat_completion(
            args.base_url, key, args.big_model, plan_sys, plan_user,
            args.big_max_tokens, args.timeout, thinking=True, **big_kw,
        )
        plan_meta["model"] = args.display_big_model

        # Stage 2: Fast Hands Initial Implementation
        fast_sys = (
            "You are Fast Hands, a high-speed Python coder. Follow the Architect's "
            "feedback strictly and output ONLY the complete patched logstats.py inside "
            "a single ```python code block with no commentary."
        )
        fast_user = (
            f"Current logstats.py:\n```python\n{orig_code}```\n\n"
            f"Architect Fix Plan:\n{plan_text}\n"
        )
        fast_text, _, _, fast_meta = chat_completion(
            args.base_url, key, args.fast_model, fast_sys, fast_user,
            args.fast_max_tokens, args.timeout, thinking=False, temperature=0.0,
        )
        fast_meta["model"] = args.display_fast_model
        current_code = extract_python_block(fast_text)
        (work / "logstats.py").write_text(current_code, encoding="utf-8")
        final_rc, final_out = run_unittest(work)
        rounds = [
            {
                "round": 1,
                "stage": "initial_patch",
                "fast_hands": fast_meta,
                "unittest_rc": final_rc,
                "unittest_out": final_out,
            }
        ]

        diff_text = "".join(difflib.unified_diff(
            orig_code.splitlines(keepends=True),
            current_code.splitlines(keepends=True),
            fromfile="a/logstats.py",
            tofile="b/logstats.py",
        ))

        # Stage 3 & 4: Closed-Loop Big Brain Diff Review -> Fast Hands Repair -> Re-Review
        rev_sys = (
            "You are the Big Brain code reviewer. Keep internal thinking concise (under 150 words). "
            "Inspect the unified diff, current code, test file, and unittest output for any "
            "remaining bugs, unintended changes, or missed edge cases. If unittest failed, "
            "trace the failing assertion step-by-step on the exact test input values before "
            "writing your bullets. Start your answer with 'VERDICT: APPROVE' (only if unittest "
            "passed and no defects remain) or 'VERDICT: REJECT' followed by 2-3 concise, "
            "concrete bullets. No tools are attached; do NOT emit <|tool_call> tags. Return plain text only."
        )
        review_cycles = []
        rev_text = ""
        rev_meta = {}
        for cyc in range(1, 4):
            rev_user = (
                f"Diff vs original:\n```diff\n{diff_text}```\n\n"
                f"Current logstats.py:\n```python\n{number_lines(current_code)}\n```\n\n"
                f"test_logstats.py:\n```python\n{test_py}```\n\n"
                f"unittest output (rc={final_rc}):\n{final_out}\n"
            )
            rev_text, _, _, rev_meta = chat_completion(
                args.base_url, key, args.big_model, rev_sys, rev_user,
                args.big_max_tokens, args.timeout, thinking=True, **big_kw,
            )
            rev_meta["model"] = args.display_big_model
            approved = (
                final_rc == 0
                and "APPROVE" in rev_text.upper()
                and "REJECT" not in rev_text.upper()
            )
            review_cycles.append(
                {
                    "cycle": cyc,
                    "unittest_rc": final_rc,
                    "approved": approved,
                    "review_meta": rev_meta,
                    "review": rev_text,
                }
            )
            if approved or cyc == 3:
                break

            repair_user = (
                f"Current logstats.py:\n```python\n{current_code}```\n\n"
                f"unittest failure (rc={final_rc}):\n{final_out}\n\n"
                f"Big Brain Reviewer Feedback:\n{rev_text}\n"
            )
            fast_text, _, _, fast_meta2 = chat_completion(
                args.base_url, key, args.fast_model, fast_sys, repair_user,
                args.fast_max_tokens, args.timeout, thinking=False, temperature=0.0,
            )
            fast_meta2["model"] = args.display_fast_model
            current_code = extract_python_block(fast_text)
            (work / "logstats.py").write_text(current_code, encoding="utf-8")
            final_rc, final_out = run_unittest(work)
            diff_text = "".join(difflib.unified_diff(
                orig_code.splitlines(keepends=True),
                current_code.splitlines(keepends=True),
                fromfile="a/logstats.py",
                tofile="b/logstats.py",
            ))
            rounds.append(
                {
                    "round": len(rounds) + 1,
                    "stage": f"review_repair_{cyc}",
                    "fast_hands": fast_meta2,
                    "unittest_rc": final_rc,
                    "unittest_out": final_out,
                }
            )

    result = {
        "mode": "logstats",
        "big_model": args.display_big_model,
        "fast_model": args.display_fast_model,
        "baseline_unittest_rc": base_rc,
        "baseline_unittest_out": base_out,
        "stage1_plan": {"meta": plan_meta, "plan": plan_text},
        "stage2_3_rounds": rounds,
        "review_cycles": review_cycles,
        "final_unittest_rc": final_rc,
        "final_unittest_out": final_out,
        "diff": diff_text,
        "stage4_review": {"meta": rev_meta, "review": rev_text},
    }
    out_file = out_dir / "logstats_pair_run.json"
    out_file.write_text(json.dumps(result, indent=2), encoding="utf-8")
    print(f"LOGSTATS_PAIR: baseline_rc={base_rc} final_rc={final_rc} rounds={len(rounds)}")
    print(f"STAGE1_PLAN_META: {json.dumps(plan_meta)}")
    print(f"STAGE2_FAST_META: {json.dumps(rounds[-1]['fast_hands'])}")
    print(f"STAGE4_REVIEW_META: {json.dumps(rev_meta)}")
    print(f"REVIEW:\n{rev_text}")
    print(f"WROTE: {out_file}")


def load_code_eval(code_eval_path):
    spec = importlib.util.spec_from_file_location("code_eval", str(code_eval_path))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def mean_or_none(vals):
    clean = [v for v in vals if isinstance(v, (int, float))]
    return round(sum(clean) / len(clean), 2) if clean else None


def run_humaneval_rescue_mode(args, key):
    if not args.baseline_jsonl:
        raise ValueError("--baseline-jsonl is required for --mode humaneval-rescue")
    code_eval = load_code_eval(Path(args.code_eval))
    tasks = code_eval.load()
    task_map = {t["task_id"]: t for t in tasks}

    unshare = shutil.which("unshare") is not None and subprocess.run(
        ["unshare", "-rn", "true"], capture_output=True
    ).returncode == 0
    if not unshare:
        print("WARNING: unshare -rn unavailable; running with rlimits only.", file=sys.stderr)

    baseline_rows = [
        json.loads(line)
        for line in Path(args.baseline_jsonl).read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]
    base_passed = 0
    failed_tasks = []
    for row in baseline_rows:
        t = task_map[row["task_id"]]
        ok, err = code_eval.run_tests(t, code_eval.extract(t, row.get("text", "")), unshare)
        if ok:
            base_passed += 1
        else:
            failed_tasks.append((t, err))

    print(
        f"BASELINE_RECHECK: {base_passed}/{len(baseline_rows)} PASS, "
        f"{len(failed_tasks)} FAIL (unshare={unshare})",
        flush=True,
    )

    out_dir = Path(args.out)
    out_dir.mkdir(parents=True, exist_ok=True)
    tasks_jsonl = out_dir / "humaneval_rescue_tasks.jsonl"
    summary_json = out_dir / "humaneval_rescue_summary.json"

    big_kw = dict(temperature=0.2, top_p=0.95, top_k=64, repeat_penalty=1.08)
    rescued_ids = []
    still_failed_ids = []
    records = []

    with tasks_jsonl.open("w", encoding="utf-8") as fh:
        for idx, (t, base_err) in enumerate(failed_tasks, 1):
            tid = t["task_id"]
            # Strictly NO test leakage: neither model sees t["test"].
            big_sys = (
                "You are a senior Python algorithm architect. Keep your internal thinking "
                "brief and focused (under 200 words). Output ONLY a concise 4-6 bullet "
                "algorithmic plan and edge-case checklist for the coder. Do not write full Python code. "
                "No tools are attached; do NOT emit <|tool_call> tags. Return plain text only."
            )
            big_user = (
                "Design the exact algorithm and edge-case checklist for this Python function:\n\n"
                + t["prompt"]
            )
            plan_text, _, _, big_meta = chat_completion(
                args.base_url, key, args.big_model, big_sys, big_user,
                args.big_max_tokens, args.timeout, thinking=True, **big_kw,
            )
            big_meta["model"] = args.display_big_model

            fast_user = (
                code_eval.ASK.format(prompt=t["prompt"])
                + "\n\nFollow this architect plan and edge-case checklist carefully:\n"
                + plan_text
            )
            fast_text, _, _, fast_meta = chat_completion(
                args.base_url, key, args.fast_model, code_eval.BARE, fast_user,
                args.fast_max_tokens, args.timeout, thinking=False, temperature=0.0,
            )
            fast_meta["model"] = args.display_fast_model
            fast_clean = re.sub(r"<think>.*?(</think>|$)", "", fast_text, flags=re.S)
            ok, err = code_eval.run_tests(t, code_eval.extract(t, fast_clean), unshare)

            if ok:
                rescued_ids.append(tid)
            else:
                still_failed_ids.append(tid)

            rec = {
                "task_id": tid,
                "baseline_err": base_err,
                "pass": ok,
                "err": "" if ok else err,
                "big_meta": big_meta,
                "fast_meta": fast_meta,
                "plan": plan_text,
                "fast_text": fast_clean,
            }
            records.append(rec)
            fh.write(json.dumps(rec) + "\n")
            fh.flush()
            print(
                f"[{idx}/{len(failed_tasks)}] {tid:<14} {'RESCUED' if ok else 'fail   '} "
                f"| rescued={len(rescued_ids)}/{idx} "
                f"| big={big_meta.get('gen_tok_s')} fast={fast_meta.get('gen_tok_s')}",
                flush=True,
            )

    draft_ns = [r["fast_meta"].get("draft_n") or 0 for r in records]
    draft_accs = [r["fast_meta"].get("draft_n_accepted") or 0 for r in records]
    tot_dn = sum(draft_ns)
    tot_da = sum(draft_accs)

    total_tasks = len(baseline_rows)
    combined_passed = base_passed + len(rescued_ids)
    summary = {
        "mode": "humaneval-rescue",
        "big_model": args.display_big_model,
        "fast_model": args.display_fast_model,
        "sandbox": "unshare -rn + rlimits" if unshare else "rlimits only (no unshare)",
        "solo_fast_total": total_tasks,
        "solo_fast_passed": base_passed,
        "solo_fast_pass_at_1": round(base_passed / max(1, total_tasks), 4),
        "escalated_tasks": len(failed_tasks),
        "rescued_passed": len(rescued_ids),
        "rescue_rate": round(len(rescued_ids) / max(1, len(failed_tasks)), 4),
        "combined_cascade_passed": combined_passed,
        "combined_cascade_pass_at_1": round(combined_passed / max(1, total_tasks), 4),
        "big_brain_stats": {
            "calls": len(records),
            "truncated_count": sum(1 for r in records if r["big_meta"].get("truncated")),
            "total_wall_s": round(sum(r["big_meta"]["wall_s"] for r in records), 2),
            "mean_gen_tok_s": mean_or_none([r["big_meta"].get("gen_tok_s") for r in records]),
            "mean_prompt_tok_s": mean_or_none([r["big_meta"].get("prompt_tok_s") for r in records]),
            "total_completion_tokens": sum((r["big_meta"].get("completion_tokens") or 0) for r in records),
        },
        "fast_hands_stats": {
            "calls": len(records),
            "total_wall_s": round(sum(r["fast_meta"]["wall_s"] for r in records), 2),
            "mean_gen_tok_s": mean_or_none([r["fast_meta"].get("gen_tok_s") for r in records]),
            "mean_prompt_tok_s": mean_or_none([r["fast_meta"].get("prompt_tok_s") for r in records]),
            "total_completion_tokens": sum((r["fast_meta"].get("completion_tokens") or 0) for r in records),
            "total_draft_n": tot_dn,
            "total_draft_accepted": tot_da,
            "mean_draft_acceptance": round(tot_da / tot_dn, 4) if tot_dn else None,
        },
        "rescued_task_ids": rescued_ids,
        "still_failed_task_ids": still_failed_ids,
    }
    summary_json.write_text(json.dumps(summary, indent=2), encoding="utf-8")
    print(json.dumps(summary, indent=2))
    print(f"WROTE: {summary_json}")


def main():
    ap = argparse.ArgumentParser(description="Big Brain + Fast Hands Lemonade cascade")
    ap.add_argument("--mode", required=True, choices=["logstats", "humaneval-rescue"])
    ap.add_argument(
        "--base-url",
        default=os.environ.get("LEMONADE_URL", "http://127.0.0.1:13305").rstrip("/") + "/api/v1",
    )
    ap.add_argument("--big-model", default="rdna4-host.gemma-4-12b-fable5")
    ap.add_argument("--fast-model", default="user.heretic-coder-v1-MTP")
    ap.add_argument("--display-big-model", default=None)
    ap.add_argument("--display-fast-model", default=None)
    ap.add_argument("--task-dir", default=str(ROOT / "demo/task_logstats"))
    ap.add_argument("--baseline-jsonl", default=None)
    ap.add_argument("--code-eval", default=str(ROOT / "eval/code_eval.py"))
    ap.add_argument("--out", default=str(ROOT / "results/local/big_brain_pair"))
    ap.add_argument("--big-max-tokens", type=int, default=2048)
    ap.add_argument("--fast-max-tokens", type=int, default=1024)
    ap.add_argument("--timeout", type=int, default=180)
    args = ap.parse_args()

    if not args.display_big_model:
        args.display_big_model = args.big_model
    if not args.display_fast_model:
        args.display_fast_model = args.fast_model

    key = os.environ.get("LEMONADE_API_KEY", "lemonade")
    if args.mode == "logstats":
        run_logstats_mode(args, key)
    else:
        run_humaneval_rescue_mode(args, key)


if __name__ == "__main__":
    main()
