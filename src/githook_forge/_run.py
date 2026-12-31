"""Entry point used by the trampolines. Adds the package's parent directory to
sys.path without exporting PYTHONPATH to hooks and units."""
import sys
from pathlib import Path

if __name__ == "__main__":
    here = Path(__file__).resolve().parent
    # running a script puts its own folder on sys.path; replace it with the parent
    sys.path[0] = str(here.parent)
    from githook_forge.cli import main
    sys.exit(main())
