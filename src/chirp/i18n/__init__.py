"""Chirp internationalization (i18n).

Locale detection, message translation, and basic formatting.

Usage::

    app = App(AppConfig(
        i18n_enabled=True,
        i18n_supported_locales=("en", "es", "ja"),
    ))

In templates::

    <h1>{{ t("Welcome to Chirp") }}</h1>
    <p>{{ t("Hello, {name}!", name=user.name) }}</p>

In handlers::

    from chirp.i18n import get_locale, t
    locale = get_locale()  # "es"
    message = t("Hello, {name}!", name="Alice")
"""

import logging

from chirp.context import _app_runtime
from chirp.i18n.catalog import MessageCatalog
from chirp.i18n.middleware import _locale_var

__all__ = ["MessageCatalog", "get_catalog", "get_locale", "init_catalog", "set_locale", "t"]

logger = logging.getLogger("chirp.i18n")

# Explicit standalone catalog, used outside App execution.
_catalog: MessageCatalog | None = None


def init_catalog(directory: str = "locales") -> MessageCatalog:
    """Initialize the standalone message catalog used outside an App."""
    global _catalog
    _catalog = MessageCatalog(directory)
    return _catalog


def get_catalog() -> MessageCatalog | None:
    """Return the executing App's catalog, or the explicitly initialized standalone catalog."""
    runtime = _app_runtime.get()
    return _catalog if runtime is None else runtime.i18n_catalog


def get_locale() -> str:
    """Return the current request locale.

    Returns "en" if no locale has been set (outside request context).
    """
    try:
        return _locale_var.get()
    except LookupError:
        return "en"


def set_locale(locale: str) -> None:
    """Set the locale for the current context."""
    _locale_var.set(locale)


def t(key: str, **kwargs) -> str:
    """Translate a key using the current locale.

    Template global: ``{{ t("Hello, {name}!", name=user.name) }}``

    Returns the key itself if no catalog is configured or key is missing.
    """
    catalog = get_catalog()
    if catalog is None:
        if kwargs:
            try:
                return key.format_map(kwargs)
            except KeyError, IndexError:
                return key
        return key
    locale = get_locale()
    return catalog.translate(locale, key, **kwargs)
