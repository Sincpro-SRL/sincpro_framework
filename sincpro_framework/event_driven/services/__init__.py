"""The operations behind what a project holds: `EventPublication` puts a message into a queue, now or later, and
`EventDispatch` hands an event to the buses that hear it."""
