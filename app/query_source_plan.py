"""Private operator plan for retired query sources; no embedded phone numbers."""
from __future__ import annotations

import hashlib
import json
from pathlib import Path
import re


def read_query_source_plan(directory):
    path = Path(directory) / "query-source-plan.json"
    if not path.exists():
        return frozenset(), "absent"
    raw = path.read_bytes()
    if len(raw) > 32768:
        raise ValueError("Invalid query source plan")
    try:
        data = json.loads(raw)
        if (not isinstance(data, dict) or set(data) != {"schema_version", "primary_account_ids", "retired_account_ids"}
                or type(data["schema_version"]) is not int or data["schema_version"] != 1):
            raise ValueError
        groups = []
        for name in ("primary_account_ids", "retired_account_ids"):
            rows = data[name]
            if (not isinstance(rows, list) or len(rows) > 100
                    or any(not isinstance(row, str) or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_-]{0,79}", row) for row in rows)
                    or len(set(rows)) != len(rows)):
                raise ValueError
            groups.append(frozenset(rows))
        if groups[0] & groups[1]:
            raise ValueError
    except (KeyError, TypeError, ValueError):
        # A broken private plan must fail visibly instead of quietly dropping
        # the retired source codes which the previous valid plan preserved.
        raise ValueError("Invalid query source plan") from None
    return groups[1], hashlib.sha256(raw).hexdigest()
