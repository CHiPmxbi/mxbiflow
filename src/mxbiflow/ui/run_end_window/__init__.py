"""The window shown on the rig after a run: the summary and the steps.

``FinishWindow`` shows it while the steps after a run started by cogmote are done, and
ignores input, since an animal may touch it. ``show_summary`` shows it after a local run,
with buttons to close it and to stop the countdown.
"""

from .window import FinishWindow, RunEndWindow, show_summary

__all__ = ["FinishWindow", "RunEndWindow", "show_summary"]
