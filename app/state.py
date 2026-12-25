"""In-memory runtime state for the active bot process."""

from dataclasses import dataclass, field


@dataclass
class RuntimeState:
    banned_users: set[int] = field(default_factory=set)
    banned_chats: set[int] = field(default_factory=set)
    bot_id: int | None = None
    bot_username: str | None = None
    bot_name: str | None = None
    maintenance_mode: bool = False


state = RuntimeState()
