"""Sizes the broker and its CLIs both enforce (ADR 0039, 0069). Standard library only."""

MAX_FOOTAGE_BYTES = 200 * 1024 * 1024  # an input clip: a larger file is the wrong one (ADR 0039)
MAX_TRANSFER_ITEMS = 100  # inputs or job ids per /inputs/upload-urls or /results/download-urls call
