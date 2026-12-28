"""Who hears every start of the process: what `start_listeners.subscribe(listener)` adds to."""

from sincpro_framework.bus_pipeline.listeners import Listeners

start_listeners: Listeners = Listeners()
"""The starts of every bus of this process."""
