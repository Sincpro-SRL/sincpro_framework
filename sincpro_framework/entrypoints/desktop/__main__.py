"""`python -m sincpro_framework.entrypoints.desktop`: the command line of `delivery`, which no customer has."""

import sys

from sincpro_framework.entrypoints.desktop.delivery.entrypoint.command_line import main

if __name__ == "__main__":
    sys.exit(main())
