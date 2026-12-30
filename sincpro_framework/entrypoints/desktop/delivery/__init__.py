"""What takes a project to its customers: checked, built, tested and released.

    python -m sincpro_framework.entrypoints.desktop check
    python -m sincpro_framework.entrypoints.desktop build
    python -m sincpro_framework.entrypoints.desktop test
    python -m sincpro_framework.entrypoints.desktop release --channel beta

Context: it runs on the machines of the developers and of their CI. `build` leaves this package out
of the program, as it does with everything that tests, so no customer has it.
"""
