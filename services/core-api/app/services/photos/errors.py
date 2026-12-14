"""Errors raised while reading or cleaning a photo file.

Messages name the problem only. They never carry coordinates, place names,
dates or any other value read from the file.
"""


class PhotoFileError(Exception):
    """A photo file could not be read or cleaned safely.

    The same bytes fail the same way every time, so retrying cannot help.
    """


class MalformedPhotoError(PhotoFileError):
    """The file's structure is broken: truncated, or a length or offset
    points outside the file."""


class UnhandledLayoutError(PhotoFileError):
    """The file is in a format or layout that the cleaner does not rewrite.

    Raised instead of returning bytes that might still carry a location.
    """
