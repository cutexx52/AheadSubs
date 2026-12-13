import unittest
from unittest.mock import Mock, call

from aheadsubs.adapters.potplayer import ForegroundHotkeys, parse_hotkey


class HotkeysTest(unittest.TestCase):
    def test_only_reserve_while_focused_and_reject_stale_commands(self):
        user = Mock()
        keys = ForegroundHotkeys(user, {})
        keys.focus(None)
        user.RegisterHotKey.assert_not_called()
        keys.focus(100)
        keys.focus(100)
        self.assertEqual(user.RegisterHotKey.call_args_list, [
            call(None, 1, 0x4003, ord("J")), call(None, 2, 0x4003, ord("K"))])
        self.assertEqual(keys.command(1, 100), "--pot-hwnd")
        self.assertIsNone(keys.command(1, 200))
        keys.focus(200)
        self.assertEqual(keys.command(2, 200), "--pot-stop-hwnd")
        self.assertIsNone(keys.command(2, 100))
        user.UnregisterHotKey.reset_mock()
        keys.focus(None)
        self.assertEqual(user.UnregisterHotKey.call_args_list, [call(None, 1), call(None, 2)])
        self.assertIsNone(keys.command(1, 200))

    def test_conflict_keeps_other_action_and_retries_on_refocus(self):
        user = Mock()
        user.RegisterHotKey.side_effect = [False, True, True, True]
        keys = ForegroundHotkeys(user, {"pot_start_key": "Alt+Shift+F11", "pot_stop_key": "Ctrl+9"})
        keys.focus(123)
        self.assertEqual(user.RegisterHotKey.call_args_list, [
            call(None, 1, 0x4005, 0x7A), call(None, 2, 0x4002, ord("9"))])
        self.assertIsNone(keys.command(1, 123))
        self.assertEqual(keys.command(2, 123), "--pot-stop-hwnd")
        keys.focus(None)
        user.UnregisterHotKey.assert_called_once_with(None, 2)
        self.assertEqual(keys.unavailable, ("start",))
        keys.focus(123)
        self.assertFalse(keys.unavailable)
        self.assertEqual(keys.command(1, 123), "--pot-hwnd")

    def test_invalid_combinations(self):
        for key in ("", "J", "Shift+X", "Alt+F12", "Ctrl+F0", "Ctrl+AA", "Alt+Ctrl+K"):
            with self.subTest(key=key), self.assertRaises(ValueError):
                parse_hotkey(key)
