"""A mapped aggregate carried to or from another service comes back as a real instance of its class.

pydantic fills a dataclass's `__dict__` without calling its `__init__`, so an aggregate SQLAlchemy
instruments came back with no instance state — every attribute failed as soon as the mapper was in
use. The message builds each dataclass through its own constructor, as the class would be built here.
"""

import json

from pydantic import BaseModel

from sincpro_framework.common.serialization import read_values, rebuilt, values_of

from .models import Thing, a_thing


class ResponseWithThing(BaseModel):
    thing: Thing
    things: list[Thing]


def test_a_mapped_aggregate_comes_back_with_its_instance_state(database):
    received = rebuilt(read_values(json.dumps(values_of(a_thing(1)))), Thing)

    assert "_sa_instance_state" in vars(received)
    assert received.name == a_thing(1).name


def test_a_mapped_aggregate_inside_a_response_comes_back_whole(database):
    response = ResponseWithThing(thing=a_thing(1), things=[a_thing(2), a_thing(3)])

    received = rebuilt(read_values(json.dumps(values_of(response))), ResponseWithThing)

    assert received.thing.name == a_thing(1).name
    assert [one.name for one in received.things] == [a_thing(2).name, a_thing(3).name]
    assert all(
        "_sa_instance_state" in vars(one) for one in (received.thing, *received.things)
    )
