# Settings

A settings shape declares a service's configuration. A source supplies values and the
framework resolves the configured cascade and converts values to that shape. Treat
configuration as a dependency. Pass secrets through the configured secret sources.

## Configuration follows deployment ownership

The same package may connect to different databases in development and production. A typed settings shape expresses what the service needs. Sources and their precedence express who supplies it in this deployment. To diagnose a surprising value, trace its source and override order before changing the code that consumes it.

The process can have shared defaults while a bounded context selects its own domain
database, context store or provider. Keep context and storage topology in the composition
root so a Feature can continue addressing its dependencies by role as deployment changes.

## Resolve a context's settings

Declare a shared shape with `SincproConfig`, extend it with the context's fields, and
compose those shapes in the service settings. `build_config_obj(Shape, file, path)` resolves
a shape at a dotted path. A context section can override values inherited from its parent.
Environment substitutions and configured sources provide values at deployment. Resolve
the settings once in composition and pass the context's typed result through
`add_dependency("settings", ...)`.

Inspect the effective settings and their source when diagnosing unexpected configuration.
Keep confidential values out of discovery, logs and propagated execution values. See
[settings implementation](../../sincpro_framework/settings/) and [context stores](context.md#store-selection).
