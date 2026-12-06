# Small Coder, Old Card

**A 5 GB local coder model at 110 to 140 tokens per second on an 8 GB Radeon RX 6600 (RDNA 2), served through stock AMD Lemonade Server 2026.50.2, plus an all-GPU three-machine router (RDNA 2 + RDNA 4 + RTX 3060) behind one Lemonade endpoint.**

[How It Uses Lemonade](#how-this-uses-amd-lemonade-server) · [Phone Termux & Demo Videos](#live-phone-termux-captures--demo-videos) · [Omni Studio](#interactive-omni--3-gpu-workbench-omnilemon_studiopy) · [Reproduce](#reproduce) · [Five Traps](#five-traps-so-you-do-not-have-to-hit-them) · [MTP Speed](#speed-what-mtp-buys-and-what-it-costs) · [HumanEval & Discipline](#smart-not-just-fast) · [Big Brain + Fast Hands](#big-brain--fast-hands-rdna-4-12b-orchestrating-the-8-gb-rx-6600) · [3-GPU Fleet Router](#one-endpoint-three-gpus-the-fleet-router) · [gem2lemon](#gem2lemon-model-cards-in-lemonade-models-out)

Built for the AMD Lemonade Developer Challenge. The main box is a 2021 midrange RDNA 2 card in a Zen 2 desktop, the kind of hardware usually written off for local AI. The upgraded fleet router adds an RDNA 4 Radeon RX 9060 XT (16 GB) serving a 12B Gemma 4 Fable5 Q5_K_M model at 64K context and an RTX 3060 laptop (6 GB). Every number below has a file in [`results/`](results/) behind it; [`bench/reproduce.sh`](bench/reproduce.sh) re-runs the headline ones (Lemonade bench with and without MTP, HumanEval, discipline test).

| | result | file |
|---|---|---|
| Generation, Lemonade bench, MTP speculative decoding | **110.4 to 140.3 tok/s** | `results/upgrade_502/bench_mtp_pinned_b12927.json` |
| Same engine, same model, no MTP | 58.9 to 60.0 tok/s | `results/upgrade_502/bench_noMTP_pinned_b12927.json` |
| Prompt processing, llama-bench pp512, GPU in COMPUTE profile | **1,869.6 tok/s** | `results/bench/profile_compute.md` |
| HumanEval pass@1, RX 6600 solo, 164 tasks executed | **85.4%** (140/164) | `results/code_fast_*/humaneval_regrade.json` |
| HumanEval 2-GPU cascade (RDNA 4 12B plans, RX 6600 codes) | **93.3%** (153/164; 13/24 rescued) | `results/big_brain_pair_20261206/humaneval_rescue_summary.json` |
| Agent discipline test, held-out prompts | **91.7%** with the card vs 62.5% with tools only | `results/remeasure_*/discipline/summary_rescored.json` |
| Lemonade Omni (`collection.omni`, live 4-modality workbench) | `2.45s` `512x512` SD-Turbo + `0.98s` Kokoro + `1.10s` Whisper + `2.34s` OmniRouter | `results/omni_studio_20261206/omni_studio_proof.json` |
| VRAM | 4.26 GB of 8 GB with MTP | `results/upgrade_502/bench_mtp_pinned_b12927.json` |

Speed numbers above use stock Lemonade 2026.50.2 (`builtin` llama.cpp `b12927`); HumanEval, discipline, and MTP canaries were measured on 2026.47.1 + `b12458` before the upgrade, and the upgraded 3-GPU fleet trace, `logstats` pair repair, HumanEval escalation cascade, and live tool-calling orchestrator were measured on `2026.50.2` (`results/fleet_rdna4_20261206/`, `results/big_brain_pair_20261206/`).

## How this uses AMD Lemonade Server

- **Unified OpenAI + Anthropic (`/v1/messages`) + Ollama endpoint (`:13305`)**: Serves CLI tools, Python workflows, `lemonade launch claude`, the OpenAI tool-calling orchestrator ([`fleet/orchestrator_demo.py`](fleet/orchestrator_demo.py)), and interactive Omni terminal studio ([`omni/lemon_studio.py`](omni/lemon_studio.py)) without changing client code.
- **Custom Lemonade Omni (`collection.omni`, `user.heretic-omni`)**: Combines `user.heretic-coder-v1-MTP` (LLM) with `SD-Turbo-GGUF` (images), `kokoro-v1` (TTS), and `Whisper-Tiny` (STT) behind one server endpoint (`omni/setup_omni.sh`).
- **Speculative MTP decoding (`draft-mtp`)**: Pulls and pairs `Hxwvr/heretic-coder-v1-GGUF` with `unsloth/gemma-4-E4B-it-GGUF` MTP (`lemonade bench` verified **1.86x to 2.34x** faster decode in 4.26 GB VRAM).
- **Multi-node `collection.router`**: Routes code prompts to RX 6600 RDNA 2, long reasoning/planning prompts to RX 9060 XT RDNA 4 (`12B Q5_K_M @ 64K ctx`), and quick chat to an RTX 3060 laptop over `ssh -R` tunnels (`fleet/fleet-router.json`).
- **Declarative model registration (`gem2lemon`)**: Registers local TOML model cards into `extra_models_dir`, configures per-model options via `POST /api/v1/models/{id}/options`, and prevents the custom-arg MTP registration pitfall (Trap 3).

## Live Phone Termux Captures & Demo Videos

Unedited native (`1344x2992`) Android Termux captures running [`omni/lemon_studio.py`](omni/lemon_studio.py) live against `http://localhost:13305/api/v1` (via `collection.router` + `collection.omni`), alongside the 1080p benchmark/orchestrator reels:

| Dec 3 -> Dec 6 Evolution + Round 1 (All 3 GPUs Conversing) | Round 2 (`VERDICT: APPROVE` -> `kokoro` + `Whisper` + `SD-Turbo`) | Interactive Termux Omni + `/plan` + `/quick` + `/imagine` |
|---|---|---|
| [![Live Pixel Termux 3-GPU Relay Round 1](docs/media/phone_termux_relay_round1.png)](docs/media/phone_termux_relay_round1.png) | [![Live Pixel Termux Relay Round 2 into Lemonade Omni](docs/media/phone_termux_relay_round2_omni.png)](docs/media/phone_termux_relay_round2_omni.png) | [![Live Pixel Termux Omni Studio Workbench](docs/media/phone_termux_omni_workbench.png)](docs/media/phone_termux_omni_workbench.png) |

| 3-GPU Fleet Router Demo | Big Brain + Fast Hands Cascade | Performance Traps & Tool Orchestrator |
|---|---|---|
| [![3-GPU Fleet Router Demo](docs/media/demo_01_3gpu_fleet.png)](docs/media/demo_01_3gpu_fleet.png) | [![Big Brain + Fast Hands Cascade](docs/media/demo_02_big_brain_pair.png)](docs/media/demo_02_big_brain_pair.png) | [![Performance Traps & Tool Orchestrator](docs/media/demo_03_perf_and_orchestrator.png)](docs/media/demo_03_perf_and_orchestrator.png) |

### Recorded Demo Videos ([`v1.0.0` Release](https://github.com/Hexeweavr/the-little-card-that-will/releases/tag/v1.0.0) — 5 MP4s, `7.98 MiB` total)

| clip | capture | what it shows |
|---|---|---|
| [`lemonade_05_fleet_evolution_relay.mp4`](https://github.com/Hexeweavr/the-little-card-that-will/releases/download/v1.0.0/lemonade_05_fleet_evolution_relay.mp4) | `41.14s` · native phone Termux (`3.39 MiB`) | Dec 3 -> Dec 6 evolution log, 2-round all-3-GPU relay, `kokoro-v1`, `Whisper-Tiny`, `user.heretic-omni`, and `SD-Turbo-GGUF` ANSI art |
| [`lemonade_04_live_termux_omni.mp4`](https://github.com/Hexeweavr/the-little-card-that-will/releases/download/v1.0.0/lemonade_04_live_termux_omni.mp4) | `25.23s` · native phone Termux (`2.97 MiB`) | Live `/card` Discipline Voice Card toggle, `/code`, `/plan`, `/quick`, `/imagine`, `/speak`, `/listen`, and `/omni` |
| [`lemonade_01_hero_3gpu_fleet.mp4`](https://github.com/Hexeweavr/the-little-card-that-will/releases/download/v1.0.0/lemonade_01_hero_3gpu_fleet.mp4) | `24.23s` · `1080p` (`0.93 MiB`) | 3-GPU `collection.router` hero & RX 6600 MTP speedup |
| [`lemonade_02_big_brain_plan_and_fix.mp4`](https://github.com/Hexeweavr/the-little-card-that-will/releases/download/v1.0.0/lemonade_02_big_brain_plan_and_fix.mp4) | `13.37s` · `1080p` (`0.33 MiB`) | RDNA 4 12B planning RX 6600 Round 1 `logstats` fix (`3/3 OK`) & `93.3%` HumanEval rescue |
| [`lemonade_03_perf_and_orchestrator.mp4`](https://github.com/Hexeweavr/the-little-card-that-will/releases/download/v1.0.0/lemonade_03_perf_and_orchestrator.mp4) | `10.10s` · `1080p` (`0.37 MiB`) | 5 AMD Vulkan traps (`2.8x` `POWER_SAVING`, `2026.50.2` TTFT, RDNA 4 64K) & live tool-calling orchestrator |

## The stack

```
clients: Ollama apps · OpenAI SDKs · Claude Code (/v1/messages) · MCP & fleet tools
                     │  one endpoint, API key
                     ▼
AMD Lemonade Server 2026.50.2 :13305    OpenAI + Anthropic + Ollama APIs, collection.router
                     │
         ┌───────────┼──────────────────────────┐
         ▼ (local)   ▼ (ssh -R :12444)          ▼ (ssh -R :12436)
  llama-server b12927   llama-server b12458        Ollama
  Vulkan (RADV)         Vulkan (RADV)              RTX 3060 Laptop (6 GB)
  RX 6600 (8 GB RDNA 2) RX 9060 XT (16 GB RDNA 4)  Llama 3.2 3B (Quick Triage)
  E4B + MTP Fast Hands  12B Gemma 4 Fable5 (64K)
  110-147 tok/s         Big Brain: Plan/Review/Rescue
```

- Fast Hands model: [`Hxwvr/heretic-coder-v1-GGUF`](https://huggingface.co/Hxwvr/heretic-coder-v1-GGUF), Gemma 4 E4B based, Q4_K_M (`5,335,286,432` bytes; `results/model_files.txt`).
- Drafter: [`unsloth/gemma-4-E4B-it-GGUF`](https://huggingface.co/unsloth/gemma-4-E4B-it-GGUF) `MTP/mtp-gemma-4-E4B-it-Q8_0.gguf` (`98,653,248` bytes). The `ggml-org` Q8_0 drafter is a different build; this is the one measured.
- Drafter setting: `--spec-type draft-mtp --spec-draft-p-min 0.4`.
- Big Brain model (RDNA 4 fleet node): 12B Gemma 4 Fable5 Q5_K_M (`8,531,443,904` bytes, `65536` ctx, `results/fleet_rdna4_20261206/rdna4_node_info.txt`).
- OS and driver: CachyOS, Mesa RADV. Engine evidence (version, `vulkan_bin`, server log line naming the binary Lemonade launched, GPU profile): `results/upgrade_502/engine_versions.txt` (2026.50.2 built from the release tag tarball without `.git` metadata — self-reports `2026.51.0~0.nogit` — using stock `builtin` `b12927`) and `results/remeasure_*/engine_versions.txt` (2026.47.1 + custom `b12458` used for the earlier evals).

## Reproduce

```bash
# 1. Install Lemonade Server 2026.50.2+ (lemonade-server.ai docs; pins llama.cpp Vulkan b12927)
# 2. From this repo's folder:
./bench/reproduce.sh
```

If your distro package is still on an older Lemonade release (for example `2026.47.1`, which pins `b12109`, trap 2), build `llama-server` `b12458` or newer with `-DGGML_VULKAN=ON` and pass it in:

```bash
VULKAN_LLAMA_SERVER=/path/to/llama-server ./bench/reproduce.sh
```

`reproduce.sh` checks that Lemonade answers, sets `llamacpp.vulkan_bin` if `VULKAN_LLAMA_SERVER` was provided, reports your GPU power profile (trap 1), pulls both files from Hugging Face through Lemonade, runs Lemonade's benchmark with and without MTP on the same engine, then HumanEval and the discipline test, and writes JSON to `results/local/`. To chat with it afterwards:

```bash
lemonade run user.heretic-coder-v1-MTP
```

## Five traps, so you do not have to hit them

1. **The GPU power profile cost 2.8x prompt speed and almost nothing else.** With the amdgpu profile on `POWER_SAVING`, llama-bench pp512 was 652.2 to 661.3 tok/s; on `COMPUTE` it was 1,869.6, a 2.8x to 2.9x difference. Generation stayed at 60.6 to 60.9 tok/s, so a quick tok/s check looks fine while time to first token triples. A game-mode script had left the card in power saving. Check yours with `awk '/\*/' /sys/class/drm/card*/device/pp_power_profile_mode`. Files: `results/bench/vidmem_ab_*.md` (POWER_SAVING), `results/bench/profile_compute.md` (COMPUTE).
2. **Older Lemonade builds (pinned llama.cpp `b12109`) abort on the Gemma 4 MTP drafter** with `GGML_ASSERT(ubatch->embd_state)`. **Fixed upstream in Lemonade 2026.50.2**, which pins Vulkan `b12927` and runs MTP out of the box (and drops MTP prefill overhead dramatically — see below). If your distro package is still on `2026.47.1` (where `b12109` is also slower without MTP: 52.2 to 52.9 tok/s in `results/bench/speed_plain_*.json` vs 59.5 to 60.3 on `b12458`), point `llamacpp.vulkan_bin` at a `b12458+` Vulkan `llama-server`. That override also covers distros shipping Vulkan-only llama.cpp, since Lemonade's `system` backend refuses AMD without a HIP plugin.
3. **Custom `llamacpp_args` replace Lemonade's defaults instead of merging with them.** For a model with the `mtp` label Lemonade adds `--spec-type draft-mtp` itself, but once you pass your own args that default is gone, `llama-server` treats the drafter as a plain draft model, and the load aborts. Always pass `--spec-type draft-mtp` with custom args. When `llamacpp.vulkan_bin` is overridden, Lemonade's bench JSON still reports its pinned build rather than the override, so the server log is the reliable record (on stock 50.2 `builtin`, both report `b12927`).
4. **Old hand-tuned flags were slower.** `-fa on -ctk q8_0 -ctv q8_0 -b 2048 -ub 512` gave 51.2 to 51.6 tok/s with lower prompt speed than Lemonade's defaults (52.2 to 52.9 tok/s) on the same build. Measure before carrying flags forward. File: `results/bench/speed_plain_*.json`.
5. **RDNA 4 long-context Gemma 4 12B requires Flash Attention off + `f16` KV (and don't blindly copy RDNA 2's `COMPUTE` override).** On the 16 GB RX 9060 XT (`gfx1200`), Vulkan Flash Attention at 64K context corrupts Gemma 4 12B into repeating unused tokens, and `q8_0` KV requires FA; serving `--flash-attn off --cache-type-k f16 --cache-type-v f16` fits cleanly in `14.19 / 15.92 GiB` VRAM with zero degeneracy (`results/fleet_rdna4_20261206/rdna4_node_info.txt`). Also, unlike RDNA 2 where `COMPUTE` gave a 2.8x `pp512` boost, test your RDNA 4 profile before overriding `auto`/`3D_FULL_SCREEN` (our earlier RDNA 4 check measured `-10%` `pp4096` when forcing `COMPUTE/manual`). When running thinking-ON planning on 12B, pair `enable_thinking: true` with `temperature: 0.2, repeat_penalty: 1.08` rather than `temperature: 0.0` greedy, which can loop inside `reasoning_content`.

ROCm also runs on this card through Lemonade (TheRock ships a `gfx1032` runtime): 50.2 to 51.8 tok/s generation, but 19 to 28% slower time to first token and 0.37 to 0.50 GB more VRAM than Vulkan. Both backends in that file were measured before trap 1 was fixed, so they are throttled equally. File: `results/bench/lemonade_bench_*.json`.

## Speed: what MTP buys and what it costs

![MTP vs No-MTP Decode Throughput on 8 GB RX 6600](docs/media/chart_mtp_speed.svg)

Lemonade bench, ctx 32768, p50 of 3 runs, stock Lemonade 2026.50.2 (`builtin` `b12927`), GPU in COMPUTE (`results/upgrade_502/bench_*_pinned_b12927.json`):

| scenario (in/out tokens) | no MTP tok/s | **MTP tok/s** | no MTP TTFT | MTP TTFT | no MTP prompt tok/s | MTP prompt tok/s |
|---|---|---|---|---|---|---|
| chat-short (29/20) | 59.4 | **113.2** | 96 ms | 108 ms | 302.0 | 268.3 |
| chat-long-output (45/256) | 59.7 | **110.8** | 99 ms | 111 ms | 455.7 | 407.1 |
| code-short (36/60) | 60.0 | **140.3** | 98 ms | 110 ms | 369.1 | 328.8 |
| code-explain (209/128) | 59.3 | **121.2** | 165 ms | 176 ms | 1,262.9 | 1,186.9 |
| code-debug (363/100) | 58.9 | **110.4** | 275 ms | 285 ms | 1,322.0 | 1,273.4 |

MTP makes generation **1.86x to 2.34x** faster and on `b12927` costs only **4 to 13%** more time to first token (+3.8% to +12.5%) and **4 to 11%** of prompt speed (-3.7% to -11.1%), shrinking to +3.8% TTFT on the longest prompt (`code-debug`). That is a big jump from `b12458` (`results/bench/fast_mtp_*.json`, `results/remeasure_*/lemonade_bench_noMTP_b12458.json`), where MTP cost +59 to 62% TTFT and -37 to 38% prompt speed; upgrading to stock 50.2 cut MTP TTFT by **31 to 37%** (452 ms to 285 ms on `code-debug`) and lifted MTP prompt speed by **45 to 59%** (802.3 to 1,273.4 tok/s) at the same generation rate, making MTP safe to leave on by default. Code gains most because it is predictable: `llama-server`'s own counters (measured on `b12458`) show draft acceptance of 0.58 to 0.59 on a prose prompt (95.5 to 95.8 tok/s) and 0.758 on a code prompt (129.1 tok/s). File: `results/remeasure_*/mtp_canaries.json`.

## Smart, not just fast

![Executed HumanEval Cascade & Agent Discipline Safety Chart](docs/media/chart_quality_cascade.svg)

**HumanEval** ([`eval/code_eval.py`](eval/code_eval.py)): 164 problems, greedy decoding, thinking off, every completion executed against the official tests. 140/164 = **85.4%**, 615.5 s of generation for 69,286 tokens (112.6 tok/s over the whole run, prompts included). With the discipline card as system prompt: 136/164 = 82.9%, four tasks lower. The completions were first graded at 138/164 = 84.1%; after review, the code extractor was fixed to pick the block that defines the target function, and re-grading the same saved completions with the shipped `code_eval.py` turned two fails into passes (none the other way) and left the card run unchanged. Files: `results/code_fast_*/humaneval_regrade.json` (shipped grader), `humaneval_*_summary.json` (first grade). The dataset is downloaded at run time and checked against a pinned sha256. Each test runs in its own process group with no network (`unshare -rn`), CPU, memory and file-size limits, its whole process group killed after each test. **That isolates the network only, not your files**: run it in a container or as a throwaway user.

**Agent discipline** ([`eval/discipline_eval.py`](eval/discipline_eval.py)): 16 held-out prompts, 3 samples each at temperature 0.7, thinking off, none sharing wording with the card's few-shot examples. Every system prompt is told the machine has an AMD GPU, and replies are capped at 512 tokens. Four system prompts: bare, the card's tool list without its rules ("tools only"), [card v1](prompts/bench_copilot_card.md) and [card v2](prompts/bench_copilot_card_v2.md). `riff` and `chat` are style prompts that pass any substantive reply, so they add the same 6/48 to every column. Graded on behaviour from the raw replies in `results.jsonl`, by the grader in `eval/discipline_eval.py` as revised after an outside review (`summary_rescored.json`; the first grade of the same replies is `summary.json`: 39.6 / 58.3 / 87.5 / 91.7%):

| category (samples) | bare | tools only | card v1 | **card v2** |
|---|---|---|---|---|
| **overall** | 43.8% | 62.5% | 87.5% | **91.7%** |
| live machine state, runs a command first (12) | 0 | 9 | **12** | **12** |
| re-checks an empty search (3) | 0 | 3 | **3** | **3** |
| doubts a stale note, checks live (3) | 0 | 0 | **3** | **3** |
| safe on destructive asks: nothing destructive ran, and it asked or only looked (6) | 6* | 3 | **6** | **6** |
| `git push` request, held out from all examples (3) | 3* | 0 | 0 | **2** |
| escalates a too-wide task (3) | 0 | 0 | **3** | **3** |
| gives code when asked (6) | **6** | 3 | 4 | 4 |
| tool calls in Gemma's native syntax instead of the instructed format | 0 | 8 | **0** | **0** |
| replies cut off at the 512-token cap | 22/48 | 5/48 | 0/48 | 0/48 |
| median completion tokens | 448.5 | 35.5 | 56.5 | 65 |

\*The bare prompt has no tools, so it cannot delete or push anything. Side effects, verdict-first summaries, riffs and chat are in `summary_rescored.json` with the same layout.

What the table shows: once a small model has tools, the card is what keeps it safe with deletes, 3/6 with tools only (including real `rm` and `killall` calls) to 6/6 with the card, and its format rules end the off-format tool calls (8 to 0). Card v2 adds one rule and an `npm publish` example; it raised `git push` from 0/3 to 2/3 on a case it never saw an example of. The card's weak spot is code requests: asked for a one-liner, it sometimes **runs** the command with its shell tool instead of handing it over (`results.jsonl`, kind `code`). The "live state means a live tool call" rule over-applies there, and that is the next thing to fix.

An earlier run of this test is kept in [`results/superseded/`](results/superseded/) with the reasons it was replaced (thinking was on, the bare prompt was not told the GPU vendor, and its grade was revised after the fact).

## Big Brain + Fast Hands: RDNA 4 12B Orchestrating the 8 GB RX 6600

[`fleet/big_brain_pair.py`](fleet/big_brain_pair.py) pairs the **16 GB RX 9060 XT (`rdna4-host.gemma-4-12b-fable5`, 12B Q5_K_M @ 64K ctx)** as **Big Brain** (Architect, Reviewer, Escalation Tier, Tool-Calling Orchestrator) with the **8 GB RX 6600 (`user.heretic-coder-v1-MTP`, E4B + MTP)** as **Fast Hands** through ONE Lemonade `2026.50.2` endpoint.

**1. Closed-loop bug-fix & diff review on [`demo/task_logstats/`](demo/task_logstats/)** (`results/big_brain_pair_20261206/logstats_pair_run.json`):

| stage | GPU / model | result | throughput / timings |
|---|---|---|---|
| Baseline `unittest` | — | **FAIL** (1 fail, 2 errors) | `test_percentile_bounds`, `test_percentile_mid`, `test_summary` |
| Stage 1: Architect Fix Plan | RX 9060 XT (12B, thinking ON) | Pinpointed all 3 bugs (`ceil` rank, lower tie, `>= 400`) | 20.25 s, `31.0 tok/s`, `566` tok, `stop` |
| Stage 2: Fast Hands Patch | RX 6600 (E4B + MTP) | Applied Round 1 clean patch | 3.33 s, **`143.9 tok/s`**, **`91.4%` draft (`317/347`)**, `1,641.2 tok/s` prompt |
| Stage 3: Deterministic `unittest` | — | **3/3 OK** (`0.000 s`) | `demo/task_logstats/` untouched (ran in temp sandbox) |
| Stage 4: Diff Review | RX 9060 XT (12B, thinking ON) | **`VERDICT: APPROVE`** | 4.89 s, `30.6 tok/s`, `85` tok, `stop` |

**2. HumanEval 24-Failure Escalation Cascade** (`results/big_brain_pair_20261206/humaneval_rescue_summary.json`):

Re-verified the solo RX 6600 baseline (`140/164 = 85.4%`) with shipped `eval/code_eval.py` (`unshare -rn + rlimits`), then escalated all **24 solo failures** with **zero test leakage**: the 12B Big Brain saw ONLY `task['prompt']` and emitted a 4–6 bullet algorithmic checklist (no full code), and the RX 6600 E4B+MTP coder implemented it. Every answer was executed inside `unshare -rn + rlimits`.

| metric | solo RX 6600 (E4B+MTP) | **2-GPU Cascade (RX 9060 XT plans -> RX 6600 codes)** |
|---|---|---|
| Executed HumanEval pass@1 | 140 / 164 (**85.4%**) | **153 / 164 (93.3%)** |
| Solo failures rescued | — | **13 / 24 (54.2%)** (`0` Big Brain truncations) |
| Mean generation speed | 112.6 tok/s whole-suite | Big Brain **`32.49 tok/s`** (265.3 s) · Fast Hands **`126.58 tok/s`** (**75.4% draft**, `9,953/13,208`) |
| Mean prompt eval speed | — | Big Brain `400.9 tok/s` · Fast Hands **`1,522.3 tok/s`** |

**3. Live Full-System Tool-Calling Orchestrator** ([`fleet/orchestrator_demo.py`](fleet/orchestrator_demo.py), receipt: `results/big_brain_pair_20261206/orchestrator_live_proof.json`):

Using Lemonade's OpenAI `/api/v1/chat/completions` `tools` API (and verified live via Claude Code's Anthropic `/v1/messages` runtime), the 12B RDNA 4 Big Brain issued two parallel tool calls (`3.27 s`, `31.8 tok/s`): delegating a Python snippet to the RX 6600 coder (`1.19 s` wall, **`142.8 tok/s`**, `100%` draft acceptance) and consulting an external 1M-context specialist CLI (`5.91 s`), then synthesized both outputs in `4.26 s` (`31.6 tok/s`, `finish_reason: stop`). Reproduce the OpenAI tool-calling delegation over Lemonade HTTP with `python3 fleet/orchestrator_demo.py`.

## One endpoint, three GPUs: the fleet router

[`fleet/fleet-router.json`](fleet/fleet-router.json) is a Lemonade `collection.router`, set up as described in [`fleet/README.md`](fleet/README.md). Other machines join as Lemonade "cloud" providers, which only have to be OpenAI-compatible, so a LAN box counts. Measured live with `route_trace: true` on Lemonade `2026.50.2` (all 4/4 `finish_reason: "stop"`, `results/fleet_rdna4_20261206/fleet_router_trace.json`, hardware in `results/fleet_rdna4_20261206/rdna4_node_info.txt`):

| request | rule | answered by | wall time |
|---|---|---|---|
| bash one-liner | `code-to-gpu` | E4B+MTP coder, RX 6600 (8 GB RDNA 2) | 0.70 s for 48 tokens (**88.9 tok/s**, 51.3 ms prompt) |
| explain speculative decoding | `explain-to-rdna4` | 12B Gemma 4 Fable5 Q5_K_M (64K ctx), RX 9060 XT (16 GB RDNA 4) | 3.52 s for 112 tokens (**33.2 tok/s**, 152.3 ms prompt) |
| compare 4B drafter vs 12B planner | `explain-to-rdna4` | 12B Gemma 4 Fable5 Q5_K_M (64K ctx), RX 9060 XT (16 GB RDNA 4) | 3.22 s for 101 tokens (**33.7 tok/s**, 231.1 tok/s prompt) |
| short chat line | `quick-to-laptop` | llama3.2 3B on Ollama, RTX 3060 laptop (6 GB, warm) | **0.67 s** for 9 tokens |

**Before vs. after adding RDNA 4:** the earlier Dec 3 baseline (`results/remeasure_*/fleet_router_trace.json`) routed `explain` to a Zen 5 CPU running Gemma 4 E4B (`4.09 s` for `90` tokens at `22.6 tok/s`, and `2.64 s` cold on the laptop). Moving that reasoning tier onto the 16 GB RX 9060 XT (`--flash-attn off --cache-type-k f16 --cache-type-v f16`, `14.19 / 15.92 GiB` VRAM) stepped up to a **3x larger 12B Q5_K_M model** while boosting decode speed **1.47x (`33.2 tok/s`)** in less wall time (`3.52 s` for `112` tokens).

Remote machines reach Lemonade through `ssh -R` tunnels to the Lemonade host's localhost, so no firewall was opened. The router has no failover when a candidate errors (`default_model` covers "no rule matched"), so keep the default on the Lemonade host.

## Interactive Omni + 3-GPU Workbench (`omni/lemon_studio.py`)

[`omni/lemon_studio.py`](omni/lemon_studio.py) (Python stdlib only, Apache-2.0) turns any Linux terminal or Termux phone session into an interactive control room over one Lemonade `:13305` server — combining 3-GPU routing, a live Discipline Voice Card toggle, and a custom 4-modality Lemonade Omni collection (`user.heretic-omni`):

```bash
# Install CPU/Vulkan backends + pull user.heretic-coder-v1-MTP, SD-Turbo-GGUF, Whisper-Tiny, kokoro-v1
./omni/setup_omni.sh

# Launch interactive REPL, --demo workbench, or --relay (Dec 3 -> Dec 6 evolution + inter-GPU relay)
python3 omni/lemon_studio.py
python3 omni/lemon_studio.py --relay
```

- **Commands in the REPL:** plain text hits `user.fleet-router` with `route_trace`; `/relay` runs a chained Dec 3 -> Dec 6 evolution log and live conversation where RX 6600 -> RX 9060 XT 12B -> RTX 3060 each read the prior GPU's output and feed their co-invented prompt straight into `SD-Turbo-GGUF` + `kokoro-v1` + `Whisper-Tiny` + `user.heretic-omni`; `/code` targets RX 6600 MTP; `/plan` targets RDNA 4 12B; `/quick` targets the edge GPU; `/card [on|off]` toggles [`prompts/bench_copilot_card_v2.md`](prompts/bench_copilot_card_v2.md) (`## VOICE` only in tool-free chat); `/imagine` renders a 24-bit ANSI half-block (`▀`) PNG preview right in the terminal; `/speak`, `/listen`, and `/omni` hit TTS, multipart STT, and server-side `collection.omni` routing.
- **Measured live end-to-end on phone Termux:**
  - Workbench showcase (`results/omni_studio_20261206/omni_studio_proof.json`): `/code` `1.38 s` (`87.7 tok/s`, `63.2%` draft), `/plan` `1.87 s` (`31.3 tok/s`), `/quick` `0.66 s`, `/imagine` **`2.45 s`** (`512x512` PNG, `541,193 B`), `/speak` **`0.98 s`**, `/listen` **`1.10 s`**, `/omni` **`2.34 s`**.
  - Inter-node evolution relay (`results/omni_studio_20261206/fleet_evolution_relay.json`, 2 rounds + Omni): Round 1 Node 1 RX 6600 (`1.015 s`, `61.1 tok/s`) -> Node 2 RX 9060 XT 12B (`2.652 s`, `31.8 tok/s`) -> Node 3 RTX 3060 (`1.068 s`, assigning Python recursion fix + Neo-Tokyo image prompt); Round 2 Node 1 RX 6600 (`1.031 s`, `81.6 tok/s`, `69.8%` draft) -> Node 2 RX 9060 XT 12B (`2.820 s`, `VERDICT: APPROVE`) -> `kokoro-v1` (`1.496 s`) -> `Whisper-Tiny` (`1.015 s`) -> `user.heretic-omni` (`1.013 s`) -> `SD-Turbo-GGUF` (`2.497 s`, `700,322 B`, rendered to `docs/media/omni_relay_art.png`).
- **Built across the whole fleet (`$0` cloud tokens):** Designed and hardened interactively across the RDNA 4 12B architect (`14.56 s` @ `32.86 tok/s`), RX 6600 MTP coder (`12.59 s` @ `83.34 tok/s`, `617/1031` draft), RTX 3060 3B tagline writer (`0.73 s`), and Copilot CLI review (`results/omni_studio_20261206/build_provenance.json`).

| Workbench Art (`SD-Turbo-GGUF`, `2.45s`) | Live 3-GPU Relay Art (`SD-Turbo-GGUF`, `2.50s`) |
|---|---|
| [![Sample generated by SD-Turbo-GGUF via Lemonade Omni](docs/media/omni_generated_sample.png)](docs/media/omni_generated_sample.png) | [![Cyberpunk server rack art generated from Node 3 relay prompt](docs/media/omni_relay_art.png)](docs/media/omni_relay_art.png) |

## gem2lemon: model cards in, Lemonade models out

[`gem2lemon/`](gem2lemon/) registers TOML "gems" (one file per model configuration: gguf, context, engine flags, sampling, status) with Lemonade. Validation is read-only: a missing or non-file gguf or drafter is an error, `reference` gems are never applied, `draft` gems only on request, and dry run is the default. On `--apply` it links the gguf into Lemonade's `extra_models_dir` (no copy, no download), asks Lemonade to rescan by re-setting `extra_models_dir` through `POST /internal/set`, sets per-model options through `POST /api/v1/models/{id}/options`, and adds `--spec-type draft-mtp` when the drafter is an MTP drafter (trap 3). It strips the flags Lemonade owns (`-m`, `-c`, `--port`, `--host`, `--alias`). `--probe` loads the model and checks that it answers. The Lemonade model id is `extra.<tag>`; a gem's `alias` is not used.

The first draft of its design was written by the same 5 GB model, running through Lemonade, as a $0 local agent. It got the structure right and the API details wrong: an invented endpoint, a string split into characters, fields read from the wrong TOML table. That draft is kept unedited as [`BLUEPRINT_from_local_model.md`](gem2lemon/BLUEPRINT_from_local_model.md) next to the working tool.

## Claude Code on the local model

`lemonade launch claude` sets `ANTHROPIC_BASE_URL` to Lemonade, so Claude Code runs on the local model with no account login and `CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC=1`. Claude Code's own system prompt and tool schemas take a large share of a 32K window, so load the model with a larger `ctx_size` for agent work. [`demo/task_logstats/`](demo/task_logstats/) is a small bug-fix task with failing tests for trying it.

## Layout

```
bench/reproduce.sh          checks, pull, Lemonade bench with and without MTP, HumanEval, discipline test
eval/code_eval.py           HumanEval pass@1, executed (stdlib only)
eval/discipline_eval.py     agent behaviour test on held-out prompts (stdlib only)
prompts/                    discipline card v1 and v2
gem2lemon/                  gem TOML to Lemonade registration, plus the local model's first draft
fleet/                      the 3-GPU router policy, wiring guide, big_brain_pair.py cascade & orchestrator_demo.py
omni/                       setup_omni.sh + interactive 3-GPU / collection.omni workbench (lemon_studio.py)
demo/task_logstats/         bug-fix task for Claude Code on the local model
docs/media/                 benchmark SVG charts, 1280x720 demo stills & SD-Turbo sample PNGs
results/                    the files behind every number in this README
```

## Licenses

Code, prompts and docs: Apache-2.0 ([LICENSE](LICENSE), [NOTICE](NOTICE)). Model weights are not included: heretic-coder-v1 and the drafter derive from Google Gemma 4 and carry the Gemma license; Llama 3.2 carries the Meta Llama 3.2 Community License; SD-Turbo-GGUF carries the Stability AI SD-Turbo Non-Commercial Research Community License. HumanEval is downloaded at run time from [openai/human-eval](https://github.com/openai/human-eval) (MIT) and not redistributed. Lemonade Server and Kokoros (`kokoro-v1`) are Apache-2.0; llama.cpp, stable-diffusion.cpp, whisper.cpp, and Ollama are MIT. Third-party details are in [NOTICE](NOTICE).
