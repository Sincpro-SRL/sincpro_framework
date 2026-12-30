"""What each process of the payments system runs: a replica of the web, or the worker of its queue — each
with its test environment beside it, all of them on one Redis.

    python -m tests.test_environment.payments_entrypoint     PAYMENTS_ROLE=web | worker
"""

import asyncio
import os

from faststream.redis import RedisBroker

from sincpro_framework.data_layer.store.adapters.redis import RedisKeyValue
from sincpro_framework.entrypoints import QueueGateway
from sincpro_framework.event_driven.adapters.faststream import FastStreamQueue
from sincpro_framework.test_environment import (
    DataPolicy,
    EnvironmentTarget,
    TestEnvironmentServer,
)

from .declared_environment import declare_environment
from .payments_application import NOTIFICATIONS_CHANNEL, build_application, production_app


def main() -> None:
    redis_url = os.environ["PAYMENTS_REDIS"]
    is_web = os.environ["PAYMENTS_ROLE"] == "web"
    outgoing = (
        FastStreamQueue(
            RedisBroker(redis_url), channel_of=lambda message: NOTIFICATIONS_CHANNEL
        ).start()
        if is_web
        else None
    )
    application = build_application(os.environ["PAYMENTS_DATABASE"], outgoing)
    target = EnvironmentTarget(os.environ["SINCPRO_TEST_TARGET"])
    is_staging = target is EnvironmentTarget.STAGING
    runs_functions = target in (
        EnvironmentTarget.LOCAL,
        EnvironmentTarget.CONTINUOUS_INTEGRATION,
    )
    environment = declare_environment(
        application,
        target,
        DataPolicy.PRESERVE_EXISTING_DATA if is_staging else DataPolicy.CLEAN_AFTER_EACH_TEST,
        storage=RedisKeyValue.from_url(redis_url),
        allows_python_functions=runs_functions,
    )
    server = TestEnvironmentServer(environment, "payments")
    if is_web:
        server.serve(production_app(application))
        return

    async def work() -> None:
        broker = RedisBroker(redis_url)
        QueueGateway(broker, [application.notifications]).build()
        await broker.start()
        server.start()
        await asyncio.Event().wait()

    asyncio.run(work())


if __name__ == "__main__":
    main()
