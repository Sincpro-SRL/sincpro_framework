"""The tag of a language as BCP 47 writes it, and the text that answers it among those of several
languages.

    language_tag("es_bo")                                         ->  "es-BO"
    text_in({"default": "Invoice", "es": "Factura"}, "es-BO")     ->  "Factura"
"""

from collections.abc import Mapping

DEFAULT = "default"
"""The text every reader falls back to."""


def language_tag(tag: str) -> str:
    """`tag` as BCP 47 writes it: the language in lower case, a region in upper case, a script
    in title case — `es_bo` and `ES-bo` are `es-BO`, `zh-hant-tw` is `zh-Hant-TW`; `default` stays.
    """
    if tag.strip().lower() == DEFAULT:
        return DEFAULT
    parts = tag.strip().replace("_", "-").split("-")
    written = [parts[0].lower()]
    for part in parts[1:]:
        if len(part) == 2 or (len(part) == 3 and part.isdigit()):
            written.append(part.upper())
        elif len(part) == 4:
            written.append(part.title())
        else:
            written.append(part.lower())
    return "-".join(written)


def fallbacks(tag: str) -> list[str]:
    """The tags RFC 4647's lookup tries for `tag`, most specific first — a subtag cut at a time,
    a single-letter one cut with the one after it — and `default` last.

        fallbacks("es-BO")         ->  ["es-BO", "es", "default"]
        fallbacks("zh-Hant-TW")    ->  ["zh-Hant-TW", "zh-Hant", "zh", "default"]
    """
    parts = language_tag(tag).split("-")
    tried = []
    while parts:
        tried.append("-".join(parts))
        parts = parts[:-1]
        if parts and len(parts[-1]) == 1:
            parts = parts[:-1]
    return [one for one in tried if one != DEFAULT] + [DEFAULT]


def text_in(texts: Mapping[str, str], tag: str | None) -> str:
    """The text of `texts`, one by language, for `tag`: its own, else that of the nearest language it
    falls back to, else the default, else `""`. With no tag, the default.

        text_in({"default": "Invoice", "es": "Factura"}, "es-BO")   ->  "Factura"
        text_in({"default": "Invoice", "es": "Factura"}, "fr")      ->  "Invoice"
        text_in({"es": "Factura"}, None)                            ->  ""
    """
    for tried in fallbacks(tag) if tag else [DEFAULT]:
        if tried in texts:
            return texts[tried]
    return ""
