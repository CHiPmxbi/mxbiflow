import unittest
from unittest.mock import Mock, patch

from mxbiflow.cogsoma.notify import notify


class NotifyTests(unittest.TestCase):
    @patch("mxbiflow.cogsoma.notify.Notifications")
    def test_sends_body_with_severity(self, notifications_cls: Mock) -> None:
        notifications = notifications_cls.return_value.__enter__.return_value

        notify("title", "body", severity="critical")

        notifications.send.assert_called_once_with("title", "body", severity="critical")


if __name__ == "__main__":
    unittest.main()
