#!/usr/bin/env bash
# Runs site.yml inside WSL; started by scripts/ansible-fleet.ps1, which passes the inputs in the environment
# (FLEET_HOMELAB_WORKERS, FLEET_BROKER_URL, FLEET_RESULTS_HOST, FLEET_WORKER_TOKEN_HOMELAB). Extra arguments go to
# ansible-playbook (--check --diff, --limit fleet-hl-1, ...).
set -euo pipefail
cd "$(dirname "$0")"
# `wsl.exe -e bash` is neither a login nor an interactive shell, so pipx's ~/.local/bin is not on PATH by itself.
export PATH="$HOME/.local/bin:$PATH"
# A Windows drive mounted in WSL is world-writable, and Ansible ignores an ansible.cfg found there by itself.
export ANSIBLE_CONFIG="$PWD/ansible.cfg"
# The role reads FLEET_WORKER_TOKEN; the vault names it per backend (Q139).
export FLEET_WORKER_TOKEN="${FLEET_WORKER_TOKEN_HOMELAB:?run through scripts/ansible-fleet.ps1}"
unset FLEET_WORKER_TOKEN_HOMELAB
# A throwaway agent: the key's passphrase is asked once per run, and the agent ends with the run.
exec ssh-agent bash -c 'ssh-add -q ~/.ssh/fleet_ed25519 && ansible-playbook site.yml "$@"' bash "$@"
