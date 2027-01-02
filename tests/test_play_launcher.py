import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from experiments.companion.play_launcher import (
    DEFAULT_OPTIONS, OFFICIAL_APP, PC_START, PC_PREPARE, PC_RECEIVE, PC_STOP, PROBE_COMPONENT,
    PlayLauncher, build_scrcpy_command, companion_command, find_scrcpy, parse_options, usb_serial,
)


class SettingsTests(unittest.TestCase):
    def test_same_device_and_official_app_are_fixed(self):
        cmd = build_scrcpy_command("C:/My Apps/scrcpy.exe", "PIXEL", DEFAULT_OPTIONS)
        self.assertEqual(cmd[:3], ["C:/My Apps/scrcpy.exe", "--serial", "PIXEL"])
        self.assertEqual(cmd[-1], f"--start-app={OFFICIAL_APP}")
        self.assertIn("--new-display=1920x1080", cmd)
        self.assertIn("--audio-codec=raw", cmd)
        self.assertIn("--window-x=2000", cmd)

    def test_target_options_are_rejected(self):
        for option in ("--serial=other", "-s other", "-sother", "-d", "--select-usb",
                       "-e", "--select-tcpip", "--start-app=other", "--tcpip=1.2.3.4",
                       "--otg", "--no-video", '--window-title="unterminated'):
            with self.subTest(option=option), self.assertRaises(ValueError):
                parse_options(option)

    def test_display_default_and_quoted_title(self):
        self.assertEqual(parse_options('--window-title="My Darts"'),
                         ["--window-title=My Darts", "--new-display=1920x1080"])
        self.assertEqual(parse_options("--new-display=1280x720"), ["--new-display=1280x720"])

    def test_find_explicit_file(self):
        with tempfile.TemporaryDirectory() as d:
            exe = Path(d)/"scrcpy.exe"
            self.assertIsNone(find_scrcpy(str(exe)))
            exe.touch()
            self.assertEqual(find_scrcpy(str(exe)), str(exe.resolve()))

    def test_usb_serial_ignores_adb_startup_stderr(self):
        with patch("experiments.companion.play_launcher.subprocess.run",
                   return_value=subprocess.CompletedProcess([], 0, "PIXEL123\n", "* daemon started\n")) as run:
            self.assertEqual(usb_serial("adb"), "PIXEL123")
            self.assertEqual(run.call_args.args[0], ["adb", "-d", "get-serialno"])
        with patch("experiments.companion.play_launcher.subprocess.run",
                   return_value=subprocess.CompletedProcess([], 0, "unknown\n", "")):
            with self.assertRaises(RuntimeError):
                usb_serial("adb")

    def test_only_explicit_start_and_stop_to_own_activity(self):
        cmd = companion_command("adb", "PIXEL", PC_PREPARE)
        self.assertEqual(cmd[:4], ["adb", "-s", "PIXEL", "shell"])
        self.assertEqual(cmd[-4:], ["-a", PC_PREPARE, "-n", PROBE_COMPONENT])
        self.assertIn("--display", cmd)
        with self.assertRaises(ValueError):
            companion_command("adb", "PIXEL", "other")
        with self.assertRaises(ValueError):
            companion_command("adb", "PIXEL", PC_START)  # unsafe legacy automatic action


class LifecycleTests(unittest.TestCase):
    def exercise(self, *, restart=False, start_error=False, preflight_error=False,
                 stop_before_android=False, stop_error=False, manual_receive=False, receive_error=False):
        events, commands = [], []
        launcher = None
        def emit(kind, value):
            events.append((kind, value))
            if kind == "ready" and stop_before_android:
                launcher.stop()
            if kind == "receive_available":
                if manual_receive and not any(PC_RECEIVE in c for c in commands):
                    self.assertTrue(launcher.request_receive())
                    self.assertFalse(launcher.request_receive())  # duplicate click while pending
                else:
                    launcher.stop()
        with tempfile.TemporaryDirectory() as d:
            path = Path(d)/"scrcpy.exe"
            path.touch()
            launcher = PlayLauncher(str(path), DEFAULT_OPTIONS, emit, restart_official=restart,
                                    data_dir=Path(d)/"data")
            process = Mock()
            process.poll.return_value = None
            def adb_run(command, **kwargs):
                commands.append(command)
                if command[-1] == "get-serialno":
                    if preflight_error:
                        raise RuntimeError("device offline")
                    return "PIXEL"
                if PC_PREPARE in command and start_error:
                    raise RuntimeError("Activity not found")
                if PC_RECEIVE in command and receive_error:
                    raise RuntimeError("Activity not found")
                if PC_STOP in command and stop_error:
                    raise RuntimeError("device disconnected")
                return "OK"
            with patch("experiments.companion.play_launcher.locate_adb", return_value="adb"), \
                 patch("experiments.companion.play_launcher._run", side_effect=adb_run), \
                 patch("experiments.companion.play_launcher.subprocess.Popen", return_value=process) as popen:
                launcher._run()
            if preflight_error:
                popen.assert_not_called()
                process.terminate.assert_not_called()
            else:
                popen.assert_called_once()
                self.assertEqual(popen.call_args.kwargs["env"]["ADB"], "adb")
                self.assertEqual(popen.call_args.args[0][1:3], ["--serial", "PIXEL"])
                self.assertEqual(popen.call_args.kwargs["cwd"], str(path.parent))
                process.terminate.assert_called_once()
                process.wait.assert_called_once()
                self.assertEqual(len(list((Path(d)/"data").glob("scrcpy-*.log"))), 1)
            self.assertEqual(events[-1], ("done", None))
        return events, commands

    def test_start_stop_and_no_force_stop_by_default(self):
        events, commands = self.exercise()
        self.assertIn(("ready", ("adb", "PIXEL")), events)
        self.assertTrue(any(PC_PREPARE in c for c in commands))
        self.assertFalse(any(PC_START in c or PC_RECEIVE in c for c in commands))
        self.assertTrue(any(PC_STOP in c for c in commands))
        self.assertFalse(any("force-stop" in c for c in commands))

    def test_opt_in_official_restart(self):
        _, commands = self.exercise(restart=True)
        self.assertIn(["adb", "-s", "PIXEL", "shell", "am", "force-stop", OFFICIAL_APP], commands)
        self.assertLess(next(i for i,c in enumerate(commands) if "force-stop" in c),
                        next(i for i,c in enumerate(commands) if PC_PREPARE in c))

    def test_manual_fallback_if_probe_activity_missing(self):
        events, commands = self.exercise(start_error=True)
        self.assertIn(("ready", ("adb", "PIXEL")), events)
        self.assertTrue(any(k == "status" and "手動" in v for k,v in events))
        self.assertTrue(any(PC_STOP in c for c in commands))

    def test_no_actions_when_usb_offline(self):
        events, commands = self.exercise(preflight_error=True)
        self.assertFalse(any(k == "ready" for k,v in events))
        self.assertEqual(len(commands), 1)

    def test_stop_before_android_request(self):
        _, commands = self.exercise(stop_before_android=True)
        self.assertFalse(any(PC_START in c or PC_PREPARE in c or PC_RECEIVE in c or PC_STOP in c for c in commands))

    def test_receive_needs_explicit_click_and_sends_only_once(self):
        events, commands = self.exercise(manual_receive=True)
        self.assertTrue(any(PC_PREPARE in c for c in commands))
        self.assertEqual(sum(PC_RECEIVE in c for c in commands), 1)
        self.assertFalse(any(PC_START in c for c in commands))
        self.assertTrue(any(k == "status" and "開始を要求" in v for k,v in events))

    def test_failed_receive_is_not_automatically_retried(self):
        events, commands = self.exercise(manual_receive=True, receive_error=True)
        self.assertEqual(sum(PC_RECEIVE in c for c in commands), 1)
        self.assertTrue(any(k == "status" and "開始要求に失敗" in v for k,v in events))

    def test_receive_not_allowed_before_prepare_or_after_stop(self):
        launcher = PlayLauncher("fake", "", lambda *args: None)
        self.assertFalse(launcher.request_receive())
        launcher.receive_ready.set()
        launcher.stop()
        self.assertFalse(launcher.request_receive())

    def test_stop_command_failure_warns(self):
        events, _ = self.exercise(stop_error=True)
        self.assertTrue(any(k == "status" and "スマホ側で" in v for k,v in events))
        self.assertFalse(any(k == "status" and v == "一括起動: 停止済み" for k,v in events))


if __name__ == "__main__":
    unittest.main()
