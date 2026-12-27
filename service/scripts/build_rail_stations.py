"""Writes the train station list the bus API uses to say which station a stop
is near. Reads the web map's station data; re-run it when that changes.

    uv run python scripts/build_rail_stations.py
"""

import json
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SOURCES = ("geometry.json", "vline-geometry.json")
DEST = ROOT / "service" / "src" / "traintracker" / "bus" / "rail_stations.json"


def main() -> None:
    stations = {}
    for name in SOURCES:
        for s in json.loads((ROOT / "web" / "src" / "data" / name).read_text())["stations"]:
            stations.setdefault(s["id"], [re.sub(r"( Railway)? Station\b.*", "", s["name"]).strip(), round(s["lat"], 5), round(s["lon"], 5)])
    rows = ",\n".join(json.dumps(row) for row in sorted(stations.values()))
    DEST.write_text(f"[\n{rows}\n]\n")
    print(f"wrote {len(stations)} stations")


if __name__ == "__main__":
    main()
