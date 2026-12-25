class DriftwatchError(Exception):
    pass


class DocumentError(DriftwatchError):
    pass


class LimitError(DriftwatchError):
    pass


class ConfigError(DriftwatchError):
    pass
