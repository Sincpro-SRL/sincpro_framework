"""The roles an identity provider writes in a token, said as the catalog names them."""

from collections.abc import Iterable, Mapping


class RoleMapping:
    """The roles a token carries, named as the catalog names them.

    RoleMapping({"app:billing": "billing.clerk", "sincpro:finance": ["billing.manager"]})
        .map_roles({"app:billing", "offline_access"})   ->  {"billing.clerk"}
    """

    def __init__(
        self, mapping: Mapping[str, str | Iterable[str]], include_unmapped: bool = False
    ) -> None:
        """`include_unmapped` includes a role the mapping does not name, as it came."""
        self.mapping: dict[str, frozenset[str]] = {
            key: frozenset({value}) if isinstance(value, str) else frozenset(value)
            for key, value in mapping.items()
        }
        self.include_unmapped = include_unmapped

    def map_roles(self, roles: Iterable[str]) -> frozenset[str]:
        """The catalog's roles for `roles`."""
        found: set[str] = set()
        for role in roles:
            if role in self.mapping:
                found |= self.mapping[role]
            elif self.include_unmapped:
                found.add(role)
        return frozenset(found)
