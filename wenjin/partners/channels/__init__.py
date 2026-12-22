"""Chat channels module with plugin architecture."""

from wenjin.partners.channels.base import BaseChannel
from wenjin.partners.channels.manager import ChannelManager

__all__ = ["BaseChannel", "ChannelManager"]
