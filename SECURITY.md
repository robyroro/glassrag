# Security policy

## Supported versions

rag-engine is at 0.9.0, an early release. Security fixes are made on the main branch and go into
the next release; older releases are not patched.

## Reporting a vulnerability

Please report vulnerabilities privately using GitHub's private vulnerability reporting for this
repository ("Report a vulnerability" under the Security tab) once the repository is public. Do not
open a public issue.

Include the affected version or commit, a description of the impact, and steps or a proof of
concept to reproduce it. You can expect an acknowledgement within a few days and an assessment
with a remediation plan after that. Please give us reasonable time to fix the issue before public
disclosure.

## Scope

In scope: the Python package, CLI, REST API, Dockerfile and compose configuration in this
repository. Out of scope: vulnerabilities in third-party dependencies or models (report them
upstream; we will update affected dependencies), and issues that require an attacker to control
the server configuration.

## Security model

The threat model, implemented mitigations and known gaps are documented in
[docs/architecture/threat-model.md](docs/architecture/threat-model.md). In particular:

- document parsing is not sandboxed yet; ingest untrusted files in a constrained environment;
- prompt-level defenses against injected instructions reduce but do not eliminate risk; never act
  automatically on model output;
- the API must be protected with API keys before it is reachable by anyone other than you.
