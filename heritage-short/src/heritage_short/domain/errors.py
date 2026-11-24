class StoryboardValidationError(Exception):
    pass


class SchemaValidationError(StoryboardValidationError):
    pass


class DomainValidationError(StoryboardValidationError):
    pass
