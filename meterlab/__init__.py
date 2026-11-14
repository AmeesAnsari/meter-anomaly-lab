"""Synthetic smart-meter data with labelled faults, explainable detectors, and a benchmark."""

from .benchmark import evaluate
from .detect import Thresholds, detect
from .generate import FleetSpec, generate
from .model import Event, Read

__version__ = "0.1.0"
__all__ = ["generate", "FleetSpec", "detect", "Thresholds", "evaluate", "Read", "Event"]
