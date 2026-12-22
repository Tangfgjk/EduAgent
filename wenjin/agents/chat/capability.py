"""Agentic chat capability."""

from __future__ import annotations

from wenjin.agents.chat.agentic_pipeline import AgenticChatPipeline
from wenjin.core.capability_protocol import TurnCapability
from wenjin.core.context import UnifiedContext
from wenjin.runtime.bootstrap.builtin_capabilities import builtin_capability_manifest
from wenjin.runtime.stream_bus import StreamBus


class ChatCapability(TurnCapability):
    manifest = builtin_capability_manifest("chat")

    async def run(self, context: UnifiedContext, stream: StreamBus) -> None:
        pipeline = AgenticChatPipeline(language=context.language)
        await pipeline.run(context, stream)
