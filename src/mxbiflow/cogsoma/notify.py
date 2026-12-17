"""Notifications to the users subscribed to this device, through cogmoteGO."""

from pymotego import Client, Severity


def notify(title: str, body: str, *, severity: Severity = "info") -> None:
    """Send a plain-text notification; raises when cogmoteGO rejects it."""
    with Client() as client:
        client.notify(title, body, severity=severity)
