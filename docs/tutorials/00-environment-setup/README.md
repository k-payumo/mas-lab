# Tutorial 0 — Environment Setup

> **Packages:** `mas-runtime`, `mas-ctl`, `mas-lab`
> **Time:** ~15 min
> **Goal:** Install once, stay current across releases, wire an LLM endpoint, and run a first agent.

---

## Choose your path

| Path | Best for | Setup |
|------|----------|-------|
| **Docker** | Running labs, UI, benchmarks, agents | [§ Docker below](#docker-users) |
| **uv / task** | Developing or patching MAS Lab itself | [Step 1](#step-1--per-repo-venv-one-time-setup) onward |

---

## Docker (users)

Run everything in containers — no `uv`, `task`, or direnv on the host.

### 1 — Start the stack

```bash
git clone https://github.com/outshift-open/mas-lab.git
cd mas-lab/docker
cp .env.example .env
# Edit .env — set OPENAI_API_KEY (and optional mount paths)
docker compose up --build
```

- **UI:** http://localhost:8080
- **API:** http://localhost:8090

Full reference: [docker/README.md](../../../docker/README.md).

### 2 — Mount workspace and data

Two folders are mounted into the backend container:

| Mount | Default host path | Container path | Contents |
|-------|-------------------|----------------|----------|
| Workspace | `..` (repo root) | `/workspace` | `mas-workspace.yaml`, `labs/`, `infra/`, `.env` |
| Data | `./data` | `/data` | `trace-cache/`, `benchmarks/`, `runs/` |

Set custom paths in `docker/.env`:

```bash
MAS_WORKSPACE_MOUNT=/path/to/your/project
MAS_DATA_MOUNT=/path/to/persistent-data
```

The repo root already ships `mas-workspace.yaml` with `defaults.model`, `infra_refs`,
and `labs_search_paths` — mounting `..` is enough for the OSS tutorials.

### 3 — Configuration priority in Docker

```
/workspace/mas-workspace.yaml   ← project defaults (highest)
        ↓
MAS_DATA_ROOT=/data             ← trace cache, benchmarks (env)
        ↓
OPENAI_API_KEY                  ← secrets (docker/.env or /workspace/.env)
        ↓
~/.mas/config.yaml              ← only if you bind-mount ~/.mas into the container
```

`MAS_WORKSPACE_ROOT=/workspace` is set automatically. The runtime **never**
falls back to a host `~/.mas/mas-workspace.yaml` when that env var is set — your
mounted project config always wins.

Verify effective paths:

```bash
docker compose run --rm cli mas-lab config
```

### 4 — Secrets and env vars

Put API keys in `docker/.env` (gitignored):

```bash
OPENAI_API_KEY=sk-...
```

Or reference a workspace `.env` from `mas-workspace.yaml`:

```yaml
mas_lab:
  env: .env
```

Other useful variables (set in `docker/.env` or `compose.yaml`):

| Variable | Purpose |
|----------|---------|
| `MAS_DATA_ROOT` | Data root inside container (`/data`) |
| `MAS_TRACE_CACHE` | Trace cache override |
| `MAS_BENCHMARK_ROOT` | Benchmark output directory |
| `OPENAI_API_KEY` | OpenAI-compatible API key |

### 5 — Run controller, benchmarks, or agents

**Controller + UI** (default):

```bash
docker compose up --build
```

**One-off CLI** (same image, same mounts):

```bash
# Inspect config
docker compose run --rm cli mas-lab config

# Benchmark
docker compose run --rm cli mas-lab benchmark run \
  labs/design-space.lab/experiments/react-vs-cot.yaml --progress

# Single agent
docker compose run --rm cli mas-runtime run-agent path/to/agent.yaml -q "Hello"

# Multi-agent system
docker compose run --rm cli mas-ctl run-mas path/to/mas.yaml -q "Hello"
```

Continue with [Tutorial 1](../01-building-an-agent/) using these `docker compose run`
commands instead of bare `mas-runtime` / `mas-lab` on the host.

---

## Step 1 — Per-repo venv (one-time setup)

Each checkout gets its own `.venv`.  [direnv](https://direnv.net/) activates
it automatically when you enter the directory — no manual `source` needed.

> **Note — package releases**: once `mas-runtime`, `mas-ctl`, and `mas-lab` are
> published to PyPI you will install them with a single
> `uv pip install mas-runtime mas-ctl mas-lab` and skip this section entirely.
> Until then, the editable-install approach below is the recommended setup.

### Prerequisites (one-time, system-wide)

**Python ≥ 3.10** must be available on your system.  Verify:

```bash
python3 --version
```

---

**uv** — fast Python package manager (replaces pip + virtualenv):

**macOS:**

```bash
brew install uv
```

**Linux / macOS (curl):**

```bash
curl -LsSf https://astral.sh/uv/install.sh | sh
```

Verify: `uv --version`

---

**Task** — task runner used for `task install`:

**macOS:**

```bash
brew install go-task
```

**Linux (Debian/Ubuntu):**

```bash
sudo snap install task --classic
```

**Linux (other / manual):**

```bash
sh -c "$(curl --location https://taskfile.dev/install.sh)" -- -d -b ~/.local/bin
```

Verify: `task --version`

---

**1. Install direnv (one-time, system-wide):**

**macOS:**

```bash
brew install direnv
```

**Linux (Debian/Ubuntu):**

```bash
sudo apt-get install direnv
```

**Linux (other distros / manual):**

```bash
curl -sfL https://direnv.net/install.sh | bash
# or: sudo pacman -S direnv  (Arch)
#     sudo dnf install direnv (Fedora/RHEL)
```

Then hook direnv into your shell.  Add to the **end** of your shell profile:

```bash
# ~/.zshrc  (zsh)
eval "$(direnv hook zsh)"

# ~/.bashrc  (bash)
eval "$(direnv hook bash)"
```

Reload: `source ~/.zshrc` (or `~/.bashrc`)

**2. Create the venv and allow direnv:**

```bash
cd /path/to/outshift-open/mas-lab
direnv allow          # sets UV_PROJECT_ENVIRONMENT to this repo's .venv
task install          # editable installs + verifies mas-lab-controller
```

The committed `.envrc` pins `UV_PROJECT_ENVIRONMENT` to `./.venv` so a parent
shell setting (e.g. `mas-framework/.venv`) does not shadow this checkout.

From this point, the venv is activated automatically whenever you enter the
repository — at the root **or any subdirectory**.  You never need to `source`
anything manually.

**3. Install the packages (editable installs):**

> **Always run from the repository root.**
> Never run `uv sync` — it resolves the entire workspace and will fail on
> workspace-only packages that are not yet published to PyPI.

```bash
task install          # minimal core: runtime, ctl, library-standard, lab
```

For the full set of packages — evaluation metrics, the interactive tutorial
runner, community sample apps:

```bash
task install-all
```

> Re-running `task install` or `task install-all` is also how you **update**
> after a pull that adds new dependencies — editable installs pick up code
> changes immediately, but new transitive deps require a re-run.

> **This is not a minimal setup** — `install-all` installs every package in
> this repository with all optional feature extras.  Use `task install` for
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
needed after a `git pull`.

**Verify the CLIs are available:**

```bash
command -v mas-lab      # → .../outshift-open/mas-lab/.venv/bin/mas-lab
command -v mas-ctl
command -v mas-runtime
```

### Keeping up to date

Because installs are editable, pulling the latest code is usually enough:

```bash
git pull   # from your mas-lab checkout
```

If a pull adds a new dependency, re-run the install once to pick it up:

```bash
task install      # or task install-all
```

### Using extension repos — or any custom directory

The same procedure applies to any directory that needs its own MAS Lab
environment — a private org repo with proprietary plugins, or simply a local
`experiments/` folder on your machine.

**Minimal standalone folder:**

```bash
mkdir ~/experiments && cd ~/experiments
uv venv .venv
echo 'source .venv/bin/activate' > .envrc
direnv allow
uv pip install -e /path/to/outshift-open/mas-lab/runtime \
               -e /path/to/outshift-open/mas-lab/ctl \
               -e /path/to/outshift-open/mas-lab/lab
# Add whatever extra packages you need:
uv pip install -e /path/to/your-custom-plugin
```

That folder now has its own `mas-lab` binary, isolated from every other
environment on your machine.  direnv activates it as soon as you `cd` in.

**For a full extension repo** (e.g., a private org repo that ships extra
libraries on top of this one), the Taskfile pattern from Step 1 applies: define
an `OPEN_LAB` variable pointing to this checkout, write `install` / `install-all`
tasks, and commit a `.envrc` — one `task install-all` sets everything up.

---

## Step 2 — Configuration (infra, data paths, secrets)

MAS uses **three configuration layers**.  Secrets never go in YAML — only env-var
*names* and file *paths*.

| Layer | File | Scope | What it controls |
|-------|------|-------|------------------|
| **User config** | `~/.mas/config.yaml` | Machine-wide | Default infra bundle, labs/trace/run directories |
| **Workspace config** | `mas-workspace.yaml` (project root) | Per project | `mas-ctl` / `mas-lab` defaults, project `infra_refs`, flavour |
| **Secrets** | `.env` (gitignored) | Per project | API key **values** (`OPENAI_API_KEY=sk-…`) |

CLI flags (`--infra-ref`, `--flavour`) override everything for a single run.

### 2a — User config (`~/.mas/config.yaml`)

This is the **primary** config for `mas-runtime` and (since recent releases) for
`mas-lab` data paths when no environment variables are set.

Create it once (or copy `docs/tutorials/00-environment-setup/config.example.yaml`):

```bash
mkdir -p ~/.mas
cat > ~/.mas/config.yaml <<'EOF'
apiVersion: mas.config/v1
kind: UserConfig

# Default LLM infra — see §2c for bundle vs manifest
default_infra: standard:production

# Persistent data (created automatically on first run)
runs_dir: ~/.mas/runs
cache_dir: ~/.mas/cache
labs_dir: ~/.mas/labs
EOF
```

| Field | Purpose |
|-------|---------|
| `default_infra` | Bundle id (`library:bundle`) used when you omit `--infra-ref` |
| `runs_dir` | Agent session folders (`mas-runtime` / interactive runs) |
| `cache_dir` | Subdirs: `traces/` (content-addressed benchmark traces), `agents/`, `artifacts/` (pipeline step cache) |
| `labs_dir` | Benchmark experiment outputs (`<labs_dir>/<experiment-name>/…`) |

**Verify paths** after any change:

```bash
mas-lab config    # shows labs root, trace cache, data cache, active workspace config
```

**Migration:** If you previously used `~/.mas-lab/` or `~/mas-data/`, the runtime
auto-migrates those folders into `~/.mas/` on first load and creates
`~/.mas/config.yaml` if missing.  See [docs/user-config.md](../../user-config.md).

**Legacy note:** `~/.config/mas/infra/default.yaml` still works as a fallback for
`mas-runtime` when `default_infra` is unset.  Prefer `~/.mas/config.yaml` for new
setups.

### 2b — Workspace config (`mas-workspace.yaml`)

Optional **per-project** defaults for `mas-ctl` and `mas-lab`.  Discovery order:

1. `MAS_WORKSPACE_ROOT/mas-workspace.yaml` when the env var is set (Docker)
2. Walk up from the current directory (stops at `.git` root)
3. `~/.mas/mas-workspace.yaml` (machine-wide fallback)

Copy the sample from `examples/sample-workspace/mas-workspace.yaml` or add a
minimal file at your project / tutorial root:

```yaml
# mas-workspace.yaml — commit this, no secrets

defaults:
  model: gpt-4o-mini          # logical default model (not in infra YAML)
  design_pattern: react

mas_ctl:
  flavour: local
  env: .env

mas_lab:
  flavour: local

# Infra for this project (merged left-to-right; later entries win)
infra_refs:
  - standard:production
```

Use workspace config when a **repo** needs different infra or flavours than your
machine default — not for API keys.

### 2c — Infrastructure: manifests vs bundles

The runtime needs two non-secret settings to call an LLM:

1. **Where** — `api_base` (OpenAI-compatible URL)
2. **Which env var** — `api_key_env` (name only; value lives in `.env`)

Both come from an **infra reference** — a string in `default_infra`,
`infra_refs`, or `--infra-ref`.

#### Infra manifest (YAML file)

A single file describing one endpoint (or one service).  You maintain the file;
reference it by path:

```yaml
# infra/llm-proxy.yaml
apiVersion: infra/v1
kind: LLMProxy

metadata:
  name: my-proxy

spec:
  proxy:
    api_base: https://api.openai.com/v1
    api_key_env: OPENAI_API_KEY
  models:
    allowed:
      - gpt-4o-mini
```

The **default model name** (`gpt-4o-mini`) belongs in workspace config
(`defaults.model` above), not in the infra manifest. Infra only describes the
endpoint and which env var holds the API key.

```yaml
# mas-workspace.yaml
defaults:
  model: gpt-4o-mini
infra_refs:
  - infra/llm-proxy.yaml
```

#### Infra bundle (library entry point)

A **named, versioned package** of one or more manifests.  Libraries register via
`mas.runtime.manifest_libraries` in `pyproject.toml`.  Reference by id:

```yaml
default_infra: standard:production   # user config
# or
infra_refs:
  - standard:ollama                 # local Ollama, no API key
```

OSS bundles (in `mas-library-standard`):

| Bundle | Includes | When to use |
|--------|----------|-------------|
| `standard:openai` | Direct OpenAI API | Single manifest |
| `standard:ollama` | Local Ollama `:11434` | Offline / no key |
| `standard:production` | `standard:openai` | **Default for tutorials** |
| `standard:development` | `standard:ollama` | Local dev |

List installed bundles:

```bash
mas-runtime list-bundles
```

**Internal / team libraries** (e.g. Claris) ship in separate repos
(`mas-library-claris`) with `claris:*` bundle ids — not in this OSS tree.

#### Inline URL (quickest smoke test)

No YAML — pass a URL directly:

```bash
mas-runtime run-agent agent.yaml --infra-ref http://localhost:11434/v1 -q "Hello"
mas-ctl run-mas mas.yaml --infra-ref http://localhost:11434/v1 -q "Hello"
```

`localhost` → `kind: LLMLocal` (Ollama).  Other hosts → `kind: LLMProxy`.

#### Resolution order (summary)

1. CLI `--infra-ref` (repeatable; merged left-to-right)
2. `mas-workspace.yaml` `infra_refs` / per-tool `infra:` keys
3. `~/.mas/config.yaml` `default_infra`
4. Legacy `~/.config/mas/infra/default.yaml`
5. **No config** → `mas-runtime` uses built-in `mock` flavour (offline tutorials)

### 2d — Data and trace cache directories

| Path | Contents |
|------|----------|
| `labs_dir` | Experiment trees: `<name>/<scenario>/itemN/rN/` with `traces/events.jsonl` |
| `cache_dir/traces/` | Content-addressed trace store (symlinked from experiment `traces/`) |
| `cache_dir/artifacts/` | Pipeline / benchmark step cache (`mas-lab` `data-cache`) |
| `cache_dir/agents/` | Agent-level caches (e.g. web-search snippets) |
| `runs_dir` | Per-run session artefacts from CLI interactive mode |

Override without editing YAML:

```bash
export MAS_LABS_ROOT=~/my-labs
export MAS_TRACE_CACHE=~/my-cache/traces
export MAS_DATA_CACHE=~/my-cache/artifacts
mas-lab config   # confirm effective paths
```

Tutorial **scenario YAMLs** (`demo/scenario.yaml`) record commands and expected
output for CI — run offline checks with:

```bash
pytest tests/tutorials/test_scenario_commands.py -v
# Live LLM steps (optional):
TUTORIAL_ONLINE=1 pytest tests/tutorials/test_scenario_commands.py -v -k tuto-01
```

---

## Step 3 — Wire an LLM endpoint (quick start)

Pick one:

**A — OSS OpenAI** (needs `OPENAI_API_KEY` in `.env`):

```yaml
# ~/.mas/config.yaml
default_infra: standard:production
```

**B — Local Ollama** (no key):

```yaml
default_infra: standard:development
```

**C — Inline URL** (no config file):

```bash
mas-runtime run-agent docs/tutorials/01-building-an-agent/agent.yaml \
  --infra-ref http://localhost:11434/v1 -q "Hello"
```

**D — Offline / CI** (no network):

```bash
mas-runtime run-agent docs/tutorials/01-building-an-agent/agent.yaml \
  --flavour mock -q "What is 2+2?"
```

---

## Step 4 — Set your API key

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

## Step 5 — Common errors

### `command not found: mas-runtime`

direnv is not activated, or the venv was not created yet:

```bash
# From the mas-lab checkout root:
ls .venv/bin/mas-lab        # confirm venv exists
direnv status               # confirm direnv is hooked and allowed
eval "$(direnv hook zsh)"   # re-hook if missing from ~/.zshrc
direnv allow
```

### `401` from the endpoint

`OPENAI_API_KEY` is not set, or `api_base` points to the wrong URL.  Check:

```bash
printenv OPENAI_API_KEY
cat ~/.mas/config.yaml      # default_infra bundle
mas-runtime list-bundles    # installed bundles
# If using a project file:
grep api_base infra/llm-proxy.yaml
```

### Wrong experiment / trace path

Benchmark outputs moved from `~/.mas-lab/labs/` to `~/.mas/labs/` when user
config is present.  Run `mas-lab config` to see the effective `labs root` and
`trace-cache` paths before grepping `events.jsonl`.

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
