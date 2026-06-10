# Changelog

All notable changes to this project will be documented in this file.
The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.1.0/).

## [Unreleased]

### Changed

- Open-source defaults now use public endpoints (`standard:openai`, `standard:ollama`)
- Removed Outshift/Claris-specific infra bundles and `mas-lab oxp` CLI from OSS tree
  (moved to proprietary extensions, not part of this open-source repository)
- Added `NOTICE`, `CONTRIBUTING.md`, `SECURITY.md`, and `CODE_OF_CONDUCT.md`
- Expanded CI to include `library-standard` tests and Python 3.10 + 3.13 matrix
- Updated README for public GitHub/PyPI consumption

## [0.1.0] — 2026-04-23

### Added

- Initial open-source release of MAS Lab
- `mas-runtime`: agent runtime with contracts, plugins, design patterns, and hook plane
- `mas-ctl`: MAS orchestration controller with workflow engine and topology support
- `mas-library-standard`: reusable tools, skills, prompts, and flavour configurations
- `mas-lab-core`: shared contracts, telemetry, and schemas
- `mas-lab-bench`: benchmark engine with pipeline execution, plots, and validation
- `mas-lab`: meta-package installing all core components
- Tutorials: Building an Agent, Creating a MAS, Analysis & Pipelines
- GitHub Actions workflows for testing and publishing
