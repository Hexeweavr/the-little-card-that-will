#!/usr/bin/env bash
# setup_omni.sh: install CPU/Vulkan Omni component backends and register user.heretic-omni
# on an AMD Lemonade Server 2026.50.2+ host. Apache-2.0.
set -euo pipefail

export LEMONADE_URL="${LEMONADE_URL:-http://127.0.0.1:13305}"
export LEMONADE_API_KEY="${LEMONADE_API_KEY:-lemonade}"

curl -sf -H "Authorization: Bearer $LEMONADE_API_KEY" "$LEMONADE_URL/api/v1/health" >/dev/null \
  || { echo "Lemonade Server is not answering at $LEMONADE_URL"; exit 1; }

echo "=== Installing Omni backends (Whisper CPU, Kokoro CPU, SD.cpp Vulkan/CPU) ==="
lemonade backends install whispercpp:cpu
lemonade backends install kokoro:cpu
lemonade backends install sd-cpp:vulkan || lemonade backends install sd-cpp:cpu

echo "=== Pulling component models ==="
lemonade pull Whisper-Tiny
lemonade pull kokoro-v1
lemonade pull SD-Turbo-GGUF
lemonade pull user.heretic-coder-v1-MTP \
  --checkpoint main  Hxwvr/heretic-coder-v1-GGUF:gemma-4-E4B-it-heretic-mythos-v1-Q4_K_M.gguf \
  --checkpoint draft unsloth/gemma-4-E4B-it-GGUF:MTP/mtp-gemma-4-E4B-it-Q8_0.gguf \
  --recipe llamacpp --label mtp --label coding

echo "=== Registering user.heretic-omni (collection.omni) ==="
lemonade pull user.heretic-omni \
  --recipe collection.omni \
  --components user.heretic-coder-v1-MTP SD-Turbo-GGUF Whisper-Tiny kokoro-v1

echo "Done! Launch interactive studio with:  python3 omni/lemon_studio.py"
