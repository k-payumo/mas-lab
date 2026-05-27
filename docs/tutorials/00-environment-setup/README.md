# Tutorial 0 — Environment Setup

> **Packages:** `mas-runtime`, `mas-ctl`, `mas-lab`
> **Time:** ~15 min
> **Goal:** Install once, stay current across releases, wire an LLM endpoint, and run a first agent.

---

## Step 1 — Shared venv (one-time setup)

The recommended approach is a single virtual environment shared across all your
MAS checkouts.  CLI commands are then available from any directory without
`uv run`, and a `git pull` in any repo is all you need to pick up new releases.

> **Note — package releases**: once `mas-runtime`, `mas-ctl`, and `mas-lab` are
> published to PyPI you will install them with a single
> `uv pip install mas-runtime mas-ctl mas-lab` and skip this section entirely.
> Until then, the editable-install approach below is the recommended setup.

**Pick a location for the shared venv and define it once in your shell profile:**

```bash
# Add to ~/.zshrc or ~/.zprofile — choose any stable path you prefer
export MAS_VENV=~/.local/share/mas-venv
```

**Create the venv:**

```bash
mkdir -p "$MAS_VENV/.venv"
uv venv "$MAS_VENV/.venv"
```

**Install the packages you work with (editable installs):**

> **Always run from the mas-lab repository root.**
> Never run `uv sync` — it resolves the entire workspace and will fail on
> workspace-only packages that are not yet published to PyPI.

```bash
cd /path/to/mas-lab
task install
```

`task install` expands to:

```bash
uv pip install -e runtime -e ctl -e library-standard -e lab
```

This is the **minimal core install**.  For the full set of packages —
including evaluation metrics, the interactive tutorial runner, and community
sample apps — run the **full install** instead:

```bash
uv pip install \
  -e runtime \
  -e ctl \
  -e library-standard \
  -e lab \
  -e "lab/components/tutorial[all]" \
  -e library-eval \
  -e library-lab \
  -e library-samples
```

> **This is not a minimal setup** — it installs every package in this
> repository with all optional feature extras.  Use the minimal install for
> day-to-day work and add extras as needed.

### What each package provides

See **[docs/packages-reference.md](../../packages-reference.md)** for the
complete package catalogue with descriptions, dependency graphs, CLI commands,
and optional extras for every package listed below.

| Package | Layer | Install path | What you get |
|---------|-------|--------------|-------------|
| `mas-runtime` | Runtime core | `runtime` | Agent contracts, plugin hook plane, design-pattern base |
| `mas-ctl` | Orchestration | `ctl` | `mas-ctl` CLI — MAS topology execution and orchestration |
| `mas-lab` | Lab framework | `lab` | `mas-lab` CLI — benchmarks, pipelines, experiments |
| `mas-lab-core` | Lab framework | `lab/components/core` | Core contracts, telemetry schemas (pulled by `mas-lab`) |
| `mas-lab-bench` | Lab framework | `lab/components/bench` | Benchmark engine, plots, validation (pulled by `mas-lab`) |
| `mas-lab-content` | Lab framework | `lab/components/content` | Markdown content engine with widget directives |
| `mas-lab-tutorial` | Lab framework | `lab/components/tutorial` | Interactive tutorial runner — CLI, TUI, web modes |
| `mas-library-standard` | Libraries | `library-standard` | 100+ plugins: design patterns, observability, governance, tools |
| `mas-library-eval` | Libraries | `library-eval` | MCE evaluation — quality metrics, LLM-as-judge scoring |
| `mas-library-lab` | Libraries | `library-lab` | Public eval providers, eval plugin extensions |
| `mas-library-samples` | Libraries | `library-samples` | Community sample apps (trip-planner, qa-agent) and tools |
| `mas-apps` | App registry | `apps` | `get_app()` entry-point registry (pulled by `mas-library-samples`) |

Editable installs mean code changes are picked up immediately — no reinstall
needed after a `git pull`.  If your org ships an infra library, install it the
same way:

```bash
uv pip install -e /path/to/your-org/mas-infra-library
```

The library auto-registers its infra bundles via the
`mas.runtime.manifest_libraries` entry point — no `mas-workspace.yaml` entry
needed for discovery.  See Step 2 for how to tell the runtime *which* bundle
to use when several are installed.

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
# From the mas-lab checkout root:
task install
```

---

## Step 2 — Wire an LLM endpoint

### The workspace config file

`mas-workspace.yaml` is the central config file for a MAS project.  It sets
defaults for `mas-ctl` and `mas-lab` — which flavour to use, which infra
reference provides the LLM endpoint, and where secrets live.

**Minimal `mas-workspace.yaml`:**

```yaml
# mas-workspace.yaml — commit this, no secrets here

mas_ctl:
  flavour: local         # flavour name (stem of flavours/<name>.yaml)
  env: .env              # secrets file (gitignored) — api key value goes here

# Infra refs supply the endpoint.  See "Choosing an infra-ref" below.
infra_refs:
  - http://localhost:11434/v1   # ← quickest start: inline Ollama URL
```

The runtime walks up the directory tree and picks up the nearest
`mas-workspace.yaml`.  Put one at your project root to override the global
fallback at `~/.mas/mas-workspace.yaml`.

---

The runtime needs two things to call an LLM:

1. **Where** to send the request (`api_base`) — any OpenAI-compatible endpoint
2. **Which env var** holds the key (`api_key_env`) — the name only, never the value

Both are supplied by an **infra reference** — a string passed in `infra_refs`
(workspace) or `--infra-ref` (CLI).

### Choosing an infra-ref

`--infra-ref` (and `infra_refs:` in `mas-workspace.yaml`) accept three forms:

| Form | Example | When to use |
|---|---|---|
| **Inline URL** | `http://localhost:11434/v1` | Quick start, local Ollama, no YAML needed |
| **Installed bundle** | `claris:llm-proxy` | Team library installed via `uv pip install -e` |
| **File path** | `infra/llm-proxy.yaml` | Per-project YAML you maintain yourself |

Multiple refs can be listed — they are merged left-to-right (later entries win
on conflicts such as `api_base`):

```yaml
infra_refs:
  - claris:llm-proxy     # team defaults (proxy URL, model catalogue)
  - infra/personal.yaml  # personal overrides (e.g. different api_key_env)
```

#### Form 1 — Inline URL (fastest start)

Pass a URL directly — no YAML file needed.  Works on the CLI too:

```bash
mas-ctl run-mas --infra-ref http://localhost:11434/v1 --prompt "Hello"
```

`localhost` URLs become `kind: LLMLocal` (Ollama probe enabled).
All other URLs become `kind: LLMProxy`.
The API key env var defaults to `OPENAI_API_KEY`; set `api_key_env` in your
flavour's `spec.llm` if you need a different var.

#### Form 2 — Installed library bundle

This is the preferred pattern for teams: one install command, zero per-developer
YAML editing.

If your organisation ships an infra library:

```bash
uv pip install -e /path/to/your-org/mas-infra-library
```

The library **auto-registers** its bundles via the
`mas.runtime.manifest_libraries` Python entry point — installing the package
is sufficient.  Reference the bundle by name:

```yaml
# mas-workspace.yaml
infra_refs:
  - my-org:llm-proxy   # name declared in the library's pyproject.toml
```

Or on the CLI:

```bash
mas-ctl run-mas --infra-ref my-org:llm-proxy --prompt "Hello"
```

**When multiple libraries are installed**, the one listed in `infra_refs` (or
passed with `--infra-ref`) is used.  Only refs you list are applied — other
installed bundles are never activated automatically.

#### Form 3 — Per-project YAML file

Create `infra/llm-proxy.yaml` next to your `mas-workspace.yaml`:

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
    defaults:
      llm: gpt-4o-mini
```

Then reference it in `mas-workspace.yaml`:

```yaml
infra_refs:
  - infra/llm-proxy.yaml
```

Common values for `api_base`:

| Provider | URL |
|---|---|
| OpenAI | `https://api.openai.com/v1` |
| Local Ollama | `http://localhost:11434/v1` |
| Azure OpenAI | `https://<resource>.openai.azure.com/openai/deployments/<deploy>/` |
| Any team proxy | your OpenAI-compatible proxy URL |

The sample workspace in `examples/sample-workspace/` contains a ready-to-copy
manifest with placeholder values.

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
