"""The equations of joined nets: solved at once, and followed through time. `core.py` has a fast build, as the processors do."""

from ..native import prefer_fast

prefer_fast(__name__, __path__)
