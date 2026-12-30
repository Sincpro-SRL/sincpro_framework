"""Which key signed a package: a pair of keys, and what is signed with them, carry its number.

Context: programs that are installed verify a package with the public key they were built with.
Signed with another one, every one of them would refuse it, and nobody would know until then.
"""

import base64
import binascii

ALGORITHM, NUMBER = 2, 8
"""How many bytes of each one say the algorithm and the number of the key."""


def key_number(written: str) -> str:
    """The number of the key of a `.sig` file, or of a public key.

    key_number(Path("update.key.pub").read_text())   ->  "4C8848FE8CDE0315"
    """
    try:
        lines = base64.b64decode(written, validate=False).decode().splitlines()
        content = base64.b64decode(lines[1])
    except (binascii.Error, UnicodeDecodeError, IndexError) as error:
        raise ValueError("it is not a key nor a signature of Tauri") from error
    return content[ALGORITHM : ALGORITHM + NUMBER].hex().upper()
