# SPDX-License-Identifier: GPL-3.0-only
"""Audatown 4 para Python. Control del proyecto y reloj local de AudioControl."""

from ._time import from_ns, to_ns
from ._timeline import Frame
from .client import Audatown
from .clock import Clock
from .controls import TrackControls
from .errors import AudatownError
from .instances import instance_path, sessions
from .scene import Pose, Scene, ScenePlayer, Trajectory
from .timecode import FrameRate, SyncProfile, calibrate
from .viewer import Viewer

__version__ = "0.4.0"
__all__ = [
    "Audatown",
    "AudatownError",
    "Clock",
    "Frame",
    "FrameRate",
    "Pose",
    "Scene",
    "ScenePlayer",
    "SyncProfile",
    "TrackControls",
    "Trajectory",
    "Viewer",
    "__version__",
    "calibrate",
    "from_ns",
    "instance_path",
    "sessions",
    "to_ns",
]
