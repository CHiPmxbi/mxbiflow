"""cogforge, the experiment editor, run on this project: ``mxbiflow editor``.

cogforge's local service gives the browser its UI and reaches the boards; behind it this
runs what the editor needs Python for: the trials of its simulator (``session``), in the
runner a rig uses. The messages are in ``protocol``.
"""

from cogforge import ServeError

from .server import editor_socket, serve

__all__ = ["ServeError", "editor_socket", "serve"]
