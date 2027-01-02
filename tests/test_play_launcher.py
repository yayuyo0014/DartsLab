import subprocess
import unittest
from unittest.mock import patch

from experiments.companion.play_launcher import (
    PC_START, PC_PREPARE, PC_RECEIVE, PC_STOP, PROBE_COMPONENT,
    PlayLauncher, companion_command, usb_serial,
)

MODULE = "experiments.companion.play_launcher."


class CommandTests(unittest.TestCase):
    def test_usb_serial_ignores_adb_startup_stderr(self):
        with patch(MODULE + "subprocess.run",
                   return_value=subprocess.CompletedProcess([], 0, "PIXEL123\n", "* daemon started\n")) as run:
            self.assertEqual(usb_serial("adb"), "PIXEL123")
            self.assertEqual(run.call_args.args[0], ["adb", "-d", "get-serialno"])

    def test_invalid_serial_rejected(self):
        for serial in ("", "unknown", "offline", "two devices"):
            with self.subTest(serial=serial), patch(MODULE + "subprocess.run",
                   return_value=subprocess.CompletedProcess([], 0, serial, "")):
                with self.assertRaises(RuntimeError):
                    usb_serial("adb")

    def test_only_own_activity_and_new_actions(self):
        for action in (PC_PREPARE, PC_RECEIVE, PC_STOP):
            self.assertEqual(companion_command("adb", "PIXEL", action),
                             ["adb", "-s", "PIXEL", "shell", "am", "start", "-W", "--display", "0",
                              "-a", action, "-n", PROBE_COMPONENT])
        for action in ("other", PC_START):
            with self.assertRaises(ValueError):
                companion_command("adb", "PIXEL", action)


class LifecycleTests(unittest.TestCase):
    def exercise(self, *, prepare_error=False, preflight_error=False,
                 stop_before_android=False, stop_during_prepare=False, stop_error=False,
                 retry=False, receive_error=False, wait_for_retry=False, adb_path=None):
        events, commands = [], []
        attempts = 0
        def emit(kind, value):
            nonlocal attempts
            events.append((kind, value))
            if kind == "ready":
                if stop_before_android:
                    launcher.stop()
                else:
                    launcher.pc_ready.set()
            if kind == "receive_available":
                attempts += 1
                if retry and attempts == 1:
                    self.assertTrue(launcher.request_receive())
                    self.assertFalse(launcher.request_receive())
                elif not wait_for_retry:
                    launcher.stop()

        launcher = PlayLauncher(emit, adb=adb_path)
        def adb_run(command, **kwargs):
            commands.append(command)
            if command[-1] == "get-serialno":
                if preflight_error:
                    raise RuntimeError("device offline")
                return "PIXEL"
            if PC_PREPARE in command:
                if stop_during_prepare:
                    launcher.stop()
                if prepare_error:
                    raise RuntimeError("Activity not found")
            if PC_RECEIVE in command and receive_error:
                raise RuntimeError("Activity not found")
            if PC_STOP in command and stop_error:
                raise RuntimeError("device disconnected")
            return "OK"

        with patch(MODULE + "locate_adb", return_value="adb") as locate, \
             patch(MODULE + "_run", side_effect=adb_run), \
             patch(MODULE + "subprocess.Popen") as popen:
            if wait_for_retry:
                launcher.start()
                try:
                    self.assertTrue(launcher.receive_ready.wait(2))
                    # Wait through several worker loops without clicking.
                    self.assertFalse(launcher.stop_event.wait(0.65))
                    self.assertEqual(sum(PC_RECEIVE in c for c in commands), 1)
                finally:
                    launcher.stop()
                    launcher.thread.join(2)
                self.assertFalse(launcher.alive)
            else:
                launcher._run()
            locate.assert_called_once_with(adb_path)
            popen.assert_not_called()
        self.assertEqual(events[-1], ("done", None))
        # Every ADB action except discovery targets the same USB device
        # and only the companion activity. No scrcpy/official-app command.
        for command in commands:
            if command[-1] != "get-serialno":
                self.assertEqual(command[:3], ["adb", "-s", "PIXEL"])
                self.assertEqual(command[-1], PROBE_COMPONENT)
                self.assertNotIn(PC_START, command)
                self.assertNotIn("force-stop", command)
        return events, commands

    @staticmethod
    def actions(commands):
        return [c[-3] for c in commands if c[-1] == PROBE_COMPONENT]

    def test_play_start_requests_prepare_and_receive_once_then_stops(self):
        events, commands = self.exercise()
        self.assertIn(("ready", ("adb", "PIXEL")), events)
        self.assertEqual(self.actions(commands), [PC_PREPARE, PC_RECEIVE, PC_STOP])
        self.assertTrue(any(k == "status" and "公式アプリは操作していません" in v for k,v in events))

    def test_prepare_failure_does_not_request_receive(self):
        events, commands = self.exercise(prepare_error=True)
        self.assertEqual(self.actions(commands), [PC_PREPARE, PC_STOP])
        self.assertTrue(any(k == "status" and "再試行" in v for k,v in events))

    def test_no_actions_when_usb_offline(self):
        events, commands = self.exercise(preflight_error=True)
        self.assertFalse(any(k == "ready" for k,v in events))
        self.assertEqual(len(commands), 1)

    def test_stop_before_pc_receivers_ready(self):
        _, commands = self.exercise(stop_before_android=True)
        self.assertEqual(self.actions(commands), [])

    def test_stop_during_prepare_prevents_receive(self):
        _, commands = self.exercise(stop_during_prepare=True)
        self.assertEqual(self.actions(commands), [PC_PREPARE, PC_STOP])

    def test_explicit_retry_only_once(self):
        _, commands = self.exercise(retry=True)
        self.assertEqual(self.actions(commands), [PC_PREPARE, PC_RECEIVE, PC_RECEIVE, PC_STOP])

    def test_failed_prepare_can_be_retried_explicitly(self):
        _, commands = self.exercise(prepare_error=True, retry=True)
        self.assertEqual(self.actions(commands), [PC_PREPARE, PC_PREPARE, PC_STOP])

    def test_failed_receive_is_not_automatically_retried(self):
        _, commands = self.exercise(receive_error=True, wait_for_retry=True)
        self.assertEqual(self.actions(commands), [PC_PREPARE, PC_RECEIVE, PC_STOP])

    def test_successful_request_is_not_repeated(self):
        _, commands = self.exercise(wait_for_retry=True)
        self.assertEqual(self.actions(commands), [PC_PREPARE, PC_RECEIVE, PC_STOP])

    def test_receive_not_allowed_before_prepare_or_after_stop(self):
        launcher = PlayLauncher(lambda *args: None)
        self.assertFalse(launcher.request_receive())
        launcher.receive_ready.set()
        launcher.stop()
        self.assertFalse(launcher.request_receive())

    def test_stop_command_failure_warns(self):
        events, _ = self.exercise(stop_error=True)
        self.assertTrue(any(k == "status" and "スマホ側で" in v for k,v in events))
        self.assertFalse(any(k == "status" and "停止済み" in v for k,v in events))

    def test_explicit_adb_path_preserved(self):
        _, commands = self.exercise(adb_path="C:/scrcpy/adb.exe")
        self.assertEqual(self.actions(commands), [PC_PREPARE, PC_RECEIVE, PC_STOP])


if __name__ == "__main__":
    unittest.main()
