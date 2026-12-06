import sys
from pathlib import Path

# Allow ``pytest backend/tests`` from the repository root to import ``src``.
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
