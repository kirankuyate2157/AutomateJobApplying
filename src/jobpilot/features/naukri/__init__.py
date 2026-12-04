"""Naukri feature package: job search, scoring, apply and profile refresh.

Importing this package registers the `naukri` stage and the `naukri-*` commands.
"""
from . import stage  # noqa: F401  (import for side effect: registration)
