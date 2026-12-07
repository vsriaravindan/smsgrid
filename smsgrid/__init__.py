"""SMSGrid — a self-hosted rebuild of Microsoft SMS Organizer.

Public surface is deliberately small: the classifier, the extractor, the store
helpers and the FastAPI app.  Everything else lives behind ``python -m smsgrid``.
"""

from __future__ import annotations

from .config import VERSION

__all__ = ["VERSION", "__version__"]

__version__ = VERSION
