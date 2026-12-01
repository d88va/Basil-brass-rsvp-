"""Format the final headcount email. Facts are computed from the database, never by the model."""
from __future__ import annotations

import json
from typing import Dict, List


def final_body(guests: List[Dict], total: int) -> str:
    lines = [f"{g['guest_id']} | {g['final_status']} | {g['final_seats'] or 0}" for g in guests]
    diet: Dict[str, int] = {}
    for g in guests:
        if g["final_status"] == "ATTENDING":
            for k, v in json.loads(g["dietary"] or "{}").items():
                diet[k] = diet.get(k, 0) + int(v)
    lines += ["", f"Total headcount (including plus-ones): {total}", "", "Dietary requirements:"]
    lines += [f"{k}: {v}" for k, v in sorted(diet.items())] or ["None reported"]
    return "\n".join(lines)
