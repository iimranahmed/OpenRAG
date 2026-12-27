# Import built-in connectors so they self-register.
from openrag.connectors import confluence, database, files, git, jira  # noqa: E402,F401
from openrag.connectors.registry import build_connector, register

__all__ = ["build_connector", "register"]
