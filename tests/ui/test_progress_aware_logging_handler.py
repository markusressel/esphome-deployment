import io
import logging

from rich.console import Console

from esphome_deployment.ui.progress_aware_logging_handler import ProgressAwareLoggingHandler
from tests import TestBase


class ProgressAwareLoggingHandlerTest(TestBase):

    def _log(self, message: str) -> str:
        output = io.StringIO()
        handler = ProgressAwareLoggingHandler(console=Console(file=output, width=300))
        handler.handle(logging.makeLogRecord({"msg": message, "device": "kitchen", "levelno": logging.INFO, "levelname": "INFO"}))
        return output.getvalue()

    def test_square_brackets_of_esphome_logs_are_kept(self):
        message = "[12:00:00][C][wifi:123]: Connected"
        self.assertIn(message, self._log(message))

    def test_message_that_looks_like_a_closing_tag(self):
        message = "include path [/usr/include]"
        self.assertIn(message, self._log(message))

    def test_device_name_is_shown_without_markup(self):
        output = self._log("hello")
        self.assertIn("kitchen", output)
        self.assertNotIn("[/]", output)
