"""Run the Insights command."""

import sys

from orch.errors import addon_main

from .cli import main

sys.exit(addon_main(main))
