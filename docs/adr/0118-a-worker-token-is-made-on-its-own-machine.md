# 0118. A worker token is made on its own machine; only its hash comes to the desktop

**Status:** Accepted (maintainer, 2026-12-19)
**Date:** 2026-12-19
**Amends:** [0058](0058-registry-script.md) (`registry.ps1 add` can take the hash instead of reading the desktop's vault)

## Context
`registry.ps1 add` (ADR 0058) reads the new token from the desktop's `fleet` vault and hashes it, so every token had to
be made on the desktop and then carried to the machine that uses it. The laptop that runs agent jobs (ADR 0117) has
its own `fleet` vault. Making its token there and moving only the hash means the secret never crosses machines, a
chat or the network; the hash is not secret (ADR 0029).

## Decision
`registry.ps1 add <name> -Sha256 <hex>` registers one name by the SHA-256 that `new-worker-token.ps1` printed on the
worker's machine. The desktop's vault is not read for that name. The hash must be exactly 64 lower-case hex characters
(what `new-worker-token.ps1` prints), it is refused if any live entry already carries it, and `-Sha256` takes exactly
one name. Everything else is as in ADR 0058: the registry is built from the served version, and only a plan that
changes nothing but the registry version passes.

## Consequences
- A machine with its own vault makes and keeps its own token; revoking it is unchanged (`registry.ps1 remove`).
- The desktop can no longer check that a hash belongs to a token that exists anywhere: a mistyped hash registers a
  name no worker can use. The cost is one failed worker start, fixed by `remove` and `add` again.

## Trade-offs
| Chosen | Rejected | What we give up | Revisit when |
|---|---|---|---|
| Register by hash; the token stays on the worker's machine | Make the token on the desktop and copy it to the worker's vault | The desktop can't check that a hash belongs to a real token | A mistyped hash costs more than one failed worker start |
