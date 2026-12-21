"""`testing_routes`: a server's test environment over HTTP — for a browser test, a QA run, an AI
agent, or a Python test of another process — mounted by the project in its testing entrypoint.

    # entrypoints/testing.py — the app QA and CI run; the production app never imports it
    app = production_app()
    app.include_router(testing_routes(environment))

    POST /testing/reset                          every table and store empty, no flow     204
    GET  /testing/seeds                          the seeds there are                      ["three_members_with_dues", …]
    POST /testing/seeds/{name}                   run one; what it created                 {"maria": "0192…"}
    GET  /testing/flows/{correlation_id}         what each use case of that request did   FlowRecord.as_json()
    GET  /testing/invariants                     the rules that do not hold               {"broken": {}}
    GET  /testing/exposure                       what each bus exposes, by name           {"billing": {"watched": […], …}}
    GET  /testing/stores/{bus}/{section}         an exposed store's contents              {"sincpro:…": {…}}
    GET  /testing/records/{bus}/{entity}/{id}    an exposed record, by its repository     {"id": …, "member_name": "Ana"}
    POST /testing/probes/{name}                  an exposed probe, its arguments as JSON  what it answers

Context: these routes reset and fill a database, so they are mounted on purpose and only where
that is wanted — a local server, a QA environment — and refused without `SINCPRO_TEST_TARGET`.
On `qa` and `staging` they are refused without `SINCPRO_TEST_TOKEN` too, and wherever it is set
every request presents it in `x-sincpro-test-token`, or is answered 401.
What they show of the service is only what its `TestExposure`s name: anything else answers 404,
naming what is exposed; what fails inside one answers 500 with the error. Building them starts
recording the server's flows: a request that sends `x-correlation-id` runs under it, so the
caller reads back what it set going.
"""

import hmac
from typing import TYPE_CHECKING, Any

from sincpro_framework.context import StoreSection
from sincpro_framework.sincpro_logger import logger
from sincpro_framework.testing.exceptions import NotExposed
from sincpro_framework.testing.exposure import json_values
from sincpro_framework.testing.target import (
    TEST_TOKEN_HEADER,
    TEST_TOKEN_VARIABLE,
    declared_test_token,
)

if TYPE_CHECKING:
    from sincpro_framework.testing.environment import TestEnvironment


def testing_routes(environment: "TestEnvironment", prefix: str = "/testing") -> Any:
    """A FastAPI `APIRouter` with the test environment's routes under `prefix`; the server's
    flows are recorded from now on. Refused unless `SINCPRO_TEST_TARGET` declares where the
    tests run: a server never told it is a test target never mounts routes that reset it. On
    `qa` and `staging`, refused without a `SINCPRO_TEST_TOKEN` too."""
    try:
        from fastapi import (  # pyright: ignore[reportMissingImports]
            APIRouter,
            Body,
            Depends,
            Header,
            HTTPException,
            Response,
        )
        from fastapi.encoders import (  # pyright: ignore[reportMissingImports]
            jsonable_encoder,
        )
        from fastapi.responses import JSONResponse  # pyright: ignore[reportMissingImports]
    except ImportError as error:
        raise ImportError(
            "the testing routes need FastAPI: pip install 'sincpro-framework[fastapi]'"
        ) from error

    token = declared_test_token()

    def presenting_the_token(presented: str = Header("", alias=TEST_TOKEN_HEADER)) -> None:
        if token and not hmac.compare_digest(presented.encode(), token.encode()):
            raise HTTPException(
                401,
                f"the testing routes take the server's {TEST_TOKEN_VARIABLE} in the "
                f"{TEST_TOKEN_HEADER} header",
            )

    environment.recorder.start()
    router = APIRouter(
        prefix=prefix, tags=["testing"], dependencies=[Depends(presenting_the_token)]
    )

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
        return json_values(environment.flow(correlation_id).as_json())

    @router.get("/invariants")
    def invariants() -> Any:
        return json_values({"broken": environment.broken_invariants()})

    def refused(error: NotExposed) -> Any:
        return JSONResponse({"detail": str(error)}, status_code=404)

    def failed(piece: str, error: Exception) -> Any:
        logger.exception(f"{piece} failed for a test")
        detail = f"{piece} failed: {type(error).__name__}: {error}"
        return JSONResponse({"detail": detail}, status_code=500)

    @router.get("/exposure")
    def exposure() -> Any:
        return {name: one.described() for name, one in environment.exposures.items()}

    @router.get("/stores/{bus}/{section}")
    def store(bus: str, section: StoreSection) -> Any:
        try:
            return json_values(environment.exposed_store(bus, section))
        except NotExposed as error:
            return refused(error)
        except Exception as error:
            return failed(f"the {section.value} store of {bus}", error)

    @router.get("/records/{bus}/{entity}/{identity}")
    def record(bus: str, entity: str, identity: str) -> Any:
        try:
            return json_values(environment.exposure(bus).record(entity, identity))
        except NotExposed as error:
            return refused(error)
        except Exception as error:
            return failed(f"{entity} {identity} of {bus}", error)

    @router.post("/probes/{name}")
    def probe(name: str, arguments: dict[str, Any] = Body(default_factory=dict)) -> Any:
        try:
            return environment.probe(name, arguments)
        except NotExposed as error:
            return refused(error)
        except Exception as error:
            return failed(f"the probe {name}", error)

    return router


testing_routes.__test__ = False  # pyright: ignore[reportFunctionMemberAccess]
"""Not a test: its name starts like one, and a test module that imports it would be collected."""
