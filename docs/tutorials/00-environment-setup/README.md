# Tutorial 0 — Environment Setup

> **Packages:** `mas-runtime`, `mas-ctl`, `mas-lab`
> **Time:** ~15 min
> **Goal:** Install once, stay current across releases, wire an LLM endpoint, and run a first agent.

---

## Step 1 — Shared venv (one-time setup)

The recommended approach is a single virtual environment shared across all your
MAS checkouts.  CLI commands are then available from any directory without
`uv run`, and a `git pull` in any repo is all you need to pick up new releases.

**Pick a location for the shared venv and define it once in your shell profile:**

```bash
# Add to ~/.zshrc or ~/.zprofile — choose any stable path you prefer
export MAS_VENV=~/.local/share/mas-venv
```

**Create the venv:**

```bash
mkdir -p "$MAS_VENV" && cd "$MAS_VENV"
uv venv .venv
```

**Install the packages you work with (editable installs):**

```bash
# Run from your mas-lab checkout directory
uv pip install -e .
# Add any other packages:
# uv pip install -e /path/to/other-mas-lib
```

Editable installs mean code changes are picked up immediately — no reinstall
needed after a `git pull`.

**Add two more lines to your shell profile** (`~/.zshrc` or `~/.zprofile`):

```bash
# MAS shared venv — CLIs available everywhere, no 'uv run' needed
export PATH="$MAS_VENV/.venv/bin:$PATH"
# Tell uv to reuse this venv instead of creating per-project .venv folders
export UV_PROJECT_ENVIRONMENT="$MAS_VENV/.venv"
```

Reload and verify:

```bash
source ~/.zshrc
command -v mas-runtime   # → .../mas-venv/.venv/bin/mas-runtime
command -v mas-ctl
command -v mas-lab
```

### Keeping up to date

Because installs are editable, pulling the latest code is enough:

```bash
git pull   # from your mas-lab checkout
```

If a release adds a new dependency, re-run the install once to pick it up:

```bash
uv pip install -e .   # from your mas-lab checkout
```

---

## Step 2 — Wire an LLM endpoint

The runtime needs two things to call an LLM:

1. **Where** to send the request (`api_base`) — any OpenAI-compatible endpoint
2. **Which env var** holds the key (`api_key_env`) — the name only, never the value

Both are declared in an **infra manifest** (`infra/llm-proxy.yaml`).  There are
two ways to get one.

### Option A — Write your own manifest

Copy the sample workspace shipped in this repository and edit the endpoint URL:

```bash
mkdir -p ~/.mas
cp examples/sample-workspace/mas-workspace.yaml ~/.mas/mas-workspace.yaml
cp -R examples/sample-workspace/infra ~/.mas/
```

Edit `~/.mas/infra/llm-proxy.yaml`:

```yaml
apiVersion: infra/v1
kind: LLMProxy

metadata:
  name: my-proxy

spec:
  proxy:
    api_base: https://api.openai.com/v1   # ← your endpoint here
    api_key_env: OPENAI_API_KEY           # ← env var name, never the value

  models:
    mappings:
      gpt-4o-mini: gpt-4o-mini
    defaults:
      llm: gpt-4o-mini
```

Common values for `api_base`:

| Provider | URL |
|---|---|
| OpenAI | `https://api.openai.com/v1` |
| Local Ollama | `http://localhost:11434/v1` |
| Azure OpenAI | `https://<resource>.openai.azure.com/openai/deployments/<deploy>/` |
| Any team proxy | your OpenAI-compatible proxy URL |

`~/.mas/mas-workspace.yaml` is the global fallback — the runtime picks it up
automatically when no `mas-workspace.yaml` is found in the current project
tree.  A `mas-workspace.yaml` at the repository root takes precedence.

### Option B — Install a library that ships manifests

If your organisation maintains a library that packages infra manifests (model
catalogue, endpoint URLs, service registry), just install it:

```bash
uv pip install -e /path/to/your-org/mas-infra-library
```

The library registers its manifests automatically — no YAML to write.  All you
need to do is **set the env var** it expects (see Step 3).

This is the preferred pattern for teams: one library, one install command,
zero per-developer YAML editing.

**Cisco / Claris users**: install `mas-library-claris`, which registers the
`outshift-proxy` infra bundle automatically:

```bash
# from the mas-lab repo root
uv pip install -e library-claris
```

Then declare it as your default infra in your project's `mas-workspace.yaml`:

```yaml
mas_ctl:
  flavour: local
  infra: outshift-proxy   # registered by mas-library-claris
```

No other YAML changes needed — the proxy URL and model catalogue are already
declared inside the library.

---

## Step 3 — Set your API key

**Never write the token value in a YAML file or commit it.**  The manifest
declares only the env-var *name*; the runtime reads the value at startup.

Create `.env` at the repository root (already gitignored):

```
OPENAI_API_KEY=sk-...
```

`mas-lab benchmark run` and similar commands find this file automatically by
walking up from the current directory.

For direct `mas-runtime` calls, load it once per terminal session:

```bash
source .env
```

**Verify:**

```bash
printenv OPENAI_API_KEY >/dev/null && echo "key set" || echo "key missing"
mas-runtime validate docs/tutorials/01-building-an-agent/agent.yaml
```

Validation only parses the manifest — a missing key causes a `401` on the
first actual LLM call, not before.

---

## Step 4 — Common errors

### `command not found: mas-runtime`

The shared venv `bin` is not on `PATH`:

```bash
grep MAS_VENV ~/.zshrc   # verify the variable and PATH lines are there
source ~/.zshrc
```

### `401` from the endpoint

`OPENAI_API_KEY` is not set, or `api_base` points to the wrong URL.  Check:

```bash
printenv OPENAI_API_KEY
grep api_base ~/.mas/infra/llm-proxy.yaml
```

---

## Minimal smoke run

```bash
# From the root of your mas-lab checkout:
source .env    # only needed for mas-runtime direct calls
mas-runtime validate docs/tutorials/01-building-an-agent/agent.yaml
mas-runtime run-agent docs/tutorials/01-building-an-agent/agent.yaml \
  -q "What is the capital of France?"
```

---

## Next

Continue with [Tutorial 1](../01-building-an-agent/).

If your organisation provides a ready-made infra library that ships manifests
(see Option B in Step 2), skip the manifest-writing step — install the library
and follow its own setup guide.
