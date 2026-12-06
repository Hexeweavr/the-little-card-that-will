#!/usr/bin/env bash
# reproduce.sh: the numbers in the README, end to end, on any Linux box with Lemonade Server.
#   1. pulls the coder + its MTP drafter from Hugging Face through Lemonade
#   2. runs Lemonade's own benchmark with and without MTP on the same engine
#   3. runs HumanEval pass@1 (executed) and the discipline A/B through the same endpoint
#
# Env:
#   VULKAN_LLAMA_SERVER   optional path to a Vulkan llama-server b12458+ (only needed on Lemonade
#                         < 2026.50.2, where pinned b12109 aborts on Gemma 4 MTP; README trap 2).
#                         Stock Lemonade 2026.50.2+ uses builtin b12927 out of the box.
#   LEMONADE_URL          default http://127.0.0.1:13305
#   LEMONADE_API_KEY      if your server requires one
set -euo pipefail
cd "$(dirname "$0")/.."
export LEMONADE_URL="${LEMONADE_URL:-http://127.0.0.1:13305}"
KEY="${LEMONADE_API_KEY:-lemonade}"
export LEMONADE_API_KEY="$KEY"     # the Python evals read it from the environment
OUT="results/local/$(date +%Y%m%d_%H%M)"; mkdir -p "$OUT"
M=user.heretic-coder-v1-MTP
ARGS="--spec-type draft-mtp --spec-draft-p-min 0.4"   # README, trap 3: custom args must carry the spec type

curl -sf -H "Authorization: Bearer $KEY" "$LEMONADE_URL/api/v1/health" >/dev/null \
  || { echo "Lemonade Server is not answering at $LEMONADE_URL (start it: systemctl --user start lemond)"; exit 1; }

lemonade --version 2>&1 | tee "$OUT/engine_version.txt"
if [ -n "${VULKAN_LLAMA_SERVER:-}" ]; then
  "$VULKAN_LLAMA_SERVER" --version 2>&1 | tail -2 | tee -a "$OUT/engine_version.txt"
  lemonade config set llamacpp.vulkan_bin="$VULKAN_LLAMA_SERVER"
else
  echo "Using Lemonade builtin llama-server (if Lemonade < 2026.50.2, set VULKAN_LLAMA_SERVER to b12458+; README trap 2)."
fi

# README, trap 1: report the amdgpu power profile; POWER_SAVING cuts prefill about 2.8x on RDNA 2.
for d in /sys/class/drm/card*/device; do
  [ -f "$d/pp_power_profile_mode" ] || continue
  prof=$(awk '/\*/{print $2}' "$d/pp_power_profile_mode")
  echo "GPU power profile ($d): $prof" | tee -a "$OUT/engine_version.txt"
  case "$prof" in COMPUTE*|3D_FULL_SCREEN*) ;; *)
    echo "  to switch (as root): echo manual > $d/power_dpm_force_performance_level; echo <index of COMPUTE> > $d/pp_power_profile_mode";;
  esac
done

lemonade pull "$M" \
  --checkpoint main  Hxwvr/heretic-coder-v1-GGUF:gemma-4-E4B-it-heretic-mythos-v1-Q4_K_M.gguf \
  --checkpoint draft unsloth/gemma-4-E4B-it-GGUF:MTP/mtp-gemma-4-E4B-it-Q8_0.gguf \
  --recipe llamacpp --label mtp --label coding

# Same engine, with and without the drafter: the only variable is MTP.
lemonade pull user.heretic-coder-v1 \
  --checkpoint main Hxwvr/heretic-coder-v1-GGUF:gemma-4-E4B-it-heretic-mythos-v1-Q4_K_M.gguf --recipe llamacpp
lemonade bench user.heretic-coder-v1 --backend vulkan --ctx-size 32768 --runs 3 --warmup 1 --json \
  --output "$OUT/lemonade_bench_noMTP.json"
lemonade bench "$M" --backend vulkan --ctx-size 32768 --runs 3 --warmup 1 --json \
  --llamacpp-args "$ARGS" --output "$OUT/lemonade_bench_mtp.json"

# Pin the same backend, context and args for the evals.
curl -sf -X POST "$LEMONADE_URL/api/v1/load" -H "Content-Type: application/json" -H "Authorization: Bearer $KEY" \
  -d "{\"model_name\":\"$M\",\"ctx_size\":32768,\"llamacpp_backend\":\"vulkan\",\"llamacpp_args\":\"$ARGS\"}" >/dev/null

python3 eval/code_eval.py --model "$M" --out "$OUT"
python3 eval/code_eval.py --model "$M" --system prompts/bench_copilot_card.md --out "$OUT"
python3 eval/discipline_eval.py --model "$M" --samples 3 \
  --card prompts/bench_copilot_card.md --card prompts/bench_copilot_card_v2.md --out "$OUT/discipline"
echo "done: $OUT"
echo "Optional 2-GPU follow-ups (when a Big Brain node is registered in Lemonade):"
echo "  python3 fleet/big_brain_pair.py --mode logstats"
echo "  python3 fleet/orchestrator_demo.py"
