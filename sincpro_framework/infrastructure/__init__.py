"""Infrastructure: what is not functional, and supports the core and the plugins alike.

    infrastructure.rate_limiter       at most so many calls in a window of time
    infrastructure.circuit_breaker    stop calling a dependency that fails, and try it again later
    infrastructure.retry              how many times what failed is run again, and after how long
    infrastructure.http_client        a client for each service this one depends on
    infrastructure.transport          the mechanics of gRPC and HTTP
    infrastructure.aws                the one way every AWS adapter gets its client
    infrastructure.child_process      a process that ends with the service that started it

Without one of these an application does the same: slower, weaker or more exposed. It is not
`common`, which is small, is used by everybody and knows nobody.
"""
