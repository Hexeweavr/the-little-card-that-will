#!/usr/bin/env python3
"""gem2lemon: register gem TOML model cards with AMD Lemonade Server.

A gem is one TOML file describing one model configuration (gguf, ctx, engine flags,
sampling, status). This tool validates gems read-only, then (with --apply) makes each
eligible gem a Lemonade model: a symlink in Lemonade's extra_models_dir (no copy, no
download) plus per-model options through Lemonade's own API. Every Lemonade client,
including Ollama-API apps, can then use it.

Dry run is the default. Nothing is written without --apply.

  python3 gem2lemon.py gems/                        # validate + show the plan
  python3 gem2lemon.py gems/ --apply                # register candidate/live gems
  python3 gem2lemon.py gems/ --apply --probe        # ...then load each one and check it answers
  python3 gem2lemon.py gems/ --include-drafts       # also consider status=draft

Env: LEMONADE_URL (default http://127.0.0.1:13305), LEMONADE_API_KEY.
Standard library only (Python 3.11+ for tomllib).
"""
import argparse
import json
import os
import re
import shlex
import sys
import tomllib
import urllib.error
import urllib.request
from pathlib import Path

VALID_STATUS = ("reference", "draft", "candidate", "live")
# Lemonade owns these: it sets the model path, port, host, context and alias itself.
OWNED = {"-m", "--model", "--port", "--host", "-c", "--ctx-size", "--alias", "-a"}
OWNED_WITH_VALUE = OWNED  # all of them take a value


class Gem:
    def __init__(self, path: Path, data: dict):
        self.path, self.raw = path, data
        g, m = data.get("gem", {}), data.get("model", {})
        self.tag = str(g.get("tag", "")).strip()
        self.status = str(g.get("status", "draft")).strip()
        self.description = str(g.get("description", ""))
        self.gguf = str(m.get("gguf", "")).strip()
        ctx = m.get("ctx", 0)
        self.ctx = ctx if isinstance(ctx, int) and not isinstance(ctx, bool) else -1

    def problems(self) -> list[str]:
        out = []
        if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._-]{0,63}", self.tag):
            out.append(f"[gem] tag {self.tag!r} must be 1-64 chars of [A-Za-z0-9._-]")
        if self.status not in VALID_STATUS:
            out.append(f"[gem] status {self.status!r} not one of {VALID_STATUS}")
        p = Path(self.gguf)
        if not self.gguf:
            out.append("[model] gguf is empty")
        elif not p.is_absolute():
            out.append(f"[model] gguf is not absolute: {self.gguf}")
        elif not p.exists():
            out.append(f"[model] gguf DOES NOT EXIST on this machine: {self.gguf}")
        elif not p.is_file():
            out.append(f"[model] gguf is not a regular file: {self.gguf}")
        elif p.stat().st_size == 0:
            out.append(f"[model] gguf is 0 bytes: {self.gguf}")
        if self.ctx <= 0:
            out.append(f"[model] ctx must be a positive integer: {self.raw.get('model', {}).get('ctx')!r}")
        try:
            _, draft, notes = build_args(self)
        except ValueError as e:
            out.append(f"[engine] {e}")
            return out
        if draft and (not Path(draft).is_absolute() or not Path(draft).is_file()):
            out.append(f"[engine] drafter DOES NOT EXIST on this machine: {draft}")
        elif draft and Path(draft).stat().st_size == 0:
            out.append(f"[engine] drafter is 0 bytes: {draft}")
        return out


def load_gems(root: Path) -> tuple[list[Gem], int]:
    if not root.exists():
        sys.exit(f"gem2lemon: {root} does not exist")
    files = [root] if root.is_file() else sorted(root.glob("*.toml"))
    gems, bad = [], 0
    for f in files:
        try:
            gems.append(Gem(f, tomllib.loads(f.read_text(encoding="utf-8"))))
        except (tomllib.TOMLDecodeError, OSError, UnicodeDecodeError) as e:
            bad += 1
            print(f"[{f.name}] INVALID: cannot parse ({e})")
    return gems, bad


DRAFT_FLAGS = ("--model-draft", "-md", "--spec-draft-model")


def _split_flag(tok: str) -> tuple[str, str | None]:
    """'--flag=value' or '-c=value' -> (flag, value); '--flag' -> ('--flag', None)."""
    if tok.startswith("-") and "=" in tok:
        k, v = tok.split("=", 1)
        return k, v
    return tok, None


def build_args(gem: Gem) -> tuple[list[str], str | None, list[str]]:
    """llama-server args for Lemonade's llamacpp_args, the drafter path if any, and notes."""
    notes, args = [], []
    eng, smp = gem.raw.get("engine", {}), gem.raw.get("sampling", {})
    if eng.get("flash_attn") is True:
        args += ["--flash-attn", "on"]          # modern llama.cpp wants a value
    elif eng.get("flash_attn") is False:
        args += ["--flash-attn", "off"]
    for key, flag in (("cache_type_k", "--cache-type-k"), ("cache_type_v", "--cache-type-v"),
                      ("chat_template_file", "--chat-template-file")):
        if eng.get(key):
            args += [flag, str(eng[key])]
    if "temperature" in smp:
        args += ["--temp", str(smp["temperature"])]
    if "top_p" in smp:
        args += ["--top-p", str(smp["top_p"])]
    raw_extra = eng.get("extra", "")
    try:
        extra = [str(x) for x in raw_extra] if isinstance(raw_extra, list) else shlex.split(str(raw_extra))
    except ValueError as e:
        raise ValueError(f"extra cannot be parsed: {e}")
    draft, spec_type = None, None
    i = 0
    while i < len(extra):
        flag, inline = _split_flag(extra[i])
        takes_value = flag in OWNED_WITH_VALUE or flag in DRAFT_FLAGS or flag == "--spec-type"
        value = inline
        if takes_value and inline is None:
            if i + 1 >= len(extra):
                raise ValueError(f"{flag} has no value")
            value = extra[i + 1]
        step = 2 if takes_value and inline is None else 1
        if flag in OWNED_WITH_VALUE:
            notes.append(f"dropped {flag} {value} (Lemonade sets it)")
        else:
            if flag in DRAFT_FLAGS:
                draft = value
            if flag == "--spec-type":
                spec_type = value
            args += extra[i:i + step]
        i += step
    # MTP trap: custom llamacpp_args replace Lemonade's defaults, so an MTP drafter without an
    # explicit --spec-type is treated as a plain draft model and llama-server aborts
    # (GGML_ASSERT embd_state). Only MTP drafters get it: a normal draft model must not.
    is_mtp = bool(draft) and (eng.get("mtp") is True or "mtp" in Path(draft).name.lower())
    if is_mtp and not spec_type:
        args += ["--spec-type", "draft-mtp"]
        notes.append("added --spec-type draft-mtp (MTP drafter present, no spec type)")
    elif draft and not spec_type:
        notes.append("drafter is not marked MTP (set [engine] mtp = true if it is); no --spec-type added")
    if gem.raw.get("model", {}).get("alias"):
        notes.append("[model] alias ignored: the Lemonade model id is extra.<tag>")
    for k in ("serve", "persona", "gate", "provenance"):
        if k in gem.raw:
            notes.append(f"[{k}] has no Lemonade equivalent" + (" (use --probe for the gate)" if k == "gate" else ""))
    return args, draft, notes


def api(base: str, key: str, method: str, path: str, body=None, timeout=600):
    req = urllib.request.Request(base.rstrip("/") + path, method=method,
                                 data=json.dumps(body).encode() if body is not None else None,
                                 headers={"Content-Type": "application/json",
                                          **({"Authorization": f"Bearer {key}"} if key else {})})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return r.status, json.loads(r.read() or b"{}")
    except urllib.error.HTTPError as e:
        return e.code, {"error": e.read().decode(errors="replace")[:400]}
    except (urllib.error.URLError, TimeoutError, ConnectionError) as e:
        sys.exit(f"gem2lemon: cannot reach Lemonade at {base}: {e}")


def extra_dir(base: str, key: str) -> Path:
    code, cfg = api(base, key, "GET", "/internal/config")
    d = (cfg or {}).get("extra_models_dir") if code == 200 else None
    if not d:
        d = os.environ.get("LEMONADE_EXTRA_MODELS_DIR")
    if not d:
        sys.exit("gem2lemon: cannot read extra_models_dir from Lemonade; set LEMONADE_EXTRA_MODELS_DIR")
    return Path(d)


def probe(base: str, key: str, model: str) -> tuple[bool, str]:
    code, d = api(base, key, "POST", "/api/v1/chat/completions", {
        "model": model, "max_tokens": 16, "temperature": 0,
        "chat_template_kwargs": {"enable_thinking": False},
        "messages": [{"role": "user", "content": "What is 2+2? Reply with the single digit only."}]})
    if code != 200 or not d.get("choices"):
        return False, f"HTTP {code} {str(d.get('error', ''))[:160]}"
    text = re.sub(r"<think>.*?(</think>|$)", "", d["choices"][0].get("message", {}).get("content") or "", flags=re.S).strip()
    tps = (d.get("timings") or {}).get("predicted_per_second")
    ok = re.fullmatch(r"\W*4\W*", text) is not None
    return ok, f"reply={text!r} tok/s={round(tps, 1) if tps else '?'}"


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("gems", type=Path, help="a gem .toml or a folder of them")
    ap.add_argument("--apply", action="store_true", help="register (default is dry run)")
    ap.add_argument("--probe", action="store_true", help="after --apply, load each model and check it answers")
    ap.add_argument("--include-drafts", action="store_true", help="also register status=draft gems")
    ap.add_argument("--backend", default="vulkan", help="llamacpp backend for these models (default vulkan)")
    a = ap.parse_args()
    if a.probe and not a.apply:
        ap.error("--probe needs --apply (it loads the registered model)")

    base = os.environ.get("LEMONADE_URL", "http://127.0.0.1:13305")
    key = os.environ.get("LEMONADE_API_KEY", "lemonade")
    allowed = {"candidate", "live"} | ({"draft"} if a.include_drafts else set())
    gems, unparsable = load_gems(a.gems)
    print(f"gem2lemon: {len(gems)} gem(s) from {a.gems} -> {base}  [{'APPLY' if a.apply else 'DRY RUN'}]\n")

    plan, failed = [], 0
    for g in gems:
        probs = g.problems()
        head = f"[{g.tag or g.path.name}] status={g.status}"
        if probs:
            failed += 1
            print(f"{head}  INVALID")
            for p in probs:
                print(f"    - {p}")
            continue
        if g.status not in allowed:
            why = "reference gems mirror live config and are never applied" if g.status == "reference" \
                else "draft (use --include-drafts)"
            print(f"{head}  skipped: {why}")
            continue
        args, _, notes = build_args(g)
        model = f"extra.{g.tag}"
        print(f"{head}  -> {model}")
        print(f"    gguf        {g.gguf}")
        print(f"    ctx_size    {g.ctx}   backend {a.backend}")
        print(f"    llamacpp    {shlex.join(args) or '(Lemonade defaults)'}")
        for n in notes:
            print(f"    note        {n}")
        plan.append((g, model, args))

    failed += unparsable
    print(f"\n{len(plan)} to register, {failed} invalid, {len(gems) + unparsable - len(plan) - failed} skipped")
    if not a.apply or not plan:
        if plan:
            print("dry run: nothing written. Re-run with --apply.")
        return 1 if failed else 0

    xdir = extra_dir(base, key)
    linked, conflicts = [], 0
    for g, model, args in plan:
        link_dir = xdir / g.tag
        link = link_dir / f"{g.tag}.gguf"
        link_dir.mkdir(parents=True, exist_ok=True)
        if link.is_symlink() or link.exists():
            if link.resolve() != Path(g.gguf).resolve():
                print(f"[{g.tag}] FAILED: {link} already points elsewhere; not touching it")
                conflicts += 1
                continue
        else:
            link.symlink_to(g.gguf)
        linked.append((g, model, args))

    # Lemonade rebuilds its model list when extra_models_dir is set, so re-set it to the same value.
    code, d = api(base, key, "POST", "/internal/set", {"extra_models_dir": str(xdir)})
    bad = conflicts
    if code >= 300:
        bad += 1
        print(f"FAILED: rescan request HTTP {code} {d.get('error', '')}")

    for g, model, args in linked:
        code, d = api(base, key, "POST", f"/api/v1/models/{model}/options",
                      {"ctx_size": g.ctx, "llamacpp_backend": a.backend, "llamacpp_args": shlex.join(args)})
        if code >= 300:
            bad += 1
            err = d.get("error", "")
            print(f"[{g.tag}] FAILED to set options on {model}: HTTP {code} {err if isinstance(err, str) else json.dumps(err)[:200]}")
            continue
        print(f"[{g.tag}] registered {model} (ctx {g.ctx}, {a.backend})")
        if a.probe:
            ok, msg = probe(base, key, model)
            bad += 0 if ok else 1
            print(f"[{g.tag}] probe {'PASS' if ok else 'FAIL'}: {msg}")
    return 1 if (bad or failed) else 0


if __name__ == "__main__":
    sys.exit(main())
