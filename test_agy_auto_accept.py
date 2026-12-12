import unittest

from agy_auto_accept import detect_approval, looks_like_approval


class TestDetectApproval(unittest.TestCase):
    def test_file_edit_without_esc_to_cancel(self) -> None:
        text = """\
C:/Users/Usuario/Documents/GitHub/VideosIA/src/Root.tsx  +1
  1     import { MarsOrbiter1999Short, MarsStoryboard } from
        "./MarsOrbiter1999Short";
  2  +  import { CoinsRiddleShort, CoinsStoryboard } from
        "./CoinsRiddleShort";
  3     import radioStoryboardData from "../public/storyboard.json";

  shift+tab to auto-approve file edits
Accept this file edit?
> 1. Yes, accept this change
  2. No, reject this change
"""
        result = detect_approval(text)
        self.assertIsNotNone(result)
        self.assertEqual(result["question"], "Accept this file edit?")
        self.assertEqual(result["option_1"], "> 1. Yes, accept this change")
        self.assertTrue(looks_like_approval(text))

    def test_file_creation_with_esc_to_cancel(self) -> None:
        text = """\
Allow creation of this file?
> 1. Yes, allow creation
  2. No, deny creation
esc to cancel
"""
        result = detect_approval(text)
        self.assertIsNotNone(result)
        self.assertEqual(result["question"], "Allow creation of this file?")
        self.assertTrue(looks_like_approval(text))

    def test_command_execution_three_options_and_unicode_cursor(self) -> None:
        text = """\
Run command `npm test`?
❯ 1. Yes, allow once
  2. Yes, allow always for this project
  3. No, deny
esc to cancel
"""
        result = detect_approval(text)
        self.assertIsNotNone(result)
        self.assertEqual(result["question"], "Run command `npm test`?")

    def test_ansi_codes_stripped(self) -> None:
        text = (
            "\x1b[1mAccept this file edit?\x1b[0m\n"
            "\x1b[32m>\x1b[0m \x1b[1m1. Yes, accept this change\x1b[0m\n"
            "  2. No, reject this change\n"
        )
        self.assertTrue(looks_like_approval(text))

    def test_status_bar_below_menu_keeps_stable_signature(self) -> None:
        base = """\
src/App.tsx +2
Accept this file edit?
> 1. Yes, accept this change
  2. No, reject this change
"""
        tick1 = detect_approval(base + "status: waiting (3s)\n")
        tick2 = detect_approval(base + "status: waiting (5s)\n")
        self.assertIsNotNone(tick1)
        self.assertIsNotNone(tick2)
        self.assertEqual(tick1["signature"], tick2["signature"])

    def test_consecutive_different_file_edits_produce_different_signatures(self) -> None:
        edit_a = """\
C:/proj/src/Root.tsx  +1
  shift+tab to auto-approve file edits
Accept this file edit?
> 1. Yes, accept this change
  2. No, reject this change
"""
        edit_b = """\
C:/proj/src/Coins.tsx  +5
  shift+tab to auto-approve file edits
Accept this file edit?
> 1. Yes, accept this change
  2. No, reject this change
"""
        res_a = detect_approval(edit_a)
        res_b = detect_approval(edit_b)
        self.assertIsNotNone(res_a)
        self.assertIsNotNone(res_b)
        self.assertNotEqual(res_a["signature"], res_b["signature"])

    def test_cursor_moved_to_option_2_is_not_auto_accepted(self) -> None:
        text = """\
Accept this file edit?
  1. Yes, accept this change
> 2. No, reject this change
"""
        self.assertFalse(looks_like_approval(text))

    def test_mcp_tool_six_wrapped_options_with_status_lines(self) -> None:
        text = """\
elevenlabs/check_subscription

Allow calling this tool?
> 1. Yes, allow tool call
  2. Yes, and always allow tool 'elevenlabs/check_subscription' in this
conversation
  3. Yes, and always allow tool 'elevenlabs/check_subscription' (Persist to
settings.json)
  4. No, deny tool call
  5. No, and always deny tool 'elevenlabs/check_subscription' in this
conversation
  6. No, and always deny tool 'elevenlabs/check_subscription' (Persist to
settings.json)
esc to cancel
model: gemini | workspace: VideosIA
status: waiting
"""
        result = detect_approval(text)
        self.assertIsNotNone(result)
        self.assertEqual(result["question"], "Allow calling this tool?")
        self.assertEqual(result["option_1"], "> 1. Yes, allow tool call")
        self.assertIn("6. No, and always deny tool", result["signature"])
        self.assertNotIn("status: waiting", result["signature"])

    def test_old_dialog_in_scrollback_is_ignored(self) -> None:
        text = """\
Accept this file edit?
> 1. Yes, accept this change
  2. No, reject this change
Line 1 of subsequent output
Line 2 of subsequent output
Line 3 of subsequent output
Line 4 of subsequent output
Line 5 of subsequent output
Line 6 of subsequent output
Line 7 of subsequent output
"""
        self.assertFalse(looks_like_approval(text))

    def test_non_approval_multiple_choice_is_ignored(self) -> None:
        text = """\
Which framework do you prefer?
> 1. React
  2. Vue
  3. Svelte
"""
        self.assertFalse(looks_like_approval(text))

    def test_plain_markdown_blockquote_is_ignored(self) -> None:
        text = """\
Summary of changes:
> 1. Yes, the file was updated successfully.
Done.
"""
        self.assertFalse(looks_like_approval(text))


if __name__ == "__main__":
    unittest.main()
