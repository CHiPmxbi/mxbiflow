"""Notifications to the users subscribed to this device, through cogmoteGO."""

from pymotego import Notifications, Severity


def notify(title: str, body: str, *, severity: Severity = "info") -> None:
    """Send a plain-text notification; raises when cogmoteGO rejects it."""
    with Notifications() as notifications:
        notifications.send(title, body, severity=severity)
