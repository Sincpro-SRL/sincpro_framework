"""What takes a project to its customers: checked, built, tested and released.

    python -m sincpro_framework.desktop check
    python -m sincpro_framework.desktop build
    python -m sincpro_framework.desktop test
    python -m sincpro_framework.desktop release --channel beta

Context: it runs on the machines of the developers and of their CI. `build` leaves this package out
of the program, as it does with everything that tests, so no customer has it.
"""
