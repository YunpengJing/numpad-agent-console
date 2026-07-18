"""
core.palette - one source of truth for status colors, shared by every sink.
User-tuned. RGB tuples.
"""
from core import state as S

BLACK = (0, 0, 0)
WHITE = (255, 255, 255)
BLUE = (0, 0, 255)
GREEN = (0, 255, 0)
AMBER = (255, 150, 0)
RED = (255, 0, 0)
CYAN = (0, 255, 255)
PURPLE = (210, 0, 255)

# for keyboard LEDs (pure, user-tuned)
STATUS_COLOR = {
    S.EMPTY: BLACK,
    S.IDLE: WHITE,
    S.THINKING: BLUE,
    S.WAIT_APPROVAL: AMBER,
    S.WAIT_INPUT: AMBER,
    S.DONE: GREEN,
    S.ERROR: RED,
}

# for the screen panel (brighter, readable on the dark background)
STATUS_COLOR_SCREEN = {
    S.EMPTY: (90, 97, 110),
    S.IDLE: (238, 241, 246),
    S.THINKING: (50, 114, 255),
    S.WAIT_APPROVAL: (255, 157, 28),
    S.WAIT_INPUT: (255, 157, 28),
    S.DONE: (38, 209, 92),
    S.ERROR: (255, 80, 80),
}

STATUS_LABEL = {
    S.THINKING: "thinking",
    S.WAIT_APPROVAL: "needs you",
    S.WAIT_INPUT: "waiting",
    S.DONE: "done",
    S.IDLE: "idle",
    S.ERROR: "error",
    S.EMPTY: "",
}
