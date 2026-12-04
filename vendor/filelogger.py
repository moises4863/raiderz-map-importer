import logging
from enum import Enum


class ELogMessageType(Enum):
    Log_Warning = logging.WARNING
    Log_Error = logging.ERROR


def add_log(_stream, message, level):
    logging.getLogger(__package__).log(level.value, message)
