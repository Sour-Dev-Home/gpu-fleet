# fleet-segment

Places scene borders in a long Metaphor video from the voice lines, the EVT timing and the picture, so the description pipeline gets one scene per span (ADR 0048). It reads the mod's script-table export and writes its outputs next to the footage.

Setup: `uv sync --extra transcribe`. The `fleet-segment` commands are added in later tasks of the plan. All outputs stay in the footage folder.
