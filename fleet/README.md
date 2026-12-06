# Fleet router: one Lemonade endpoint, three heterogeneous GPUs

`fleet-router.json` is a Lemonade `collection.router` spanning three GPUs behind a single Lemonade `2026.50.2` endpoint: an 8 GB **RX 6600 (RDNA 2)** running the E4B+MTP coder, a 16 GB **RX 9060 XT (RDNA 4)** serving a 12B Gemma 4 Fable5 Q5_K_M model at 64K context, and a 6 GB **RTX 3060 Laptop** serving Llama 3.2 3B for quick short replies. Rules run in order, first match wins:

| rule | matches | goes to |
|---|---|---|
| `code-to-gpu` | code markers (fences, `def`, `import`, traceback, regex, bash, python...) | E4B+MTP coder on the Lemonade host's RX 6600 (8 GB RDNA 2) |
| `long-context-to-rdna4` | whole conversation of 12,000 bytes or more | 12B Gemma 4 Fable5 Q5_K_M on llama.cpp Vulkan, RX 9060 XT (16 GB RDNA 4, 64K ctx) |
| `explain-to-rdna4` | explain, summarize, why, compare, architect, design, tradeoff, analyze... | 12B Gemma 4 Fable5 on the RX 9060 XT (16 GB RDNA 4) |
| `quick-to-laptop` | last message of 200 bytes or less | Ollama `llama3.2:3b` on an RTX 3060 laptop (6 GB) |
| default | anything else | the Lemonade host |

## RDNA 4 12B configuration note

On the 16 GB RX 9060 XT (`gfx1200` / RADV Vulkan), `llama-server` (`b12458`) serves the 12B Gemma 4 Fable5 Q5_K_M model (`8,531,443,904` bytes) at `65536` context with `--flash-attn off --cache-type-k f16 --cache-type-v f16 -ngl 99` (`14.19 / 15.92 GiB` VRAM used, `3D_FULL_SCREEN` power profile). Keeping Flash Attention off with `f16` KV avoids Vulkan FA long-context token corruption on Gemma 4 12B while fitting completely inside 16 GB VRAM.

## Wiring it up

1. On each remote machine, forward its model server to the Lemonade host's localhost over ssh. No firewall changes, the hop is encrypted, and the unit is transient (gone at reboot):
   ```bash
   # RDNA 4 host, llama-server on :11444
   systemd-run --user --unit=lemon-fleet-tunnel ssh -N -o ExitOnForwardFailure=yes -o ServerAliveInterval=30 \
     -R 127.0.0.1:12444:127.0.0.1:11444 user@lemonade-host
   # laptop, Ollama on :11436 (or forwarded via RDNA 4 host)
   systemd-run --user --unit=lemon-fleet-tunnel ssh -N -o ExitOnForwardFailure=yes -o ServerAliveInterval=30 \
     -R 127.0.0.1:12436:127.0.0.1:11436 user@lemonade-host
   ```
2. On the Lemonade host, add them as providers. Any OpenAI-compatible server counts. Lemonade insists on a key and on an explicit per-provider opt-in for plain HTTP; both backends ignore the key, the URL is localhost, and the machine-to-machine hop runs inside ssh:
   ```bash
   lemonade cloud install rdna4-host --base-url http://127.0.0.1:12444/v1 --api-key unused --allow-insecure-http
   lemonade cloud install laptop     --base-url http://127.0.0.1:12436/v1 --api-key unused --allow-insecure-http
   lemonade list | grep -E '^(rdna4-host|laptop)\.'
   ```
   `--api-key` keys live in memory only; after a `lemond` restart run the two installs again.
3. Register the router and call it like any model:
   ```bash
   curl -X POST http://127.0.0.1:13305/api/v1/pull -H "Content-Type: application/json" --data-binary @fleet-router.json
   curl http://127.0.0.1:13305/api/v1/chat/completions -H "Content-Type: application/json" \
     -d '{"model":"user.fleet-router","route_trace":true,"messages":[{"role":"user","content":"explain RAID 5"}]}'
   ```
   Test a policy without registering it: `POST /api/v1/routing/validate` with `{"policy": ..., "prompt": ...}`.

The router has no failover when a candidate errors: `default_model` only covers "no rule matched". Keep the default on the Lemonade host, which is always up when the router is.

## Big Brain + Fast Hands cascade (`big_brain_pair.py`)

`big_brain_pair.py` runs both models behind one Lemonade `:13305` endpoint so the RDNA 4 12B node acts as Architect, Diff Reviewer, and Escalation Planner while the RDNA 2 RX 6600 executes fast MTP code generation:

```bash
# Closed-loop task_logstats repair (Architect -> Fast Hands -> unittest -> Diff Reviewer)
python3 fleet/big_brain_pair.py --mode logstats \
  --big-model rdna4-host.gemma-4-12b-fable5 \
  --fast-model user.heretic-coder-v1-MTP

# Escalate the 24 solo RX 6600 HumanEval failures (zero test leakage, unshare -rn executed)
python3 fleet/big_brain_pair.py --mode humaneval-rescue \
  --big-model rdna4-host.gemma-4-12b-fable5 \
  --fast-model user.heretic-coder-v1-MTP \
  --baseline-jsonl results/local/humaneval_bare.jsonl

# Reproducible OpenAI `tools` orchestrator loop over Lemonade :13305
python3 fleet/orchestrator_demo.py \
  --big-model rdna4-host.gemma-4-12b-fable5 \
  --fast-model user.heretic-coder-v1-MTP \
  --peer-model laptop.llama3.2:3b
```

Measured receipts (`../results/big_brain_pair_20261206/`):
- `logstats_pair_run.json`: Round 1 **3/3 `unittest` PASS** + `VERDICT: APPROVE` (12B plan `20.25 s` @ `31.0 tok/s`, RX 6600 patch `3.33 s` @ `143.9 tok/s` with `91.4%` draft acceptance, 12B review `4.89 s` @ `30.6 tok/s`).
- `humaneval_rescue_summary.json`: rescued **13 / 24 (54.2%)** solo failures (`140/164 = 85.4%` -> **`153/164 = 93.3%`**) with Big Brain `32.49 tok/s` mean (`0` truncations) and Fast Hands `126.58 tok/s` mean (`75.4%` draft acceptance).
- `orchestrator_live_proof.json`: live OpenAI `tools` orchestrator (`orchestrator_demo.py`) calling RX 6600 (`142.8 tok/s`, `100%` draft) + an optional external specialist CLI (`--specialist-cmd`).

## Measured traces (before vs. after adding RDNA 4)

- **Upgraded 3-GPU fleet (RDNA 2 + RDNA 4 + RTX 3060, all 4/4 `finish_reason: "stop"`):** `../results/fleet_rdna4_20261206/fleet_router_trace.json` and `../results/fleet_rdna4_20261206/rdna4_node_info.txt`.
  - Quick chat (`quick-to-laptop`, RTX 3060 3B warm): `0.67 s` wall (`9` tokens)
  - Explain (`explain-to-rdna4`, RX 9060 XT 12B Q5_K_M @ 64K ctx): `3.52 s` wall (`112` tokens, `33.2 tok/s`, `152.3 ms` prompt)
  - Compare (`explain-to-rdna4`, RX 9060 XT 12B Q5_K_M @ 64K ctx): `3.22 s` wall (`101` tokens, `33.7 tok/s`, `231.1 tok/s` prompt)
  - Code (`code-to-gpu`, RX 6600 E4B+MTP): `0.70 s` wall (`48` tokens, `88.9 tok/s`, `51.3 ms` prompt)
- **Earlier baseline with Zen 5 CPU (`22.6 tok/s`, E4B):** `../results/remeasure_20261203_2226/fleet_router_trace.json` (`4.09 s` for `90` tokens on CPU vs `3.52 s` for `112` tokens of 12B output on RDNA 4).

Names are anonymized: `rdna4-host` and `laptop` stand for the two remote GPU boxes, and `rdna4-host.gemma-4-12b-fable5` for whatever model id your RDNA 4 server reports (check `lemonade list`). The trace file uses the same names.
