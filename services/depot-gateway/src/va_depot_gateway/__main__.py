"""``python -m va_depot_gateway``: depot-gateway als eigener Dienst (D8.3)."""

import sys

from va_depot_gateway.entrypoints.service import main

if __name__ == "__main__":
    sys.exit(main())
