"""Round-robin owner assignment with persisted rotation state, so the
rotation survives restarts and stays fair across deploys."""
import json
from pathlib import Path

from app import config


class RoundRobin:
    def __init__(self, state_path: Path | None = None):
        self.state_path = state_path or (config.STATE_DIR / "round_robin.json")

    def next_owner(self, owners: list[str]) -> str:
        if not owners:
            return ""
        index = 0
        if self.state_path.exists():
            try:
                index = json.loads(self.state_path.read_text())["index"]
            except (json.JSONDecodeError, KeyError):
                index = 0
        owner = owners[index % len(owners)]
        self.state_path.parent.mkdir(parents=True, exist_ok=True)
        self.state_path.write_text(json.dumps({"index": (index + 1) % len(owners)}))
        return owner
