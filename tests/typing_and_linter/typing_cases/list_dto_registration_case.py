from sincpro_framework import BoundedContext, DataTransferObject, Feature


class CommandA(DataTransferObject):
    value: str


class CommandB(DataTransferObject):
    value: str


framework = BoundedContext("typing-list-dto")


@framework.feature([CommandA, CommandB])
class MultiCommandFeature(Feature):
    def execute(self, dto):
        return None
