"""cogforge, the experiment editor, run on this project: ``mxbiflow editor``.

A local server gives the browser cogforge's UI and runs, behind it, what the editor
needs Python for: for now, the trials of its simulator (``session``), in the runner a
rig uses. The messages are in ``protocol``.
"""

from .server import EditorError, serve

__all__ = ["EditorError", "serve"]
