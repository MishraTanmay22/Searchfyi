"""Initialize SQLite database, ingest all verified datasets, and geocode lending partners."""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from searchfyi.ingest import sync_all_data


def main() -> None:
    parser = argparse.ArgumentParser(description="Initialize Searchfyi SQLite DB and sync sources.")
    parser.add_argument("--refresh", action="store_true", help="Force live re-fetch from external APIs.")
    parser.add_argument("--geocode", action="store_true", help="Fetch missing OpenStreetMap Nominatim geocodes for partners.")
    args = parser.parse_args()

    result = sync_all_data(force_refresh=args.refresh, geocode_missing=args.geocode)
    print("Searchfyi Sync Complete:")
    print(f"  Total raw imported: {result['total_raw']}")
    print(f"  Deduplicated merged: {result['deduped']}")
    print(f"  Final opportunities: {result['total_opportunities']}")
    print(f"  Lending partners: {result['total_partners']}")
    print("  Per-source counts:", result["sources"])


if __name__ == "__main__":
    main()
