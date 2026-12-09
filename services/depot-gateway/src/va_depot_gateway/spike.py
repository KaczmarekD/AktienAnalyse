"""``python -m va_depot_gateway.spike``: der Spike an der DKB (D9.5a), siehe
``va_depot_gateway.entrypoints.spike``."""

import sys

from va_depot_gateway.entrypoints.spike import main

if __name__ == "__main__":
    sys.exit(main())
