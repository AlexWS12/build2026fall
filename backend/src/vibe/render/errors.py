"""Errors raised by the renderer. Catch ``RenderError`` to handle all of them."""


class RenderError(Exception):
    """A render that can't give a correct output (e.g. the cuts leave nothing to render)."""


class NothingToRender(RenderError):
    """The cuts remove every frame, so there is no output to make."""


class UnsupportedEdit(RenderError):
    """The timeline has an edit this renderer can't apply yet. Raised before anything is
    written, so an edit it can't apply is never silently left out of an output."""


class LookFailed(RenderError):
    """A whole-frame look (generated code, F-65) failed on some frames, so the render stops
    rather than write a file with the look on only part of it."""
