"""Message bus module for decoupled channel-agent communication."""

from wenjin.partners.bus.events import InboundMessage, OutboundMessage
from wenjin.partners.bus.queue import MessageBus

__all__ = ["MessageBus", "InboundMessage", "OutboundMessage"]
