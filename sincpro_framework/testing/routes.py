"""`testing_routes`: a server's test environment over HTTP — for a browser test, a QA run, an AI
agent, or a Python test of another process — mounted by the project, where it decides.

    # entrypoints/rest.py — the project's
    if settings.testing_routes:                         never in production
        app.include_router(testing_routes(environment))

    POST /testing/reset                    every table and store empty, no flow         204
    GET  /testing/seeds                    the seeds there are                          ["three_members_with_dues", …]
    POST /testing/seeds/{name}             run one; what it created                     {"maria": "0192…"}
    GET  /testing/flows/{correlation_id}   what each use case of that request did       FlowRecord.as_json()
    GET  /testing/invariants               the rules that do not hold                   {"broken": {}}
    GET  /testing/stores/{bus}/{section}   what a bus's store holds for that section    {"sincpro:…": {…}}

Context: these routes reset and fill a database, so they are mounted on purpose and only where
that is wanted — a local server, a QA environment. Building them starts recording the server's
flows: a request that sends `x-correlation-id` runs under it, so the caller reads back what it
set going — a Playwright test sets the header on its context, and every request of the screen
lands in one flow.
"""

from typing import TYPE_CHECKING, Any

from sincpro_framework.context import StoreSection
from sincpro_framework.testing.target import declared_test_target

if TYPE_CHECKING:
    from sincpro_framework.testing.environment import TestEnvironment


def testing_routes(environment: "TestEnvironment", prefix: str = "/testing") -> Any:
    """A FastAPI `APIRouter` with the test environment's routes under `prefix`; the server's
    flows are recorded from now on. Refused unless `SINCPRO_TEST_TARGET` declares where the
    tests run: a server never told it is a test target never mounts routes that reset it."""
    try:
        from fastapi import APIRouter, Response  # pyright: ignore[reportMissingImports]
        from fastapi.encoders import (  # pyright: ignore[reportMissingImports]
            jsonable_encoder,
        )
    except ImportError as error:
        raise ImportError(
            "the testing routes need FastAPI: pip install 'sincpro-framework[fastapi]'"
        ) from error

    declared_test_target()
    environment.recorder.start()
    router = APIRouter(prefix=prefix, tags=["testing"])

    @router.post("/reset", status_code=204)
    def reset() -> Response:
        environment.reset()
        return Response(status_code=204)

    @router.get("/seeds")
    def seeds() -> list[str]:
        return environment.seeds.names()

    @router.post("/seeds/{name}")
    def seed(name: str) -> Any:
        return jsonable_encoder(environment.seed(name))

    @router.get("/flows/{correlation_id}")
    def flow(correlation_id: str) -> Any:
        return jsonable_encoder(environment.flow(correlation_id).as_json())

    @router.get("/invariants")
    def invariants() -> Any:
        return jsonable_encoder({"broken": environment.broken_invariants()})

    @router.get("/stores/{bus}/{section}")
    def store(bus: str, section: StoreSection) -> Any:
        return jsonable_encoder(
            environment.bus(bus).store(section).contents(),
            custom_encoder={bytes: lambda value: value.decode("utf-8", "backslashreplace")},
        )

    return router


testing_routes.__test__ = False  # pyright: ignore[reportFunctionMemberAccess]
"""Not a test: its name starts like one, and a test module that imports it would be collected."""
