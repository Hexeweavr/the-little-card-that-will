# llama-bench, RX 6600, llama.cpp build 12359 (Vulkan), GPU power profile POWER_SAVING, GGML_VK_DISABLE_HOST_VISIBLE_VIDMEM unset

Command: `llama-bench -m heretic-coder-v1-Q4_K_M.gguf -dev Vulkan0 -ngl 99 -fa 1 -ctk q8_0 -ctv q8_0 -p 512 -n 128 -r 3 -o md`

| model | size | params | backend | ngl | type_k | type_v | fa | dev | test | t/s |
|---|---|---|---|---|---|---|---|---|---|---|
| gemma4 E4B Q4_K - Medium       |   4.95 GiB |     7.52 B | Vulkan     |  99 |   q8_0 |   q8_0 |   1 | Vulkan0      |           pp512 |        661.31 ± 7.75 |
| gemma4 E4B Q4_K - Medium       |   4.95 GiB |     7.52 B | Vulkan     |  99 |   q8_0 |   q8_0 |   1 | Vulkan0      |           tg128 |         60.55 ± 0.22 |
