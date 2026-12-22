"""Setup loop capability — Wenjin inspecting and changing its own configuration."""

from wenjin.capabilities.setup.capability import SetupCapability
from wenjin.capabilities.setup.tools import SETUP_TOOL_NAMES, SETUP_TOOL_TYPES

__all__ = ["SETUP_TOOL_NAMES", "SETUP_TOOL_TYPES", "SetupCapability"]
