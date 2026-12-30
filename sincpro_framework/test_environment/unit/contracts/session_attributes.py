"""`SessionAttributesContract`: what every `SessionAttributes` must do — a project storing what
sessions hold its own way proves it by inheriting this class.

    class TestMySessionAttributes(SessionAttributesContract):
        def make_store(self) -> SessionAttributes:
            return MySessionAttributes(...)        new and empty for each test
"""

import threading
from collections.abc import Mapping
from datetime import timedelta
from typing import Any

from sincpro_framework.plugins.auth.accounts import SessionAttributes


class SessionAttributesContract:
    """Inherit, answer `make_store` with a new, empty store, and run with pytest."""

    def make_store(self) -> SessionAttributes:
        """Answer a new, empty store."""
        raise NotImplementedError("answer a new, empty SessionAttributes")

    def test_what_a_session_saved_is_found_as_it_was(self) -> None:
        """Saved values come back equal — JSON text, numbers, lists and mappings."""
        store = self.make_store()
        values = {"credential": "cr_1", "agents": ["sales", "finance"], "quota": {"left": 3}}
        store.save("sid_1", values, timedelta(minutes=5))
        assert store.find("sid_1") == values
        assert store.find("sid_2") is None

    def test_saving_again_replaces_what_it_held(self) -> None:
        """A second save replaces the values — never merges them."""
        store = self.make_store()
        store.save("sid_1", {"a": 1, "b": 2}, timedelta(minutes=5))
        store.save("sid_1", {"a": 3}, timedelta(minutes=5))
        assert store.find("sid_1") == {"a": 3}

    def test_a_deleted_session_holds_nothing(self) -> None:
        """Deleted, nothing is found; deleting what held nothing is not an error."""
        store = self.make_store()
        store.save("sid_1", {"a": 1}, timedelta(minutes=5))
        store.delete("sid_1")
        store.delete("sid_never")
        assert store.find("sid_1") is None

    def test_sessions_are_held_apart(self) -> None:
        """One session's values are never another's."""
        store = self.make_store()
        store.save("sid_1", {"who": "ana"}, timedelta(minutes=5))
        store.save("sid_2", {"who": "luis"}, timedelta(minutes=5))
        assert store.find("sid_1") == {"who": "ana"}
        assert store.find("sid_2") == {"who": "luis"}

    def test_extending_leaves_the_values_as_they_are(self) -> None:
        """Only the expiry moves; a session that holds nothing is not given anything."""
        store = self.make_store()
        store.save("sid_1", {"a": 1}, timedelta(minutes=5))
        assert store.extend("sid_1", timedelta(minutes=10)) is True
        assert store.find("sid_1") == {"a": 1}
        assert store.extend("sid_never", timedelta(minutes=10)) is False
        assert store.find("sid_never") is None

    def test_an_update_answers_and_stores_what_the_change_made(self) -> None:
        """The change is handed what is held and its answer replaces it."""
        store = self.make_store()
        store.save("sid_1", {"a": 1, "b": 2}, timedelta(minutes=5))
        changed = store.update(
            "sid_1", lambda held: {**held, "a": held["a"] + 1}, timedelta(minutes=5)
        )
        assert changed == store.find("sid_1") == {"a": 2, "b": 2}

    def test_an_update_never_opens_a_session_that_holds_nothing(self) -> None:
        """`None`, nothing written — nor when the session is deleted while it is changed."""
        store = self.make_store()
        assert store.update("sid_1", lambda held: {"a": 1}, timedelta(minutes=5)) is None
        assert store.find("sid_1") is None

        store.save("sid_2", {"a": 1}, timedelta(minutes=5))

        def ended_meanwhile(held: Mapping[str, Any]) -> Mapping[str, Any]:
            store.delete("sid_2")
            return {**held, "a": 2}

        assert store.update("sid_2", ended_meanwhile, timedelta(minutes=5)) is None
        assert store.find("sid_2") is None

    def test_a_change_made_while_another_is_being_made_is_not_lost(self) -> None:
        """The one that began first is asked again over what the other wrote."""
        store = self.make_store()
        store.save("sid_1", {}, timedelta(minutes=5))
        others = iter([{"tenant": "globex"}])

        def change(held: Mapping[str, Any]) -> Mapping[str, Any]:
            other = next(others, None)
            if other is not None:
                writer = threading.Thread(
                    target=store.update,
                    args=("sid_1", lambda now: {**now, **other}, timedelta(minutes=5)),
                )
                writer.start()
                writer.join()
            return {**held, "plan": "pro"}

        store.update("sid_1", change, timedelta(minutes=5))
        assert store.find("sid_1") == {"tenant": "globex", "plan": "pro"}
