from dataclasses import dataclass, field
import threading
from typing import TYPE_CHECKING

from .freecad_client import FreeCADConnection

if TYPE_CHECKING:
    from .pool import NodePool


@dataclass
class ServerState:
    only_text_feedback: bool = False
    restricted_mode: bool = False
    rpc_host: str = "localhost"
    rpc_port: int = 9875
    auth_token: str | None = None
    freecad_connection: FreeCADConnection | None = None
    freecadcmd: list[str] | None = None  # headless FreeCAD command; None = auto-detect
    version_notice: str | None = None  # addon version warning not yet shown in a tool reply
    last_version_notice: str | None = None
    # Node pool (protocol 12); None keeps the legacy single-connection mode.
    pool: "NodePool | None" = None
    lock: threading.RLock = field(default_factory=threading.RLock, repr=False)
    connection_lock: threading.Lock = field(default_factory=threading.Lock, repr=False)
