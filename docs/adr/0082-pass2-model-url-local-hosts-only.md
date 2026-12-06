# 0082. Pass 2 sends frames and dialogue only to a local model host unless told otherwise

**Status:** Accepted (the maintainer, 2026-12-05: "approve adr 0082")
**Date:** 2026-12-05
**Builds on:** the data-class rule in `CLAUDE.md` and GLOSSARY.md ("Data class"): copyrighted footage, and the
`derived` text made from it, stay on the maintainer's machines. Found by the final review of `feat/pass2-v2` (M12).

## Context
`fleet-pass2 bible` and `fleet-pass2 spike run` take `--ollama-url` and send that model frames from the footage plus
script-table dialogue. Nothing checked the URL: a typo, a pasted example or an old config could send copyrighted
frames to a host on the internet, against the rule above. The model is meant to run on the PC or the homelab.

## Decision
- Both commands accept `--ollama-url` only for a host on the maintainer's machines or LAN: `localhost`, a `*.local`
  name, a loopback or link-local address (IPv4 or IPv6), or an RFC 1918 IPv4 address.
- Any other host is refused before any work starts, unless the run also passes `--allow-remote-model`.
- The check reads the URL's host as written; it does not resolve names. A bare LAN name (`gpu-box`) or an IPv6
  private address (`fc00::/7`) needs the flag.

## Consequences
- An accidental remote URL fails fast with a message naming the flag.
- Using a model on a rented or cloud GPU is still possible, but it is a deliberate, visible choice on the command line.

## Trade-offs
| Chosen | Rejected | What we give up | Revisit when |
|---|---|---|---|
| Allow-list of local host forms, explicit flag for the rest | No check | One extra flag for a deliberate remote model | A remote model becomes the normal path (then it belongs in config with its own data-class review) |
| Check the host as written | Resolve the name and check the address | Bare LAN names need the flag | Bare LAN names become common in the runbook |
| IPv4 private ranges only | Also allow IPv6 ULA (`fc00::/7`) | IPv6-only LAN hosts need the flag | The homelab moves to IPv6 addressing |

## Alternatives considered
- **Resolve DNS and allow private addresses:** catches more LAN names, but a name can resolve differently later
  (DNS rebinding), so the check would be weaker than it looks.
- **Only warn:** a warning scrolls past in a long run; the frames would already be sent.
