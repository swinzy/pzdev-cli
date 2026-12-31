import sys

if sys.version_info < (3, 11):
    sys.exit("pz-dev needs Python 3.11 or later; this is %d.%d." % sys.version_info[:2])

import pzserver
from pzdev import __version__

# Before 1.0 a new middle number of pz-server may break its library. packaging/pz-dev.spec has the same range.
if pzserver.__version__.split(".")[:2] != ["0", "2"]:
    sys.exit(f"pz-dev {__version__} needs pz-server 0.2, but found {pzserver.__version__}.")

from pzdev.cli import run

if __name__ == "__main__":
    run()
