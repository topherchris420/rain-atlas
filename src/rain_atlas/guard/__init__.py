"""Operator-owned support rules. No tool execution, model, service or network IO."""

from .policy import resolve, screen

__all__ = ["resolve", "screen"]
