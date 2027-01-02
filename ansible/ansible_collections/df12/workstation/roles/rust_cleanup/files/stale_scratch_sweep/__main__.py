"""Entry point: ``python3 -I -B <this directory> [options]``."""

import sys

from scratch_sweep.cli import main

sys.exit(main(sys.argv[1:]))
