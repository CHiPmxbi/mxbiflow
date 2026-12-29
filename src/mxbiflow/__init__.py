import os

# Keep stdout clean for command output such as `mxbiflow schema`.
os.environ.setdefault("PYGAME_HIDE_SUPPORT_PROMPT", "1")

from .bootstrap import Experiment, init_gameloop
from .commands import CommandRegistry, NoParams, RemoteCommand, Reply
from .core.context import MXBIFlow
from .core.path import get_base_path, set_base_path
from .gameloop.game import Result
from .scene import Scene, SceneManager

__all__ = [
    "CommandRegistry",
    "Experiment",
    "MXBIFlow",
    "NoParams",
    "RemoteCommand",
    "Reply",
    "Result",
    "Scene",
    "SceneManager",
    "get_base_path",
    "init_gameloop",
    "set_base_path",
]
