---
name: "code_review_guidelines"
description: "Guidelines for performing thorough and constructive code reviews."
version: "1.0.0"
category: "engineering"
tags: ["code-review", "quality", "collaboration"]
---

# Code Review Guidelines

## Reviewer Checklist

### Correctness
- [ ] Does the code do what the description claims?
- [ ] Are edge cases handled (empty input, null, overflow)?
- [ ] Are errors caught and surfaced appropriately?

### Design
- [ ] Is the change scoped appropriately (single responsibility)?
- [ ] Are new abstractions justified, or does simpler code exist?
- [ ] Does this change align with existing architectural patterns?

### Security
- [ ] Are external inputs validated before use?
- [ ] Are secrets/credentials absent from code and logs?
- [ ] Are file/system operations path-safe (no directory traversal)?

### Observability
- [ ] Are key decisions and errors logged at appropriate levels?
- [ ] Are new code paths covered by tests?

## Feedback Tone

- Distinguish **blocking** issues (must fix) from **suggestions** (optional).
- Explain *why*, not just *what* to change.
- Link to docs or examples when requesting a pattern change.
- Acknowledge good decisions explicitly.

## Common Pitfalls to Flag

- Mutable default arguments (`def f(items=[])`)
- Broad `except Exception` without re-raise
- Business logic leaking into I/O layers
- Missing `__all__` in public module APIs
