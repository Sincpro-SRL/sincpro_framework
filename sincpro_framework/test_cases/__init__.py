"""Test cases: behaviour written once — its Given/When/Then in the test's docstring — and proved
through every entrypoint its use cases are published on, as one test case of a test suite.

    from sincpro_framework.test_cases import Client, ProblemError, clients

    CLIENTS = clients([payments], [api, mcp], sends=[CommandCollect])      # direct · rest · mcp

    @pytest.mark.test_case(id="COB-01", suite="collections")
    @pytest.mark.parametrize("client", CLIENTS, ids=str)
    def test_the_counter_collects_the_oldest_dues_first(client: Client):
        \"\"\"Given a member with 3 dues owed
        When the counter collects 2
        Then the 2 oldest are covered\"\"\"
        answer = client(CommandCollect(member_id="M-1", dues=2), ResponseCollect, counter)
        assert answer.covered == 2

    # conftest.py — the marker, one id per test, id/suite/steps in the JUnit report
    pytest_plugins = ("sincpro_framework.test_cases.plugin",)

A test case is deterministic when what it depends on is: its data set up through the clients,
never inserted by hand; time from a `ManualClock`; outbound HTTP a double (`ScriptedHttp`) or a
recording; a broker delivered in order (`RecordingQueue`) — `sincpro_framework.runtime.testing`.

    clients.py      Client, BusClient, RestClient, RpcClient, McpClient, and `clients` — which ones a
                    test case runs through
    steps.py        Step, StepKind, `steps_of` — the Given/When/Then of a docstring
    plugin.py       the pytest plugin: the `test_case` marker and the report's properties
    exceptions.py   ProblemError — the use case answered a failure
"""

from sincpro_framework.test_cases.clients import (
    BusClient,
    Client,
    McpClient,
    RestClient,
    RpcClient,
    clients,
)
from sincpro_framework.test_cases.exceptions import ProblemError
from sincpro_framework.test_cases.steps import Step, StepKind, steps_of

__all__ = [
    "BusClient",
    "Client",
    "McpClient",
    "ProblemError",
    "RestClient",
    "RpcClient",
    "Step",
    "StepKind",
    "clients",
    "steps_of",
]
