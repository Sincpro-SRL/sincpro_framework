"""`RestGateway`: the use cases of the buses as REST, on FastAPI — one `APIRouter` per bounded
context, one OpenAPI document for generated and hand-written routes together. The `[rest]` extra.

    api = RestGateway([billing, sales])                      # only what a use case declares
    api = RestGateway([billing], profile=Profile.RPC)        # every use case, RPC over HTTP
    api = RestGateway([billing], prefix="/api")              # /api/billing/...
    api.group(billing, version="v1")                         # /api/v1/billing/...

    api.run()                                                # to try it; a deployment serves:
    app = api.app()                                          # or, full control:
    app = FastAPI(separate_input_output_schemas=False)
    install_problem_handlers(app)
    app.include_router(api.router(billing, exclude=[CommandIssueInvoice]))
    assert api.verify(app) == []

Context: the routes, the app and what they break together are the wire's
(`adapters.rest.wire`); `Catalog.wrap` is refused: it decorates the dictionary-in call this
wire never makes.
"""

from collections.abc import Iterable, Mapping
from datetime import timedelta
from functools import partial
from typing import TYPE_CHECKING, Any, ClassVar

from sincpro_framework.bounded_context import BoundedContext
from sincpro_framework.entrypoints.adapters.rest import exceptions
from sincpro_framework.entrypoints.adapters.rest.wire import (
    RestWire,
    app_problems,
    fastapi_app,
    joined_router,
    operation_extra,
    problem_responses,
)
from sincpro_framework.entrypoints.domain.bindings import RestBinding
from sincpro_framework.entrypoints.domain.layers import Wrapper
from sincpro_framework.entrypoints.domain.resources import route_parts
from sincpro_framework.entrypoints.domain.surface import Exposure, Profile, Resolved
from sincpro_framework.entrypoints.entrypoint.client_contract import contract_of
from sincpro_framework.entrypoints.entrypoint.gateway import (
    DEFAULT_LAYERS,
    BoundedContexts,
    Gateway,
)
from sincpro_framework.entrypoints.infrastructure.changes import noticed_reads
from sincpro_framework.entrypoints.infrastructure.http import contract_route

if TYPE_CHECKING:
    from fastapi import APIRouter, FastAPI

    from sincpro_framework.data_layer.object_storage import ObjectStorage


class RestGateway(Gateway):
    """The REST gateway — the buses' surface as FastAPI's `APIRouter`s, or as a whole app.

    Context: a project publishes its use cases through this, and adds routes of its own beside
    them through `bus_call`; `verify(app)` checks the two together. What it builds is returned,
    never started, but by `run()`.

        api = RestGateway([billing]).group(billing, version="v1")
        app = api.app()                 # /v1/billing/..., /healthz, problems installed
        uvicorn.run(app)
    """

    wire: ClassVar[str | None] = "rest"

    def __init__(
        self,
        bounded_contexts: BoundedContexts | None = None,
        layers: Iterable[str] = DEFAULT_LAYERS,
        title: str = "sincpro",
        version: str = "1.0.0",
        profile: Profile = Profile.RESOURCE,
        exposure: Exposure | None = None,
        prefix: str = "",
        port: RestWire | None = None,
    ) -> None:
        """`Profile.RPC` publishes the catalog unless `exposure` says otherwise. Every route
        runs on its bus's async threads (`docs/core/async.md`).

            RestGateway([billing], prefix="/api")                   ->  /api/billing/invoices
            RestGateway([billing], port=MyWire(Profile.RESOURCE))   ->  over that wire

        `prefix` goes before every path a client calls: the use cases, the stream of changes, the
        files and the client contract. The probes, the metrics and the documentation are of the
        process, and stay at the root. `port` brings a wire of the project's own — a `RestWire`
        that derives, orders or names its routes its way; its profile and its prefix are then the
        gateway's, and the ones given here are unused.
        """
        self._wire = port or RestWire(profile, prefix)
        mode = exposure or (
            Exposure.CATALOG if self._wire.profile == Profile.RPC else Exposure.DECLARED
        )
        super().__init__(
            bounded_contexts,
            layers,
            title,
            version,
            exposure=mode,
            port=self._wire,
        )

    @property
    def profile(self) -> Profile:
        """`Profile.RESOURCE` — only what is declared — or `Profile.RPC` — every use case,
        RPC over HTTP."""
        return self._wire.profile

    def add(
        self,
        alias: str | BoundedContext,
        bounded_context: BoundedContext | None = None,
        include: Iterable[type | str] | None = None,
        exclude: Iterable[type | str] | None = None,
        wrap: Mapping[type | str, Wrapper] | None = None,
    ) -> "RestGateway":
        """`Gateway.add`, with `wrap` refused: a route validates the DTO once and calls the
        bus, never the dictionary-in run a wrapper decorates — an interceptor does that job.
        """
        if wrap:
            raise exceptions.ProgrammingError(
                "RestGateway: wrap decorates the dictionary-in call this wire never makes — "
                "the route validates the DTO once and calls the bus; use an interceptor"
            )
        super().add(alias, bounded_context, include, exclude)
        return self

    def route(self, target: type, spec: str) -> "RestGateway":
        """Publish `target` — a DTO or its handler — at a route of the project's, under its
        group's prefix; the path's `{name}`s are the DTO's fields. It wins over a resource's
        table and the decorator's route.

            api.route(QueryOrderSummary, "GET /orders/{id}/summary")

        The same as `@rest.get("/orders/{id}/summary")` on the DTO, written where the app is
        composed.
        """
        method, path = route_parts(spec)
        return self.bind(target, RestBinding(method=method, path=path))

    def find_problems(self) -> list[str]:
        """What this surface serves that a reader will not find, one sentence each — read at
        startup or printed by `routes`; nothing is refused.

        - A handler that answers several DTOs, each on a path derived from its name: a component
          (`EntityConversation`, an `Interaction`, `EntityReads`) served with `@rest()` instead of
          `@rest.resource(base)`.

            api.find_problems()
            ->  ["shop.OrderTalk answers 8 operations on paths derived from their names
                  (/post-order-message, /order-timeline, …): serve it at one base —
                  @rest.resource('/orders')"]
        """
        derived: dict[tuple[str, type], list[str]] = {}
        for resolved in self.surface():
            operation, binding = resolved.operation, resolved.binding
            if binding.resource is not None:
                continue
            if binding.path == self._wire.derive(operation, resolved.group).path:
                key = (operation.alias, operation.handler)
                derived.setdefault(key, []).append(binding.path or "")
        return [
            f"{alias}.{handler.__name__} answers {len(paths)} operations on paths derived from "
            f"their names ({', '.join(sorted(paths)[:2])}, …): serve it at one base — "
            "@rest.resource('/<records>')"
            for (alias, handler), paths in derived.items()
            if len(paths) > 1
        ]

    def _surface_of(
        self, bounded_context: BoundedContext | str | None, exclude: Iterable[type]
    ) -> list[Resolved[RestBinding]]:
        """The validated surface narrowed to one context — the bus or its alias, every one
        when `None` — without the Commands in `exclude`."""
        left_out = set(exclude)
        return [
            one
            for one in self.surface()
            if one.operation.command not in left_out
            and (
                bounded_context is None
                or one.operation.alias == bounded_context
                or one.operation.bounded_context is bounded_context
            )
        ]

    def routers(self) -> "dict[str, APIRouter]":
        """One `APIRouter` per bounded context, by alias — each with its group's prefix."""
        return self.build()

    def router(
        self,
        bounded_context: BoundedContext | str | None = None,
        exclude: Iterable[type] = (),
    ) -> "APIRouter":
        """The routes of one context — the bus or its alias — or of every one, with their
        prefixes; `exclude` leaves out the Commands a project answers with routes of its own.

            gateway.router("billing")         ->  APIRouter(prefix="/v1/billing")
            gateway.router()                  ->  one APIRouter including every context's
            gateway.router(billing, exclude=[CommandIssueInvoice])
            ->  billing's routes but POST /invoices, answered by a route of the project's
            gateway.router("shipping")        ->  ProgrammingError: no bus of this gateway

        A bus that has nothing exposed answers an empty router, not an error.
        """
        surface = self._surface_of(bounded_context, exclude)
        if (
            bounded_context is not None
            and not surface
            and not any(
                alias == bounded_context or catalog.bounded_context is bounded_context
                for alias, catalog in self.catalogs.items()
            )
        ):
            raise exceptions.ProgrammingError(
                f"router({bounded_context!r}): no bus of this gateway is {bounded_context!r}"
            )
        built = self._wire.build(surface)
        if bounded_context is not None and len(built) == 1:
            return next(iter(built.values()))
        return joined_router(built.values())

    def operation_extra(
        self, bounded_context: BoundedContext, command: type
    ) -> dict[str, Any]:
        """The module's `operation_extra`, reachable from the gateway a project holds."""
        return operation_extra(bounded_context, command)

    def problem_responses(
        self, bounded_context: BoundedContext, command: type
    ) -> dict[int | str, dict[str, Any]]:
        """The module's `problem_responses`, with no declared errors."""
        return problem_responses(bounded_context, command)

    def app(
        self,
        health_path: str | None = "/healthz",
        metrics_path: str | None = "/metrics",
        ready_path: str | None = "/readyz",
        contract_path: str | None = "/client-contract",
        files: "ObjectStorage | None" = None,
        files_path: str = "/files",
        public_path: str | None = "/media",
        changes_path: str | None = "/changes",
        changes_lasting: timedelta = timedelta(minutes=5),
        changes_topics_max: int | None = None,
        **fastapi_kwargs: Any,
    ) -> "FastAPI":
        """Every context's router in one FastAPI app, its problem handlers installed, the
        liveness check, the readiness check of `readiness`, each context's client contract at
        `{contract_path}/{alias}.json`, and — when the process's metrics are scraped
        (`PrometheusRecorder`) — the scrape at `metrics_path` (`wire.fastapi_app`).
        `fastapi_kwargs` go to `FastAPI(...)`.

            gateway.app()                     ->  FastAPI with /healthz, /readyz and every route
            gateway.app(health_path=None, docs_url=None)
            ->  no health check, no Swagger UI
            GET /client-contract/billing.json ->  what `export_client_contract` writes, its ETag
            gateway.app(files=storage)        ->  every `StoredFile` answered with its `url`,
                                                  served at `{files_path}/{token}`; uploads
                                                  taken at PUT `{files_path}/uploads/{id}`
            ObjectStorage(..., public_prefix="public/")
            ->  its public files served for good at `{public_path}/{key}` — or, with
                `public_base_url`, answered at the CDN's URL

        The stream of changes is served at `changes_path` when a published read answers a
        topic (`changes_route`): each topic the client names opened by its read as the caller,
        then their notices for `changes_lasting`, until `EventSource` reconnects. Any number of
        topics on one stream, unless `changes_topics_max` says how many.

        A `None` path serves nothing there. The gateway's `prefix` goes before the paths of the
        contract, the changes and the files, as before every use case's. With `files` — the `ObjectStorage`, with its
        secret, that the records' files are stored in — each record answer writes a file with
        a link to it, and `GET {files_path}/{token}` serves it (`files_route`, `FileLinks`);
        `PUT {files_path}/uploads/{id}` takes an upload by its publication's id (`upload_route`);
        and, when the storage has a `public_prefix`, `{public_path}/{key}` serves its public
        files with `ETag`, `Range` and a cache for good (`public_route`) — a `None`
        `public_path` serves none, for a CDN that reads the bucket itself.
        """
        prefix = self._wire.prefix
        app = fastapi_app(
            self._title,
            self._version,
            self.router(),
            self.is_healthy,
            health_path,
            metrics_path,
            self.readiness.answer,
            ready_path,
            **fastapi_kwargs,
        )
        if contract_path is not None:
            app.router.routes.append(
                contract_route(f"{prefix}{contract_path}", partial(contract_of, self))
            )
        noticed = noticed_reads(
            (one.operation.bounded_context, one.operation.command) for one in self.surface()
        )
        if changes_path is not None and noticed:
            from sincpro_framework.entrypoints.adapters.rest.changes import changes_route

            app.router.routes.append(
                changes_route(
                    f"{prefix}{changes_path}",
                    noticed,
                    {
                        one.operation.command: self._wire.name_of(one)
                        for one in self.surface()
                    },
                    changes_lasting,
                    changes_topics_max,
                )
            )
        if files is not None:
            from sincpro_framework.entrypoints.adapters.rest.files import (
                FileLinks,
                files_route,
                public_route,
                upload_route,
            )

            private = f"{prefix}{files_path}"
            public = (
                f"{prefix}{public_path}"
                if files.public.prefix is not None and public_path is not None
                else None
            )
            app.router.routes.append(files_route(private, files))
            app.router.routes.append(upload_route(private, files))
            if public is not None:
                app.router.routes.append(public_route(public, files))
            app.add_middleware(FileLinks, path=private, storage=files, public_path=public)
        return app

    def run(self, host: str = "127.0.0.1", port: int = 8080, **uvicorn_kwargs: Any) -> None:
        """Serve `app()` with uvicorn until it is stopped — to try a service. A deployment serves
        `app()` with its own server and its own number of processes.

            gateway.run(port=8000, log_level="warning")
        """
        import uvicorn

        uvicorn.run(self.app(), host=host, port=port, **uvicorn_kwargs)

    def verify(self, app: "FastAPI | None" = None) -> list[str]:
        """Every reason the surface would be refused — and, given `app`, what its routes break
        together, generated and hand-written (`wire.app_problems`).

            gateway.verify()                  ->  []  (the surface alone)
            gateway.verify(gateway.app())     ->  []
            gateway.verify(<app with a route of its own on POST /v1/billing/invoices>)
            ->  ["rest: POST /v1/billing/invoices answered twice — ... and issue_by_hand"]

        1. What `Gateway.verify` finds in the surface; no `app`, that is all.
        Final: with what the app breaks after it, each problem once, in the order found.
        """
        problems = super().verify()
        if app is None:
            return problems
        return list(dict.fromkeys([*problems, *app_problems(app)]))
