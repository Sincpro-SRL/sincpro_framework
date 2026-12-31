"""What a caller does after each kind of failure, and what it is told: the next step, the status of
HTTP, and the title and the guidance in words, by language."""

from collections.abc import Mapping
from enum import StrEnum

from sincpro_framework import exceptions


class NextStep(StrEnum):
    """What a caller — a person, a client, an agent — does after a failure."""

    FIX_REQUEST = "fix_request"
    """Correct what was sent, then send it again."""
    AUTHENTICATE = "authenticate"
    """Get a credential, or a fresh one, then send it again."""
    ASK_FOR_ACCESS = "ask_for_access"
    """Do not retry: whoever calls may not do this until someone grants it."""
    DO_NOT_RETRY = "do_not_retry"
    """The same request fails the same way: show the answer and stop."""
    REFRESH_AND_RETRY = "refresh_and_retry"
    """Read what changed, then send the request again on what was read."""
    RETRY_LATER = "retry_later"
    """Send the same request again after `retry_after`."""
    VERIFY_THEN_RETRY = "verify_then_retry"
    """It may have run: check whether it did before sending it again — or send it again with the
    same idempotency key."""


NEXT_STEP_OF: Mapping[exceptions.FailureKind, NextStep] = {
    exceptions.FailureKind.INVALID: NextStep.FIX_REQUEST,
    exceptions.FailureKind.UNAUTHENTICATED: NextStep.AUTHENTICATE,
    exceptions.FailureKind.PERMISSION_DENIED: NextStep.ASK_FOR_ACCESS,
    exceptions.FailureKind.NOT_FOUND: NextStep.DO_NOT_RETRY,
    exceptions.FailureKind.CONFLICT: NextStep.REFRESH_AND_RETRY,
    exceptions.FailureKind.IN_PROGRESS: NextStep.RETRY_LATER,
    exceptions.FailureKind.KEY_REUSED: NextStep.FIX_REQUEST,
    exceptions.FailureKind.DOMAIN: NextStep.DO_NOT_RETRY,
    exceptions.FailureKind.EXHAUSTED: NextStep.RETRY_LATER,
    exceptions.FailureKind.UNAVAILABLE: NextStep.RETRY_LATER,
    exceptions.FailureKind.UNKNOWN_OUTCOME: NextStep.VERIFY_THEN_RETRY,
    exceptions.FailureKind.INTERNAL: NextStep.RETRY_LATER,
}
"""What a caller does after each kind of failure — the default an error may change."""

GUIDANCE_OF: Mapping[exceptions.FailureKind, Mapping[str, str]] = {
    exceptions.FailureKind.INVALID: {
        "default": (
            "The request does not fit what the use case takes: correct the fields named and "
            "send it again."
        ),
        "es": (
            "La solicitud no encaja con lo que el caso de uso recibe: corrige los campos "
            "indicados y envíala de nuevo."
        ),
    },
    exceptions.FailureKind.UNAUTHENTICATED: {
        "default": (
            "Who is calling is not known: authenticate, or renew the credential, and send it "
            "again."
        ),
        "es": (
            "No se sabe quién llama: autentícate, o renueva la credencial, y envíala de nuevo."
        ),
    },
    exceptions.FailureKind.PERMISSION_DENIED: {
        "default": (
            "The caller may not do this: retrying will not help until the access is granted."
        ),
        "es": (
            "Quien llama no puede hacer esto: reintentar no servirá hasta que se le dé acceso."
        ),
    },
    exceptions.FailureKind.NOT_FOUND: {
        "default": (
            "What the request names does not exist: check the identifier; the same request "
            "fails the same way."
        ),
        "es": (
            "Lo que la solicitud nombra no existe: revisa el identificador; la misma solicitud"
            " falla de la misma forma."
        ),
    },
    exceptions.FailureKind.CONFLICT: {
        "default": (
            "Someone else wrote first: read the current state, then send the request again on "
            "it."
        ),
        "es": (
            "Alguien escribió antes: lee el estado actual y envía la solicitud de nuevo sobre "
            "él."
        ),
    },
    exceptions.FailureKind.IN_PROGRESS: {
        "default": (
            "The same request is still running: wait `retry_after`, then ask again for its "
            "answer."
        ),
        "es": (
            "La misma solicitud todavía se está ejecutando: espera `retry_after` y vuelve a "
            "pedir su respuesta."
        ),
    },
    exceptions.FailureKind.KEY_REUSED: {
        "default": (
            "The idempotency key was used for another request: a new request needs a new key."
        ),
        "es": (
            "La clave de idempotencia se usó para otra solicitud: una solicitud nueva necesita"
            " una clave nueva."
        ),
    },
    exceptions.FailureKind.DOMAIN: {
        "default": (
            "A business rule refused the request: show the answer; the same request is refused"
            " the same way."
        ),
        "es": (
            "Una regla del negocio rechazó la solicitud: muestra la respuesta; la misma "
            "solicitud se rechaza de la misma forma."
        ),
    },
    exceptions.FailureKind.EXHAUSTED: {
        "default": (
            "A limit was reached: wait `retry_after`, then send the same request again."
        ),
        "es": (
            "Se alcanzó un límite: espera `retry_after` y envía la misma solicitud de nuevo."
        ),
    },
    exceptions.FailureKind.UNAVAILABLE: {
        "default": (
            "Something the call needs is down for now: wait `retry_after`, then send the same "
            "request again."
        ),
        "es": (
            "Algo que la llamada necesita no está disponible por ahora: espera `retry_after` y"
            " envía la misma solicitud de nuevo."
        ),
    },
    exceptions.FailureKind.UNKNOWN_OUTCOME: {
        "default": (
            "The request was sent and no answer came back — it may have run: check before "
            "sending it again, or send it with the same idempotency key."
        ),
        "es": (
            "La solicitud se envió y no llegó respuesta, puede que se haya ejecutado: verifica"
            " antes de enviarla de nuevo, o envíala con la misma clave de idempotencia."
        ),
    },
    exceptions.FailureKind.INTERNAL: {
        "default": (
            "The service failed on its side: try again later, and report it with the trace if "
            "it keeps failing."
        ),
        "es": (
            "El servicio falló de su lado: intenta más tarde, y repórtalo con la traza si "
            "sigue fallando."
        ),
    },
}
"""Why, in words, by language — read in the call's (`ContextKey.LANG`, else the first
language the caller prefers), else the default; an error's own `guidance` replaces it."""

TITLE_OF: Mapping[exceptions.FailureKind, Mapping[str, str]] = {
    exceptions.FailureKind.INVALID: {
        "default": "The request does not validate",
        "es": "La solicitud no es válida",
    },
    exceptions.FailureKind.UNAUTHENTICATED: {
        "default": "Who is calling is not known",
        "es": "No se sabe quién llama",
    },
    exceptions.FailureKind.PERMISSION_DENIED: {
        "default": "Not allowed",
        "es": "No permitido",
    },
    exceptions.FailureKind.NOT_FOUND: {"default": "Not found", "es": "No encontrado"},
    exceptions.FailureKind.CONFLICT: {
        "default": "The write collided",
        "es": "La escritura chocó con otra",
    },
    exceptions.FailureKind.IN_PROGRESS: {
        "default": "The same request is still running",
        "es": "La misma solicitud todavía se está ejecutando",
    },
    exceptions.FailureKind.KEY_REUSED: {
        "default": "The idempotency key was used for another request",
        "es": "La clave de idempotencia ya se usó para otra solicitud",
    },
    exceptions.FailureKind.DOMAIN: {
        "default": "The domain refused the request",
        "es": "El dominio rechazó la solicitud",
    },
    exceptions.FailureKind.EXHAUSTED: {
        "default": "Too many requests",
        "es": "Demasiadas solicitudes",
    },
    exceptions.FailureKind.UNAVAILABLE: {
        "default": "Unavailable for now",
        "es": "No disponible por ahora",
    },
    exceptions.FailureKind.UNKNOWN_OUTCOME: {
        "default": "It may have run — verify before retrying",
        "es": "Puede que se haya ejecutado: verifica antes de reintentar",
    },
    exceptions.FailureKind.INTERNAL: {"default": "Internal error", "es": "Error interno"},
}
"""The title of each kind of failure, by language — read in the call's (`ContextKey.LANG`), else
the default."""

HTTP_STATUS_OF: Mapping[exceptions.FailureKind, int] = {
    exceptions.FailureKind.INVALID: 422,
    exceptions.FailureKind.UNAUTHENTICATED: 401,
    exceptions.FailureKind.PERMISSION_DENIED: 403,
    exceptions.FailureKind.NOT_FOUND: 404,
    exceptions.FailureKind.CONFLICT: 409,
    exceptions.FailureKind.IN_PROGRESS: 409,
    exceptions.FailureKind.KEY_REUSED: 422,
    exceptions.FailureKind.DOMAIN: 422,
    exceptions.FailureKind.EXHAUSTED: 429,
    exceptions.FailureKind.UNAVAILABLE: 503,
    exceptions.FailureKind.UNKNOWN_OUTCOME: 504,
    exceptions.FailureKind.INTERNAL: 500,
}
"""The HTTP status of each kind — the one REST answers, and any route of a project's own."""

RETRYABLE_STEPS = frozenset({NextStep.RETRY_LATER, NextStep.REFRESH_AND_RETRY})
"""The next steps that send the request again without changing it by hand."""
