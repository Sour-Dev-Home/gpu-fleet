"""One way to swap a finished file in."""

import os
import time
from pathlib import Path

TRIES = 5


def replace(src: Path, dst: Path) -> None:
    """os.replace, which Windows refuses while a virus scanner or the indexer has either file open. A few short tries
    (1 s in all) outlast that; a hold that stays is still an error, and the old file is untouched."""
    for attempt in range(1, TRIES + 1):
        try:
            os.replace(src, dst)
            return
        except PermissionError:
            if attempt == TRIES:
                raise
            time.sleep(0.1 * attempt)
