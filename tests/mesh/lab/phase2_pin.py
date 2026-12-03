"""Resolve a lab selection exclusively against the reviewed public artifact pins."""

import json
from pathlib import Path

MESH = Path(__file__).resolve().parents[1]
PINS = {"qualified": "phase2-candidate.json", "wakeup": "phase2-wakeup-candidate.json"}


def selected(private):
    selection = private / "phase2-profile"
    # Historical v0.2 lab directories predate explicit candidate selection.
    name = selection.read_text().strip() if selection.exists() else "qualified"
    return json.loads((MESH / PINS[name]).read_bytes())
