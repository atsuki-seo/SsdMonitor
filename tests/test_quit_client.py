import io
import os
import signal
import subprocess
import sys
import time
import unittest

from ssd_monitor import APP_ID, quit_client
from tests.dbus_helper import PrivateBus

FAKE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "fake_ssd_monitor_service.py")
FAST = dict(graceful_wait=0.8, term_wait=0.8, kill_wait=1.0)


class QuitClientTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.bus = PrivateBus()
        cls.conn = cls.bus.connect()

    @classmethod
    def tearDownClass(cls):
        cls.conn.close_sync(None)
        cls.bus.stop()

    def setUp(self):
        self.procs = []

    def tearDown(self):
        for proc in self.procs:
            if proc.poll() is None:
                os.kill(proc.pid, signal.SIGCONT)
                proc.kill()
            proc.wait()
            proc.stdout.close()

    def start_fake(self, mode):
        proc = subprocess.Popen([sys.executable, FAKE, mode], env=self.bus.env(),
                                stdout=subprocess.PIPE, text=True)
        self.procs.append(proc)
        self.assertEqual(proc.stdout.readline().strip(), "ready")
        return proc

    def stop(self, **kwargs):
        out = io.StringIO()
        code = quit_client.stop(self.conn, out=out, **dict(FAST, **kwargs))
        return code, out.getvalue()

    def test_not_running(self):
        self.assertEqual(self.stop(), (quit_client.EXIT_NOT_RUNNING, "not running\n"))

    def test_graceful(self):
        proc = self.start_fake("normal")
        t0 = time.monotonic()
        self.assertEqual(self.stop()[0], quit_client.EXIT_STOPPED)
        self.assertLess(time.monotonic() - t0, 1.0)
        self.assertEqual(proc.wait(2), 0)

    def test_sigterm_when_action_is_ignored(self):
        proc = self.start_fake("ignore")
        with self.assertLogs("ssd_monitor.quit_client", "WARNING"):
            self.assertEqual(self.stop()[0], quit_client.EXIT_STOPPED)
        self.assertEqual(proc.wait(2), -signal.SIGTERM)

    def test_sigkill_when_sigterm_is_ignored(self):
        proc = self.start_fake("ignore-term")
        with self.assertLogs("ssd_monitor.quit_client", "WARNING"):
            self.assertEqual(self.stop()[0], quit_client.EXIT_STOPPED)
        self.assertEqual(proc.wait(2), -signal.SIGKILL)

    def test_frozen_process_is_killed(self):
        proc = self.start_fake("normal")
        os.kill(proc.pid, signal.SIGSTOP)
        with self.assertLogs("ssd_monitor.quit_client", "INFO"):
            self.assertEqual(self.stop()[0], quit_client.EXIT_STOPPED)
        self.assertEqual(proc.wait(2), -signal.SIGKILL)

    def test_refuses_to_signal_a_foreign_process(self):
        proc = self.start_fake("ignore")
        with self.assertLogs("ssd_monitor.quit_client", "ERROR"):
            code, _ = self.stop(marker=b"no-such-marker")
        self.assertEqual(code, quit_client.EXIT_FAILED)
        self.assertIsNone(proc.poll())

    def test_main_with_address(self):
        self.start_fake("normal")
        self.assertEqual(quit_client.main(bus_address=self.bus.address, **FAST),
                         quit_client.EXIT_STOPPED)

    def test_pid_helpers(self):
        self.assertTrue(quit_client.pid_alive(os.getpid()))
        self.assertTrue(quit_client.is_our_process(os.getpid(), marker=b"python"))
        self.assertFalse(quit_client.is_our_process(os.getpid(), marker=b"\0nope\0"))
        self.assertFalse(quit_client.is_our_process(1, marker=b""))  # other UID (init)

    def test_app_id_is_used(self):
        self.assertEqual(APP_ID, "jp.s_atsuki.SsdMonitor")


if __name__ == "__main__":
    unittest.main()
