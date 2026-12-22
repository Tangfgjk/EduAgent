"""Context-builder boundary used by the turn executor."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from wenjin.services.session.protocol import SessionStoreProtocol


class TurnContextAssembler:
    """Create the history/context assembler behind an injectable seam."""

    if TYPE_CHECKING:
        store: SessionStoreProtocol

    def _create_context_builder(self, *, tutoring: bool = False) -> Any:
        if tutoring:
            from wenjin.capabilities.mastery.memory import MasteryContextBuilder

            return MasteryContextBuilder(self.store)
        from wenjin.services.session.context_builder import ContextBuilder

        return ContextBuilder(self.store)
