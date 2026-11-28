"""Middleware для автоматического учёта участников и активности."""

from middlewares.activity import ActivityMiddleware

__all__ = ["ActivityMiddleware"]
