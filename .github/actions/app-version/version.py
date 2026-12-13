"""One calendar date per app delivery. A job may finish after UTC midnight."""
from datetime import date, datetime, timezone
import sys

today = datetime.now(timezone.utc).date()
try:
    chosen = today if len(sys.argv) == 1 else date(*map(int, sys.argv[1].split(".")))
    version = f"{chosen.year}.{chosen.month}.{chosen.day}"
    if chosen > today or chosen.year < 1000 or sys.argv[1:] not in ([], [version]):
        raise ValueError
except (ValueError, TypeError, OverflowError):
    print("Expected a real UTC date in YYYY.M.D format, no later than today.", file=sys.stderr)
    sys.exit(2)

print(f"version={version}")
