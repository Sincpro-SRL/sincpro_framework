"""What observability needs to know, as data. No backend imported here.

Two things every backend asks for and used to resolve on its own: **who is
emitting** (``ObservabilityIdentity``) and **whether a backend came up**
(``ComponentStatus``). Resolving them once, here, is what stops the GlitchTip
release and the Tempo ``service.name`` from drifting apart.

    identity = ObservabilityIdentity(artifact="registry.example.com/team/sincpro-odoo:18.5.0")
    identity.service_name      ->  "sincpro-odoo"
    identity.service_version   ->  "18.5.0"
    identity.release           ->  "registry.example.com/team/sincpro-odoo:18.5.0"
    on("installed")            ->  ComponentStatus(active=True, state="on",
                                                   reason="installed")
"""

import importlib.metadata
import inspect
import os
from enum import StrEnum
from functools import cache
from importlib.metadata import distribution, packages_distributions
from importlib.util import find_spec
from pathlib import Path
from typing import Iterator, Mapping
from urllib.parse import unquote

from sincpro_framework.settings import framework_settings
from sincpro_framework.sincpro_abstractions import (
    DataTransferObject,
    ImmutableDataTransferObject,
)

UNKNOWN = "unknown"
TENANT = "tenant"
"""The key the tenant goes by — on a resource, a metric, a log line."""
FRAMEWORK_ARTIFACT = "sincpro-framework"
DEFAULT_BUS = "sincpro_framework"

OUTCOME = "sincpro.outcome"
"""How a run ended — `ok`, or the failure's kind — the same key on the metrics, the span, the
log line and GlitchTip."""
OK = "ok"
FAULT = "sincpro.fault"
"""Whether the run's failure is a problem of the service — `"true"` — or an answer its caller
was meant to get, `"false"` (`common.failures.is_fault`): what an alert reads, while `OUTCOME`
still says what happened."""


class ComponentState(StrEnum):
    """Whether a signal of the framework goes out: asked for and running, not asked for, or asked for
    and not possible."""

    OFF = "off"
    ON = "on"
    FAILED = "failed"


_distributions: Mapping[str, list[str]] | None = None


class ObservabilityIdentity(ImmutableDataTransferObject):
    """Who is emitting: the deployed artifact, its version, and the bus inside it."""

    artifact: str = UNKNOWN
    version: str = ""
    bounded_context: str = DEFAULT_BUS

    def _split(self) -> tuple[str, str]:
        """Name and version out of a release, read as an image reference or ``name@version``.

        1. A version given apart (a library's) is used as it is.
        2. ``@``: a digest (``@sha256:…``) is dropped; anything else is the version.
        3. ``:`` after the last ``/`` is the tag; one before it is a registry's port.
        """
        artifact, version = self.artifact, self.version
        if version:
            return artifact, version
        if "@" in artifact:
            artifact, after = artifact.rsplit("@", 1)
            if ":" not in after:
                return artifact, after
        colon = artifact.rfind(":")
        if colon > artifact.rfind("/"):
            return artifact[:colon], artifact[colon + 1 :]
        return artifact, ""

    @property
    def service(self) -> str:
        """The artifact without its version or its registry — stable across releases.
        `APP_RELEASE` arrives whole, often as an image reference
        (`registry.example.com/team/sincpro-odoo:18.5.0-rc2`, used verbatim for the GlitchTip
        release): the name is `sincpro-odoo`. A library comes as name and version apart."""
        return self._split()[0].rsplit("/", 1)[-1]

    @property
    def service_name(self) -> str:
        """Tempo ``service.name`` and the logs' ``service_name``: the artifact, stable across
        releases — ``sincpro-siat-soap``, ``sincpro_odoo_mcp`` out of
        ``registry.digitalocean.com/sincpro/sincpro_odoo_mcp:0.8.0``.

        Context: the version and the bus used to be part of it
        (``sincpro-siat-soap:8.0.4:siat-soap-sdk``), so every release and every bounded
        context was a service of its own. The version is ``service.version`` now and the
        bus is ``sincpro.context`` and the span's ``context/DTO`` name. Only when no
        artifact resolves does the bus stand in, so buses stay separable. Values are never
        normalized: ``-`` stays ``-``.
        """
        return self.service if self.artifact != UNKNOWN else self.bounded_context

    @property
    def release(self) -> str:
        """GlitchTip release: literally ``APP_RELEASE``, or ``distribution:version``.

        The bus is not part of it — two buses of one deployment ship the same
        release and are told apart by the ``sincpro.instance`` tag. Only when there
        is no artifact at all does the bus stand in, so events stay separable.
        """
        artifact = self.artifact if self.artifact != UNKNOWN else self.bounded_context
        return ":".join(part for part in (artifact, self.version) if part)

    @property
    def service_version(self) -> str:
        """The version out of the release — the image tag or what follows `@` — or the one a
        library gave apart; empty when none is known.

            "sincpro-odoo:18.5.0"  ->  "18.5.0"        "sincpro-odoo@sha256:ab…"  ->  ""
        """
        return self._split()[1]


def resource_attributes() -> dict[str, str]:
    """`OTEL_RESOURCE_ATTRIBUTES` as OpenTelemetry defines it: `key=value` pairs joined by
    commas, each part percent-decoded and stripped.

        OTEL_RESOURCE_ATTRIBUTES="tenant=acme, region=eu%2Dwest,broken,=x"
        resource_attributes()   ->  {"tenant": "acme", "region": "eu-west"}

    A part without `=` or with an empty key is skipped; a value may itself hold `=`.
    """
    declared: dict[str, str] = {}
    for pair in os.environ.get("OTEL_RESOURCE_ATTRIBUTES", "").split(","):
        if "=" not in pair:
            continue
        key, value = pair.split("=", 1)
        key, value = unquote(key).strip(), unquote(value).strip()
        if key:
            declared[key] = value
    return declared


def deployment_tenant() -> str:
    """The tenant the deployment serves: `TENANT`, else `tenant` in `OTEL_RESOURCE_ATTRIBUTES`
    (what a host such as Odoo sets); empty when neither says one."""
    try:
        declared = (getattr(framework_settings, "tenant", None) or "").strip()
    except Exception:
        declared = ""
    return declared or resource_attributes().get(TENANT, "")


def declared_exporters(value: str | None) -> set[str]:
    """`OTEL_TRACES_EXPORTER` / `OTEL_METRICS_EXPORTER` as OpenTelemetry defines them: a comma
    list (`otlp`, `prometheus`, `none`, `console`); empty when not set."""
    return {part.strip().lower() for part in (value or "").split(",") if part.strip()}


def otel_sdk_disabled() -> bool:
    """`OTEL_SDK_DISABLED=true`: no OpenTelemetry signal of the framework's own."""
    return bool(getattr(framework_settings, "otel_sdk_disabled", False))


def declared_resource_keys() -> set[str]:
    """The keys the deployment itself put in `OTEL_RESOURCE_ATTRIBUTES` — what it declares wins
    over what the framework derives (a host such as Odoo sets `tenant` there)."""
    declared = os.environ.get("OTEL_RESOURCE_ATTRIBUTES", "")
    return {pair.split("=", 1)[0].strip() for pair in declared.split(",") if "=" in pair}


def describing_attributes(identity: ObservabilityIdentity) -> dict[str, str]:
    """`service.version`, `release` and the deployment's `tenant` for a resource, leaving out
    what the deployment declared.

    Context: `Resource.create` puts explicit attributes over `OTEL_RESOURCE_ATTRIBUTES`; left
    in, a derived value would silently replace the one the operator chose.

        describing_attributes(ObservabilityIdentity(artifact="sincpro-odoo:18.5.0"))
            ->  {"service.version": "18.5.0", "release": "sincpro-odoo:18.5.0",
                 "tenant": "acme"}                                    # TENANT=acme
        OTEL_RESOURCE_ATTRIBUTES="tenant=acme"   ->  the same, without "tenant"

    An unknown artifact gives no `release`; no version, no `service.version`.
    """
    declared = declared_resource_keys()
    attributes: dict[str, str] = {}
    if identity.service_version and "service.version" not in declared:
        attributes["service.version"] = identity.service_version
    if identity.artifact != UNKNOWN and identity.release and "release" not in declared:
        attributes["release"] = identity.release
    deployed = deployment_tenant()
    if deployed and "tenant" not in declared:
        attributes["tenant"] = deployed
    return attributes


class ComponentStatus(DataTransferObject):
    """Whether one backend came up, and why not when it didn't."""

    active: bool = False
    state: ComponentState = ComponentState.OFF
    reason: str = "not_built"


class ObservabilityStatus(DataTransferObject):
    """Probe of both backends, read from ``framework.observability.status``."""

    sentry: ComponentStatus = ComponentStatus()
    otel: ComponentStatus = ComponentStatus()


def on(reason: str) -> ComponentStatus:
    """A backend that came up — `reason` says how (`installed`, `host`)."""
    return ComponentStatus(active=True, state=ComponentState.ON, reason=reason)


def off(reason: str) -> ComponentStatus:
    """A backend left down on purpose or for lack of something — `sdk_missing`,
    `no_endpoint` — not an error."""
    return ComponentStatus(active=False, state=ComponentState.OFF, reason=reason)


def failed(reason: str) -> ComponentStatus:
    """A backend that tried to come up and could not — `reason` says why."""
    return ComponentStatus(active=False, state=ComponentState.FAILED, reason=reason)


def failure_of(error: BaseException) -> ComponentStatus:
    """A `failed` status out of the exception that broke a backend's setup: its message, or
    its type when the message is empty, cut to 200 characters for a log line.

        failure_of(ConnectionError("refused"))
            ->  ComponentStatus(active=False, state="failed", reason="refused")
    """
    text = str(error).strip() or error.__class__.__name__
    if len(text) > 200:
        text = text[:197] + "..."
    return failed(text)


def installed_version(distribution: str) -> str:
    """Version of an installed distribution, or ``""`` when it is not one."""
    try:
        return importlib.metadata.version(distribution)
    except Exception:
        return ""


@cache
def framework_version() -> str:
    """Read once: it is asked on every span, and the metadata lookup behind it is not free."""
    return installed_version(FRAMEWORK_ARTIFACT) or UNKNOWN


def framework_identity(bounded_context: str = DEFAULT_BUS) -> ObservabilityIdentity:
    """Identity of errors raised by the framework itself, not by a bounded context.

    The bus is preserved so the event still says which one hit it; only the artifact and
    version change, because the bug belongs to the framework's release.
    """
    return ObservabilityIdentity(
        artifact=FRAMEWORK_ARTIFACT,
        version=framework_version(),
        bounded_context=bounded_context or DEFAULT_BUS,
    )


def _import_to_distribution() -> Mapping[str, list[str]]:
    """``packages_distributions()`` costs ~200ms and never changes within a process."""
    global _distributions
    if _distributions is None:
        try:
            _distributions = packages_distributions()
        except Exception:
            _distributions = {}
    return _distributions


def _ships_the_imported(artifact: str, top: str) -> bool:
    """Whether the ``top`` package Python actually imports is the one this distribution
    installed, and not a namesake.

    A distribution can ship a generic top-level name: ``caio`` installs a ``tests/``
    package, and from then on the mapping claims every project's own ``tests`` as caio's.
    Where the imported package really lives settles it. When either side cannot be
    located, the mapping is trusted as it was.
    """
    try:
        found = find_spec(top)
        if found is None:
            return True
        if found.submodule_search_locations:
            imported = Path(next(iter(found.submodule_search_locations)))
        elif found.origin:
            imported = Path(found.origin).parent
        else:
            return True
        installed = Path(str(distribution(artifact).locate_file(top)))
        return imported.resolve() == installed.resolve()
    except Exception:
        return True


def _from_deployment() -> tuple[str, str]:
    """``APP_RELEASE``, the Sincpro standard on services. The service case.

    Taken verbatim: it always ships with its version, so there is nothing to
    split — and nothing to mangle on a release that is not ``name:version``.
    ``OTEL_SERVICE_NAME`` only names the deployment when ``APP_RELEASE`` is absent.
    """
    release = (framework_settings.app_release or "").strip()
    if release:
        return release, ""
    return (framework_settings.otel_service_name or "").strip(), ""


def caller_module() -> str:
    """Module of the first frame outside the framework — whoever built the bus.

    Must be read while that frame is still on the stack (at ``BoundedContext``
    construction). Resolved later, from a request, the stack belongs to the host
    application and this would name Odoo instead of the library.

        # in sincpro_siat_soap/bus.py:  BoundedContext("siat") -> Observability(...)
        caller_module()   ->  "sincpro_siat_soap.bus"
        caller_module()   ->  ""                        # only framework frames on the stack

    Context: each frame names its module in its own globals, so the walk reads no source file
    and builds no frame record — `inspect.stack()` did both for every frame of a deep import, a
    tenth of a second per bus at a service's start.

    1. Walk the stack outward from this function's caller.
    2. For each frame:
       2.1 code with no file of its own (`<frozen importlib._bootstrap>`, `<string>`) is
           skipped — the import machinery between two modules is nobody's bus;
       2.2 a frame whose globals name no module is skipped;
       2.3 `sincpro_framework` or one of its submodules is skipped.
    3. The first other module's name is the answer.
    Final: `""` when none is found, or when the interpreter keeps no frames.
    """
    frame = inspect.currentframe()
    frame = frame.f_back if frame is not None else None
    while frame is not None:
        name = frame.f_globals.get("__name__") or ""
        if (
            not frame.f_code.co_filename.startswith("<")
            and name
            and name != "sincpro_framework"
            and not name.startswith("sincpro_framework.")
        ):
            return name
        frame = frame.f_back
    return ""


def _installed_distribution_of(module_name: str) -> tuple[str, str]:
    """``(distribution, version)`` of a module, by the ``_`` → ``-`` convention.

    Costs ~0.7ms, against ~200ms for the full mapping below, and covers every
    Sincpro package: ``sincpro_siat_soap`` ships as ``sincpro-siat-soap``.
    """
    top = (module_name or "").split(".")[0]
    if not top:
        return "", ""
    for candidate in (top.replace("_", "-"), top):
        version = installed_version(candidate)
        if version:
            return candidate, version
    return "", ""


def _from_distribution_scan(module_name: str) -> tuple[str, str]:
    """A distribution whose import name differs from its package name.

    ``packages_distributions()`` costs ~200ms and does not cache on its own, so
    this runs only when neither the naming convention nor the deployment knew.
    """
    top = (module_name or "").split(".")[0]
    if not top:
        return "", ""
    try:
        distributions = _import_to_distribution().get(top) or []
    except Exception:
        return "", ""
    for artifact in distributions:
        if _ships_the_imported(artifact, top):
            return artifact, installed_version(artifact)
    return "", ""


def _identity_sources(module_name: str) -> Iterator[tuple[str, str]]:
    """Sources in order, evaluated one at a time.

    A generator on purpose: building this as a tuple would run every source —
    including the ~200ms scan — before the first one had a chance to answer.
    """
    yield _installed_distribution_of(module_name)  # the library that created the bus
    yield _from_deployment()
    yield _from_distribution_scan(module_name)


def resolve_identity(
    bounded_context: str, package: str = "", version: str = "", module_name: str = ""
) -> ObservabilityIdentity:
    """Resolve who is emitting. The first source that names an artifact wins.

        resolve_identity("siat", module_name="sincpro_siat_soap.bus")
            ->  ObservabilityIdentity(artifact="sincpro-siat-soap", version="8.0.4",
                                      bounded_context="siat")
        resolve_identity("")   ->  ObservabilityIdentity(artifact="unknown", version="",
                                                         bounded_context="sincpro_framework")
                                   # nothing installed, no APP_RELEASE, no OTEL_SERVICE_NAME

    1. What the caller declared explicitly — rarely used, an escape hatch.
    2. The library that built the bus, by the module → distribution convention.
    3. The deployment: ``APP_RELEASE``, named by ``OTEL_SERVICE_NAME`` when needed.
    4. A distribution whose import name differs from its package name (~200ms).
    Final: a source contributes its artifact **and its own version** — never one
    paired with another source's, which is how a library inside Odoo used to end up
    reporting Odoo's name against the library's version.
    """
    explicit_artifact = (package or "").strip()
    explicit_version = (version or "").strip()

    if explicit_artifact:
        return ObservabilityIdentity(
            artifact=explicit_artifact,
            version=explicit_version or installed_version(explicit_artifact),
            bounded_context=bounded_context or DEFAULT_BUS,
        )

    for artifact, resolved in _identity_sources(module_name):
        if artifact:
            return ObservabilityIdentity(
                artifact=artifact,
                version=explicit_version or resolved,
                bounded_context=bounded_context or DEFAULT_BUS,
            )

    return ObservabilityIdentity(
        version=explicit_version, bounded_context=bounded_context or DEFAULT_BUS
    )
