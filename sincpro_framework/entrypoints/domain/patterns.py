"""How many patterns answer one question of design, weighed by how much each one is used."""

import math
from collections.abc import Mapping


def effective_patterns(mechanisms: Mapping[str, int]) -> float:
    """How many mechanisms answer one question, weighed by use: `exp(H)`, the Shannon entropy
    `H = −Σ pᵢ·ln pᵢ` of their shares (Hill number of order 1), to two decimals.

        effective_patterns({"repository": 10})                      ->  1.0
        effective_patterns({"repository": 5, "active_record": 5})   ->  2.0
        effective_patterns({"repository": 9, "active_record": 1})   ->  1.38
        effective_patterns({})                                      ->  0.0

    Context: a plain count says two patterns whether one is used once or half the time; this
    says how many the code really leans on — 1 means one pattern answers the question.
    """
    total = sum(mechanisms.values())
    if total == 0:
        return 0.0
    entropy = -sum(
        (count / total) * math.log(count / total) for count in mechanisms.values() if count
    )
    return round(math.exp(entropy), 2)
