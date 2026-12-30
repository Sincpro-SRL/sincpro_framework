"""The backend of a program, in Python, on the customer's machine: its folders and its settings, the copy
and the migrations of its data, its backups, its API and its screens, and what it says to the window.

    from sincpro_framework.entrypoints.desktop import DesktopApplication, DesktopDatabase

Context: a project imports it from `sincpro_framework.entrypoints.desktop`. The window, which opens it and closes it,
is `runtime/`; what builds and tests the whole program is `delivery/`, and nothing here knows it.
"""
