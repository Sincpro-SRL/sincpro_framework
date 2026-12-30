"""What a consumer's test suite needs from the framework: doubles for dependencies, a queue
that records what was published, an identity to act as, the contracts an adapter proves itself
by, and checks that verify the import graph, the layers and — for a team that wants it — each
context's settings.

To test whole flows — on the real database, across several services, through a browser — start with
`python -m sincpro_framework.test_environment guide` instead: this package is for one unit at a time.

    with override_dependencies(sales, partner_lookup=FakePartnerLookup()):    # a double
        sales(CommandCreateContact(name="Ana"))

    with fresh_context():                                                   # a test of its own
        billing(CommandRate(currency="USD"))

    with granting("billing.invoice.issue"):                                  # be someone
        billing(CommandIssueInvoice(invoice_id="F-1"))

    class TestRedisKeyValue(KeyValueStoreContract):                        # prove an adapter
        def make_store(self): return RedisKeyValue(fakeredis.FakeRedis())

    def test_architecture():                                                 # a CI guard
        assert import_cycles("my_sdk") == [] and layer_violations("my_sdk") == []
        assert unregistered_dependencies(sales) == {}
"""

from .analysis.architecture import (
    ImportCycle,
    LayerViolation,
    import_cycles,
    layer_violations,
)
from .analysis.settings_scope import SettingsScopeViolation, settings_scope_violations
from .contracts.api_key_store import ApiKeyStoreContract
from .contracts.auth_provider import AuthProviderContract
from .contracts.caching_strategies import CodecContract, EvictionContract, FreshnessContract
from .contracts.computed_fields import ComputedFieldsContract
from .contracts.exchange_rates import ExchangeRatesContract
from .contracts.extension import ExtensionContract
from .contracts.grant_store import GrantStoreContract
from .contracts.hosted_context import HostedContextContract
from .contracts.idempotency_records import IdempotencyRecordsContract
from .contracts.key_value_store import KeyValueStoreContract
from .contracts.notice_channel import NoticeChannelContract
from .contracts.object_store import ObjectStoreContract
from .contracts.queue import QueueContract
from .contracts.recorder import RecorderContract
from .contracts.refresh_tokens import RefreshTokensContract
from .contracts.revocations import RevocationsContract
from .contracts.session_attributes import SessionAttributesContract
from .contracts.tenancy import (
    MembershipsContract,
    TenantCatalogContract,
    TenantIsolationContract,
)
from .contracts.token_source import TokenSourceContract
from .doubles.auth import RecordingProvider, granting, signed_token
from .doubles.clock import ManualClock
from .doubles.context import fresh_context
from .doubles.dependencies import override_dependencies, unregistered_dependencies
from .doubles.events import RecordingQueue
from .doubles.http import ScriptedHttp
from .doubles.token_endpoint import FakeResource, FakeTokenEndpoint

__all__ = [
    "ApiKeyStoreContract",
    "AuthProviderContract",
    "RefreshTokensContract",
    "CodecContract",
    "ComputedFieldsContract",
    "EvictionContract",
    "ExchangeRatesContract",
    "ExtensionContract",
    "GrantStoreContract",
    "HostedContextContract",
    "MembershipsContract",
    "TenantCatalogContract",
    "TenantIsolationContract",
    "FreshnessContract",
    "IdempotencyRecordsContract",
    "ImportCycle",
    "KeyValueStoreContract",
    "NoticeChannelContract",
    "LayerViolation",
    "ManualClock",
    "ObjectStoreContract",
    "QueueContract",
    "RecorderContract",
    "RecordingProvider",
    "RecordingQueue",
    "RevocationsContract",
    "SessionAttributesContract",
    "ScriptedHttp",
    "TokenSourceContract",
    "FakeResource",
    "FakeTokenEndpoint",
    "SettingsScopeViolation",
    "fresh_context",
    "granting",
    "signed_token",
    "import_cycles",
    "layer_violations",
    "override_dependencies",
    "settings_scope_violations",
    "unregistered_dependencies",
]
