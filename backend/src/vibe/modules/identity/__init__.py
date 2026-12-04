"""Identity (F-52): enroll a face, then tell which tracks are that person.

- ``embedder``: face in, unit vector out (``stub`` colour, ``sface``).
- ``template``: enroll, save, load and remove templates in the local identity folder.
- ``tracks``: ``IdentityLabeler`` sets ``Track.identity`` from per-track evidence.

Unsure means masked: anything this package isn't sure of leaves ``identity`` as ``None``.
Embeddings are biometric and never leave this machine (D-017). CLI:
``uv run python -m vibe.modules.identity --help``.
"""

from vibe.modules.identity.embedder import EMBEDDERS, Embedder, make_embedder
from vibe.modules.identity.template import (
    EnrollmentError,
    Template,
    enroll,
    enrolled,
    identity_dir,
    load,
    remove,
    save,
)
from vibe.modules.identity.tracks import IdentityLabeler, MatchSettings

__all__ = [
    "EMBEDDERS",
    "Embedder",
    "EnrollmentError",
    "IdentityLabeler",
    "MatchSettings",
    "Template",
    "enroll",
    "enrolled",
    "identity_dir",
    "load",
    "make_embedder",
    "remove",
    "save",
]
