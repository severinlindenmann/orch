"""Run the Insights command."""

import sys

from .cli import main

try:
    code = main()
except OSError as e:  # a full disk ends in the core's plain sentence, anything else goes on (ORCH-5423)
    from orch.errors import addon_failed

    code = addon_failed(e)
sys.exit(code)
