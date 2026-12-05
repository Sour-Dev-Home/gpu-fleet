"""Sizes the broker and its CLIs both enforce (ADR 0039, 0069). Standard library only."""

MAX_FOOTAGE_BYTES = 200 * 1024 * 1024  # an input clip: a larger file is the wrong one (ADR 0039)
MAX_TRANSFER_ITEMS = 100  # inputs or job ids per /inputs/upload-urls or /results/download-urls call
# inputs/footage/ expires 14 days after a write (infra/aws/fleet/main.tf). A footage input written less than this
# many days ago is left alone (a job enqueued now still has at least this long); an older one is deleted and
# re-uploaded so its clock restarts (ADR 0069, decision A).
FOOTAGE_REFRESH_DAYS = 7
