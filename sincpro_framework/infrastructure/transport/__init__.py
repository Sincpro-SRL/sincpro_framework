"""The mechanics of a technology, exposing nothing — what the entrypoints and remote execution both
stand on.

    transport.grpc       a gRPC server, health, request context and credentials in metadata

Context: an entrypoint publishes a contract to others; remote execution holds a codebase whole
across machines. Neither imports the other, and this package imports neither — only the
application layer. A module here imports its library at module level: importing it is already
"I want to speak this technology".
"""
