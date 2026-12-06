Here is the blueprint for `gem2lemon`.

### 1) Field-by-field mapping table gem -> Lemonade

| Gem Field (TOML) | Lemonade Equivalent | Notes / No Equivalent |
| :--- | :--- | :--- |
| `tag` | Model Name/Alias | Direct mapping to Lemonade model ID/alias. |
| `description` | Model Description | Direct mapping. |
| `status` | Model Status/Tag | Maps to Lemonade's internal labeling system (e.g., `candidate` -> `label: candidate`). Only `candidate` or `live` should typically pass for registration. |
| `model.gguf` | Checkpoint Path | Maps to the core checkpoint reference for Lemonade registration. |
| `model.alias` | Model Alias | Used for internal referencing in Lemonade. |
| `model.ctx` | Context Size | Maps to `llamacpp_args` or a specific API call to set context window. |
| `serve.host` | Host Binding | Used when invoking Lemonade services, but not for the model registration itself. |
| `serve.port` | Port Binding | Used when invoking Lemonade services, not for model registration. |
| `sampling.temperature` | Generation Parameter | Maps to generation parameters passed to the API, not model registration. |
| `sampling.top_p` | Generation Parameter | Maps to generation parameters passed to the API, not model registration. |
| `persona.system_prompt_file` | System Prompt Template | Maps to the initial system prompt used by Lemonade's chat completion endpoints. |
| `gate.kind`, `gate.tries`, etc. | N/A (Gem Specific) | These are project-specific validation/usage gates that have no direct equivalent in the core Lemonade model registration schema. |
| `engine.*` | Llama.cpp Args | These raw flags (e.g., `--flash-attn`) must be parsed and merged into the appropriate `llamacpp_args` list for the final registration call. |
| `provenance.*` | N/A (Gem Metadata) | Purely descriptive metadata for the gem; no corresponding Lemonade setting. |

### 2) Command-Line Interface

```bash
gem2lemon [OPTIONS] <path_to_gems_directory>
```

**Options:**
*   `--dry-run`: Perform validation and map structure without sending any actual API calls (Default).
*   `--live-only`: Only process gems with `status: live`.
*   `--include-drafts`: Process gems regardless of status (includes `draft`).
*   `--target-api <api_endpoint>`: Specify which Lemonade API endpoint to target for registration calls.

### 3) Algorithm Step by Step

1.  **Initialization**: The tool reads all `.toml` files from the provided `<path_to_gems_directory>` using `tomllib`.
2.  **Validation Pass (Read-Only)**:
    a.  For every gem read, validate the required fields: `tag`, `model.gguf` (must exist and be a file path), and `status`.
    b.  Check if the `model.gguf` file path is absolute and points to an existing file with size > 0 bytes.
    c.  If `status` is present, check that it is one of the recognized values (`reference`, `draft`, `candidate`, `live`).
3.  **Filtering Pass**: Based on CLI flags (`--live-only` or `--include-drafts`), filter the gems that are eligible for registration.
4.  **Mapping & Transformation**: For each eligible gem:
    a.  Construct the Lemonade registration payload, prioritizing the merging of raw `[engine]` flags into `llamacpp_args`.
    b.  Inject the MTP trap fix: If the gem contains any flag indicative of a specialized build (e.g., `--spec-type draft-mtp`), prepend this as a mandatory argument to the `llamacpp_args` list to ensure `llama-server` does not abort due to the MTP drafter mismatch.
5.  **Execution**:
    a.  If `--dry-run` is active, print the resulting payload for every gem without making API calls.
    b.  If `--dry-run` is false, iterate through the gems and call the Lemonade registration API for each one, reporting success or failure for each distinct model ID.

**Dry-Run Output Format Example**:
```
[GEM: gem_name] Validation successful. Ready for registration.
  Mapped Model ID: gem_name
  Checkpoint: /path/to/model.gguf
  Lemonade Args: llama-server-flags --spec-type draft-mtp --model-dir /path/to/gems --cache-type-k v
  Status: candidate (Will be registered as labeled)
```

### 4) Python Skeleton (stdlib + tomllib only)

*(Skeleton code adhering to structure, targeting ~80 lines)*

```python
import tomllib
import os
from typing import Dict, Any, List

# Define constants for clarity
VALID_STATUSES = {"reference", "draft", "candidate", "live"}

def validate_gem(gem_data: Dict[str, Any]) -> bool:
    """Performs structural and file system validation on a single gem dictionary."""
    if not all(k in gem_data for k in ["tag", "model", "status"]):
        return False
    
    # Check GGUF file existence and size
    gguf_path = gem_data["model"].get("gguf")
    if not os.path.exists(gguf_path) or os.path.getsize(gguf_path) == 0:
        print(f"Validation Fail: GGUF path {gguf_path} invalid or empty.")
        return False
        
    # Check status validity
    status = str(gem_data["status"])
    if status not in VALID_STATUSES:
        print(f"Validation Fail: Invalid status '{status}'.")
        return False
        
    return True

def transform_to_lemonade_payload(gem_data: Dict[str, Any]) -> Dict[str, Any]:
    """Maps gem fields to the structure expected by the Lemonade API."""
    
    # --- MTP Trap Fix Implementation ---
    # Manually detect and inject MTP required flags into the raw arguments list
    engine_flags = gem_data.get("engine", {})
    llamacpp_args: List[str] = list(engine_flags.get("extra", []))
    
    mtp_spec = "--spec-type draft-mtp"
    if "draft-mtp" in str(engine_flags.get("extra", "")): # Heuristic check
        if mtp_spec not in llamacpp_args:
            llamacpp_args.append(mtp_spec)
            
    # Build the final payload dict structure
    payload = {
        "tag": gem_data["tag"],
        "description": gem_data.get("description", ""),
        "model": {
            "gguf_path": gem_data["model"]["gguf"],
            "alias": gem_data["model"].get("alias", gem_data["tag"]),
            "context_size": str(gem_data["model"].get("ctx", "4096")),
            "llamacpp_args": llamacpp_args
        },
        "status_label": gem_data["status"]
        # Note: We omit provenance and gate data as they lack direct Lemonade mapping
    }
    return payload

def process_gems(dir_path: str, dry_run: bool, include_drafts: bool) -> None:
    """Main function to load, validate, transform, and (optionally) register gems."""
    
    print(f"Scanning directory: {dir_path}")
    gem_files = glob(pattern="*.toml", path=dir_path) # Assuming a glob function exists
    
    for file_path in gem_files:
        try:
            with open(file_path, "rb") as f:
                data = tomllib.load(f)
        except Exception as e:
            print(f"Error reading {file_path}: {e}")
            continue

        # Assume the top level is the gem object itself for simplicity
        gem_data = data 
        if not validate_gem(gem_data):
            print(f"Skipping {file_path} due to validation failure.")
            continue
            
        # Apply inclusion filtering
        status = str(gem_data["status"])
        if not include_drafts and status != "live" and status != "candidate":
             print(f"Skipping {file_path}: Status '{status}' not targetted.")
             continue

        payload = transform_to_lemonade_payload(gem_data)
        print(f"\n--- {payload['tag']} Payload ---")
        print(f"Dry Run Mode: {dry_run}")
        # In a real tool, we would call the Lemonade API here
        print(f"Simulated API Call: POST /api/v1/models/register")
        print(f"Payload: {payload}")
```

### 5) Three Risks

1.  **Schema Drift**: The `engine` block is highly flexible and raw, meaning future changes to `llama-server` flags not accounted for here could break the parsing logic or cause incorrect arguments to be passed to Lemonade.
2.  **Ambiguity of `status`**: The semantic difference between `candidate` (ready for testing) and `live` (production) is critical but might map poorly to Lemonade's internal state machine, potentially leading to models being exposed prematurely or not at all.
3.  **Dependency on External Tools**: The entire process relies on the external existence and correct functioning of `llama-server` and the assumed Lemonade API endpoint structure; failure in these dependencies renders `gem2lemon` useless even if the local TOML files are perfect.
