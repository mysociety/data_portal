"""
Support the original checkout command alongside python -m mysoc_catalogue.
"""

from __future__ import annotations

import sys
from pathlib import Path

if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    from mysoc_catalogue.__main__ import main

    main()
