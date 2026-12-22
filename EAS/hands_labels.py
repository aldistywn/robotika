"""HANDS dataset label mapping for the robot gesture commands.

HANDS encodes vertical/horizontal pose, front/back of hand, and hand side.
Directional classes follow the dataset paper: back-facing right hand and
front-facing left hand point left, while front-facing right hand and
back-facing left hand point right.
"""

COMMAND_NAMES = {
    "0": "berhenti",
    "1": "maju",
    "2": "kiri",
    "3": "kanan",
    "4": "mundur",
}

COMMAND_IDS = {name: int(code) for code, name in COMMAND_NAMES.items()}

HANDS_CLASS_TO_COMMAND = {
    "Punch_VFR": "4",
    "Punch_VFL": "4",
    "Two_VFR": "0",
    "Two_VFL": "0",
    "Five_VFR": "1",
    "Five_VFL": "1",
    "Horiz_HBR": "2",
    "Horiz_HFL": "2",
    "Horiz_HFR": "3",
    "Horiz_HBL": "3",
}

HANDS_TARGET_CLASSES = tuple(HANDS_CLASS_TO_COMMAND)
