"""Shared locale selection for menu items, dialogs and notifications."""

from .runtime import core


def lang():
    return core._lang()


def t(key, **kwargs):
    return core._t_for(key, lang(), **kwargs)
