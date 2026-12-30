"""What a project writes: the exposure it declares on its use cases (`@rest`, `@rpc`, `@grpc`,
`@mcp`, `@queue`, `@internal`), the workers that run its loops (`Process`, `Poll`), and each
wire's gateway — the services (`Gateway`, `Catalog`, `ScalarExecution`) composed with the wire's
adapter (`rest`, `rpc`, `grpc`, `mcp`, `queue`, `fastapi`, `aws_lambda`). And what is asked of the
gateways of a service: its contract for a client, its routes, where each operation runs and the map of
its architecture."""
