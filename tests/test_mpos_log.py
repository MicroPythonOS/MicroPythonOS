"""The OS log keeps everything in RAM and only errors on the UART.

A badge without a cable has no other way to show what an app logged, so the
level policy and the ring are what these tests pin down.
"""

import io
import logging
import unittest

from mpos import log as mpos_log


class TestMemoryLog(unittest.TestCase):
    def setUp(self):
        self.stream = io.StringIO()
        mpos_log.setup(
            uart_level=logging.ERROR,
            memory_level=logging.INFO,
            uart_stream=self.stream,
        )

    def tearDown(self):
        mpos_log.clear()

    def test_info_stays_off_the_uart_but_stays_in_ram(self):
        logging.getLogger("logtest.info").info("quiet %s", 1)
        self.assertEqual(self.stream.getvalue(), "")
        self.assertTrue("quiet 1" in mpos_log.logcat())

    def test_an_error_reaches_both(self):
        logging.getLogger("logtest.error").error("loud %s", 2)
        self.assertTrue("loud 2" in self.stream.getvalue())
        self.assertTrue("loud 2" in mpos_log.logcat())

    def test_a_warning_reaches_the_ram_log_only(self):
        # This is the boot chatter (refresh timing, driver ids) that a host
        # talking to the REPL used to see mixed into its own session.
        logging.getLogger("logtest.warning").warning("boot %s", 3)
        self.assertEqual(self.stream.getvalue(), "")
        self.assertTrue("boot 3" in mpos_log.logcat())

    def test_the_newest_lines_win(self):
        logger = logging.getLogger("logtest.ring")
        total = mpos_log.MAX_LINES + 5
        for i in range(total):
            logger.warning("ring-entry-%d", i)
        dumped = mpos_log.logcat()
        self.assertFalse("ring-entry-0\n" in dumped)
        self.assertTrue("ring-entry-%d" % (total - 1) in dumped)
        self.assertEqual(len(dumped.split("\n")), mpos_log.MAX_LINES)

    def test_setup_twice_does_not_double_every_line(self):
        mpos_log.setup(
            uart_level=logging.ERROR,
            memory_level=logging.INFO,
            uart_stream=self.stream,
        )
        logging.getLogger("logtest.twice").error("once %s", 4)
        self.assertEqual(self.stream.getvalue().count("once 4"), 1)
        self.assertEqual(mpos_log.logcat().count("once 4"), 1)

    def test_clear_empties_the_log(self):
        logging.getLogger("logtest.clear").warning("gone %s", 5)
        mpos_log.clear()
        self.assertEqual(mpos_log.logcat(), "")


if __name__ == "__main__":
    unittest.main()
