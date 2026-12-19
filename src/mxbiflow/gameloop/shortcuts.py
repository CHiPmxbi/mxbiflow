"""The keyboard shortcuts of the game loop, see ``docs/en/shortcuts.md``."""

import pygame

from .controls import Controls
from .detector_bridge import DetectorBridge

QUIT_KEYS = (pygame.K_ESCAPE, pygame.K_q)


def handle_key(key: int, controls: Controls, detector_bridge: DetectorBridge) -> None:
    """Do what the pressed ``key`` stands for; other keys do nothing."""
    match key:
        case _ if key in QUIT_KEYS:
            controls.quit()
        case pygame.K_c:
            controls.screenshot()
        case pygame.K_LEFTBRACKET:
            controls.level_down()
        case pygame.K_RIGHTBRACKET:
            controls.level_up()
        case pygame.K_COMMA:
            controls.prev_stage()
        case pygame.K_PERIOD:
            controls.next_stage()
        case pygame.K_l:
            detector_bridge.manual_emit()
        case _ if pygame.K_0 <= key <= pygame.K_5:
            detector_bridge.manual_emit_by_index(key - pygame.K_0)
        case _:
            pass
