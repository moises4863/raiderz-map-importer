def handle_struct_unpack_error(error):
    raise ValueError("Truncated or malformed RaiderZ binary file") from error


def handle_assertion_error(error):
    raise ValueError(str(error)) from error
