# A throwaway stand-in for a homelab worker VM (ADR 0037), for the `ansible-e2e` CI job: Debian 13 with systemd
# and sshd, like the cloud image the VMs boot from. The playbook runs against it over SSH, unchanged.
# Only what a cloud image already has is installed here; everything else is the playbook's job (that is the test).
# NEVER push or publish this image: sshd's host keys are generated at build time and baked into it.
FROM debian:trixie@sha256:3cda3ca472ce45507a5109c6a3907093e24d9ae67d55954c9a07a45665dafba2

# Unpinned on purpose: the base is digest-pinned, and the target should match what a cloud image gets from trixie today.
# hadolint ignore=DL3008
RUN apt-get update \
    && DEBIAN_FRONTEND=noninteractive apt-get install -y --no-install-recommends \
        ca-certificates iproute2 openssh-server python3 sudo systemd systemd-sysv \
    && rm -rf /var/lib/apt/lists/* \
    # A cloud image ships with empty package lists too; the base role must cope (PR #74).
    && useradd --create-home --shell /bin/bash ansible \
    && echo 'ansible ALL=(ALL) NOPASSWD:ALL' > /etc/sudoers.d/ansible \
    && chmod 0440 /etc/sudoers.d/ansible \
    && install -d -m 0700 -o ansible -g ansible ~ansible/.ssh

# The public key is put in the ansible user's .ssh/authorized_keys at run time (docker exec): no key is in the image.
STOPSIGNAL SIGRTMIN+3
# No USER: systemd must be PID 1, as root; a throwaway CI target. Trivy's DS-0002 is ignored for this file in
# .trivyignore.yaml (the inline `# trivy:ignore:` form does not work for this whole-file check).
CMD ["/sbin/init"]
