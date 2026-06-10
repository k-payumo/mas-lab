# User-Level Configuration

MAS runtime now supports automatic discovery of user-level configuration from `~/.config/mas/`.

## Quick Start

### 1. Create user config directory

```bash
mkdir -p ~/.config/mas/infra
```

### 2. Create default infra manifest

```bash
cat > ~/.config/mas/infra/default.yaml <<EOF
apiVersion: infra/v1
kind: LLMProxy

metadata:
  name: my-default-llm

spec:
  proxy:
    api_base: https://api.openai.com/v1
    api_key_env: OPENAI_API_KEY

  defaults:
    llm: gpt-4o-mini
EOF
```

### 3. Set API key

```bash
export OPENAI_API_KEY=sk-...
```

### 4. Run without --infra-ref

```bash
# Automatically uses ~/.config/mas/infra/default.yaml
mas-runtime run-agent -q "What is 2+2?"
```

## Configuration Discovery

The runtime searches for infra manifests in this order:

1. **CLI flag**: `--infra-ref <path>`
2. **User default**: `~/.config/mas/infra/default.yaml` (if no CLI flag)
3. **Legacy fallback**: `~/.mas/infra/default.yaml`

### Resolution Rules

When resolving an infra reference (e.g., `--infra-ref llm-proxy.yaml`):

1. **Workspace libraries** — Check `mas-workspace.yaml` `manifest_libraries`
2. **Package-bundled libs** — Auto-registered Python packages
3. **User config** — `~/.config/mas/infra/{ref}` or `~/.mas/infra/{ref}`
4. **Relative path** — Resolve from manifest directory

### Examples

```bash
# Auto-discover user default
mas-runtime run-agent -q "Hello"
# → Uses ~/.config/mas/infra/default.yaml

# Named user config
mas-runtime run-agent --infra-ref ollama.yaml -q "Hello"
# → Resolves to ~/.config/mas/infra/ollama.yaml

# Workspace-relative
mas-runtime run-agent --infra-ref infra/llm-proxy.yaml -q "Hello"
# → Resolves to <workspace>/infra/llm-proxy.yaml

# Absolute path
mas-runtime run-agent --infra-ref /path/to/config.yaml -q "Hello"
```

## Example Configurations

### OpenAI

```yaml
apiVersion: infra/v1
kind: LLMProxy

metadata:
  name: openai

spec:
  proxy:
    api_base: https://api.openai.com/v1
    api_key_env: OPENAI_API_KEY

  defaults:
    llm: gpt-4o-mini
```

### Ollama (Local)

```yaml
apiVersion: infra/v1
kind: LLMLocal

metadata:
  name: ollama

spec:
  server:
    api_base: http://localhost:11434/v1

  defaults:
    llm: llama3.3

  models:
    available:
      - llama3.3
      - mistral
      - codellama
```

### Outshift Corporate Proxy

```yaml
apiVersion: infra/v1
kind: LLMProxy

metadata:
  name: outshift-proxy

spec:
  proxy:
    api_base: https://api.openai.com/v1
    api_key_env: OPENAI_API_KEY

  defaults:
    llm: azure/gpt-4o-mini
```

## Benefits

✅ **No --infra-ref needed** — Just run `mas-runtime run-agent -q "..."`  
✅ **Portable configs** — Same config works across all projects  
✅ **Easy switching** — Create multiple configs (default.yaml, ollama.yaml, etc.)  
✅ **Override when needed** — CLI flags take precedence  

## Migration from Workspace Configs

If you have workspace-specific `infra/` directories:

1. **Keep workspace configs** — They still work with explicit `--infra-ref`
2. **Move common configs to user-level** — Reuse across projects
3. **Use both** — User config for defaults, workspace for project overrides

## Troubleshooting

### LLM unavailable error

**Cause**: No config found or API key not set.

**Fix**:

```bash
# 1. Create config
mkdir -p ~/.config/mas/infra
cat > ~/.config/mas/infra/default.yaml <<EOF
apiVersion: infra/v1
kind: LLMProxy
metadata:
  name: default
spec:
  proxy:
    api_base: https://api.openai.com/v1
    api_key_env: OPENAI_API_KEY
  defaults:
    llm: gpt-4o-mini
EOF

# 2. Set API key
export OPENAI_API_KEY=sk-...
```

### Config not loaded

**Debug**:

```bash
mas-runtime run-agent -q "Test" -vv 2>&1 | grep -i "user-level\|infra"
```

**Check**:

```bash
ls -la ~/.config/mas/infra/default.yaml
cat ~/.config/mas/infra/default.yaml
```

## See Also

- Complete user config guide: `~/.config/mas/README.md` (created after first use)
- [Infrastructure manifest spec](./infra-manifest.md)
- [Manifest resolution rules](./manifest-reference.md)
