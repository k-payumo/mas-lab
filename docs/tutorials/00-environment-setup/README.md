# Tutorial 0 — Environment Setup, Infra, and Secrets

> **Packages:** `mas-runtime`, `mas-ctl`, `mas-lab`
> **Time:** ~15 min
> **Goal:** Make commands work without `uv run` prefix, understand infra manifests and secret wiring, and run a first validation with a LiteLLM proxy configuration.

---

## Why this tutorial exists

A common first-run confusion is:

1. `uv sync` succeeds
2. `mas-runtime ...` returns `command not found`
3. `uv run mas-runtime ...` works
4. First LLM call fails with `401` because `OPENAI_API_KEY` is not set

All of that is expected if `.venv/bin` is not on your shell `PATH`, or if the API key variable is missing.

---

## Step 1 — Bootstrap from source checkout

From the repository root:

```bash
uv sync --all-packages
export PATH="$PWD/.venv/bin:$PATH"
```

Verify command discovery:

```bash
command -v mas-runtime
command -v mas-ctl
command -v mas-lab
```

If these commands return paths under `.venv/bin`, you can run CLIs directly without `uv run`.

Note: if you open a new terminal, re-run the `export PATH=...` command.

---

## Step 2 — Understand the 4-layer model

Use this mental model for configuration:

1. Agent manifest (`agent.yaml`): what the agent does
2. Flavour (`flavours/*.yaml`): runtime posture and deployment mode (no infra refs)
3. Infrastructure references (`mas-workspace.yaml` `infra_refs` or CLI `--infra-ref`): which infra manifests to load
4. Infrastructure manifests (`infra/*.yaml`): proxy/tool provider endpoints and mappings
5. Secrets (`OPENAI_API_KEY`, etc.): secret values only, never committed

Rule of thumb:

- Non-secret config goes in YAML manifests
- Secret values stay in environment variables (or an external secrets backend)

---

## Step 3 — Wire a model endpoint and your API key

The runtime needs to know two things to call an LLM:

1. **Where** to send the request (`api_base`) — any OpenAI-compatible endpoint
2. **Which env var** holds the key (`api_key_env`) — the runtime reads the value from your shell

### 3a — Install a global workspace bundle (recommended)

Use the ready-made sample bundle shipped in this repository:

```bash
mkdir -p ~/.mas
cp examples/sample-workspace/mas-workspace.yaml ~/.mas/mas-workspace.yaml
cp -R examples/sample-workspace/infra ~/.mas/
```

Then edit `~/.mas/infra/llm-proxy.yaml` and set your endpoint:

- Direct OpenAI: `https://api.openai.com/v1`
- Local Ollama: `http://localhost:11434/v1`
- Team proxy: your OpenAI-compatible proxy URL

The runtime automatically picks up `~/.mas/mas-workspace.yaml` as a global
fallback when no project-local `mas-workspace.yaml` is found.

**Per-project override**: if a project needs a different endpoint, create
`mas-workspace.yaml` at the repository root — it takes precedence over the
global one.

### 3b — Set the secret in your shell only

**Never write the token value in a YAML file or commit it.**
Set it in your shell (or in `.env.local` which is gitignored):

```bash
export OPENAI_API_KEY=sk-...        # or your team key
```

To avoid exporting it on every shell start, add it to a gitignored `.env.local`
at the repository root:

```
OPENAI_API_KEY=sk-...
```

Then load it once:

```bash
source .env.local
```

The `.env.local` file is already listed in `.gitignore` — it will not be committed.

### 3c — Quick verification

```bash
printenv OPENAI_API_KEY >/dev/null && echo "key set" || echo "key missing"
mas-runtime validate docs/tutorials/01-building-an-agent/agent.yaml
```

Validation does not call the LLM — it only parses the manifest. A missing key
only fails at runtime (first LLM call → `401`).

---

## Step 4 — Decode the two common errors

### Error A: `zsh: command not found: mas-runtime`

Cause: `.venv/bin` not on `PATH`.

```bash
export PATH="$PWD/.venv/bin:$PATH"
```

### Error B: `401` from the endpoint

Cause: `OPENAI_API_KEY` not exported in the current shell.

```bash
export OPENAI_API_KEY=sk-...
# or: source .env.local
```

---

## Minimal smoke run

```bash
cd docs/tutorials/01-building-an-agent
mas-runtime validate agent.yaml
mas-runtime run-agent agent.yaml -q "What is the capital of France?"
```

If this still fails with auth after exporting the key, double-check the
`api_base` URL in your `infra/llm-proxy.yaml`.

---

## Next

Continue with [Tutorial 1](../01-building-an-agent/).
