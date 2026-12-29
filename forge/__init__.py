"""Forge, a local-first autonomous project planner."""

from importlib.metadata import PackageNotFoundError, version

try:
    __version__ = version("forge")
except PackageNotFoundError:
    __version__ = "0.1.0"
