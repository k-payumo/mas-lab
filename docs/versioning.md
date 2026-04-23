# Versioning Strategy - MAS Framework

This document explains the unified versioning strategy for the MAS Framework ecosystem.

## Version Format

We follow [Semantic Versioning](https://semver.org/) with PEP 440-compliant local version identifiers.
A single version number applies to all components in the monorepo (`agent-runtime`, `mas-ctl`, `mas-lab`, `cognitive-mas`).

- **Release versions**: `MAJOR.MINOR.PATCH` (e.g., `0.1.0`, `1.2.3`)
- **Release candidates**: `MAJOR.MINOR.PATCH-rcN` (e.g., `0.2.0-rc0`, `1.0.0-rc1`)
- **RC with commit SHA** (local builds): `MAJOR.MINOR.PATCH-rcN+gSHA` (e.g., `0.2.0-rc0+ga3f5c21`)

## Single Source of Truth

The unified version is stored in the **`VERSION`** file at the repository root.
All `pyproject.toml` files are automatically synchronized to this version using the `scripts/version_manager.py` tool.

## Versioning Rules

### Release Candidates (RC)

**Purpose**: Pre-release versions for testing before final release.

**Build artifacts**:
- **Include commit SHA** in local package versions (for traceability)
- **Tagged as pre-release** when pushed to GitHub

**When to use**:
- During development iterations before stable release
- When testing integration between components
- For stakeholder preview builds

**Bumping RC versions**:
```bash
# Increment RC number: rc0 -> rc1
task version-bump-rc

# Or manually
python3 scripts/version_manager.py bump rc
```

### Final Releases

**Purpose**: Stable, production-ready versions.

**Build artifacts**:
- **NO commit SHA** in package version: `0.1.0` (clean)
- **Tagged as release** in GitHub Releases

**When to use**:
- When features are stable and validated
- For consumers to install via pip/apt
- For production Docker deployments

**Bumping final versions**:
```bash
# Remove RC, increment minor: 0.1.0-rc0 -> 0.2.0
task version-bump-minor

# Remove RC, increment major: 0.1.0-rc0 -> 1.0.0
task version-bump-major

# Or manually
python3 scripts/version_manager.py bump minor
```

## Version Management Commands

### Check Version

```bash
# Get base version from VERSION file
task version
# Output: 0.1.0

# Get full version with commit SHA (if RC)
task version-full
# Output: 0.1.0-rc0+ga3f5c21
```

### Bump Version

```bash
# Increment RC: rc0 -> rc1
task version-bump-rc

# Finalize to next minor version: 0.1.0-rc0 -> 0.2.0
task version-bump-minor

# Finalize to next major version: 0.1.0-rc0 -> 1.0.0
task version-bump-major
```

### Set Specific Version

```bash
# Set exact version across all packages
task version-set -- 0.3.0-rc1
```
