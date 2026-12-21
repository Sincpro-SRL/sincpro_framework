"""A typed Python client of a service, generated from the contract it exports.

    python -m sincpro_framework.entrypoints export-client-contract app.http:gateways contracts
    python -m sincpro_framework.service_client contracts/billing.contract.json --out clients

    from clients.billing_client import BillingClient, CommandOpenAccount

    billing = BillingClient("https://billing.qa.example.bo")
    billing.open_account(CommandOpenAccount(member_name="Ana"))    ->  ResponseOpenAccount

    client.py       ServiceClient — how a call travels and what a failure raises;
                    OperationGroup — the operations that go under one name
    exceptions.py   OperationFailed, with the service's Problem
    generation.py   client_source, write_client, client_is_current
    types.py        a contract's schemas as Python classes
    names.py        the names of a generated module

Context: a package of its own at the root — it reads a contract, and nothing of the framework
imports it. `docs/entrypoints/python-client.md`.
"""

from sincpro_framework.service_client.client import OperationGroup, ServiceClient
from sincpro_framework.service_client.exceptions import OperationFailed

__all__ = ["OperationFailed", "OperationGroup", "ServiceClient"]
