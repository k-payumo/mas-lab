# Security Policy

## Supported versions

Security fixes are applied to the latest release on the `main` branch.

| Version | Supported |
| --- | --- |
| latest on `main` | yes |
| older tagged releases | best effort |

## Reporting a vulnerability

**Please do not report security vulnerabilities through public GitHub issues.**

Report vulnerabilities privately via [GitHub Security Advisories](https://github.com/outshift-open/mas-lab/security/advisories/new)
for this repository.

Include:

- A description of the vulnerability and its impact
- Steps to reproduce
- Affected components (package, file, or CLI command)
- Suggested remediation, if known

We aim to acknowledge reports within five business days.

## Secrets and credentials

MAS Lab configuration uses environment variable **names** (for example
`api_key_env: OPENAI_API_KEY`), not inline secret values. Never commit API
keys, tokens, or private keys to the repository.

## Dependency updates

Keep workspace dependencies current via `uv.lock`. Report supply-chain concerns
through the private advisory process above.
