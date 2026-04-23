---
name: "debugging_methodology"
description: "Systematic debugging methodology for diagnosing and fixing software defects."
version: "1.0.0"
category: "engineering"
tags: ["debugging", "troubleshooting", "diagnosis"]
---

# Debugging Methodology

## Systematic Approach

1. **Reproduce** — establish a minimal, reliable reproduction case.
2. **Isolate** — narrow down the failure scope (bisect, comment out, unit test).
3. **Hypothesize** — form a concrete hypothesis about the root cause.
4. **Verify** — use assertions, logging, or step-through debugging to test the hypothesis.
5. **Fix** — apply the minimal change that addresses the root cause.
6. **Confirm** — re-run the reproduction case; add a regression test.

## Common Root Causes

| Symptom | Likely cause |
|---------|-------------|
| `None` / `AttributeError` | Missing null-guard or wrong object returned |
| Intermittent failure | Race condition or external state dependency |
| Works locally, fails in CI | Missing env var or path assumption |
| Performance regression | N+1 query, missing cache, or serialization in hot path |

## Tools

- **`pdb` / `ipdb`** — Python interactive debugger
- **Logging** — add `DEBUG`-level logs at decision points; remove afterward
- **`git bisect`** — binary-search commit history for the introducing change
- **Profiling** — `cProfile`, `py-spy` for CPU; `tracemalloc` for memory

## Checklist Before Escalating

- [ ] Can I reproduce it deterministically?
- [ ] Have I read the full stack trace, top to bottom?
- [ ] Have I checked recent commits (`git log --oneline -20`)?
- [ ] Have I verified the input data / environment state?
