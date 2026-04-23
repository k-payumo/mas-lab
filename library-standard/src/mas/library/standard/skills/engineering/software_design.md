---
name: "software_design_principles"
description: "Core software design principles to guide architecture and implementation decisions."
version: "1.0.0"
category: "engineering"
tags: ["design", "architecture", "solid", "patterns"]
---

# Software Design Principles

## SOLID Principles

- **S**ingle Responsibility — a class/module should have one reason to change.
- **O**pen/Closed — open for extension, closed for modification.
- **L**iskov Substitution — subtypes must be substitutable for base types.
- **I**nterface Segregation — prefer small, focused interfaces.
- **D**ependency Inversion — depend on abstractions, not concretions.

## Key Patterns

### Separation of Concerns
Keep infrastructure code (I/O, persistence) separate from business logic. Use contracts/interfaces as boundaries.

### Composition over Inheritance
Prefer composing smaller objects/plugins rather than deep class hierarchies.

### Fail Fast
Validate at boundaries; raise explicit errors early rather than propagating corrupt state.

### Immutability by Default
Use frozen/immutable data structures for configuration and messages between agents.

## When to Apply

- Before designing a new module: map responsibilities to single classes
- During code review: check for violation of SRP or tight coupling
- When adding a feature: determine if an extension point exists or needs creation
