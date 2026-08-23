"""Unit tests for handoff.imports."""
from __future__ import annotations

import json
import unittest

from handoff.imports import (
    MAX_RAW_SIZE,
    ParsedMessage,
    TranscriptPreview,
    detect_format,
    merge_transcripts,
    parse_transcript,
    preview_transcript,
)

CLAUDE_JSONL = (
    json.dumps({
        "type": "user",
        "content": "How do I reset my password?",
        "timestamp": 1700000000,
    })
    + "\n"
    + json.dumps({
        "type": "assistant",
        "content": "You can reset it in settings.",
        "timestamp": 1700000001,
    })
    + "\n"
    + json.dumps({
        "type": "progress",
        "content": "working on it",
    })
    + "\n"
    + json.dumps({
        "type": "tool_use",
        "content": [{"type": "text", "text": "Called tool"}],
    })
    + "\n"
)

CHATGPT_JSON = json.dumps({
    "title": "My conversation",
    "messages": [
        {
            "role": "system",
            "content": "You are helpful.",
            "timestamp": 1699999999,
        },
        {
            "role": "user",
            "content": "Hello there.",
        },
        {
            "role": "assistant",
            "content": "Hello! How can I help?",
        },
    ],
})

MARKDOWN = (
    "# Session notes\n\n"
    "Some preamble that should be ignored.\n\n"
    "## User:\n\n"
    "What is the status?\n\n"
    "## Assistant:\n\n"
    "The build is green.\n\n"
    "## User:\n\n"
    "Great, thanks!\n"
)

MARKDOWN_BOLD = (
    "**User:** Can you help?\n\n"
    "**Assistant:** Of course.\n"
)

PLAINTEXT = (
    "User: Where are my keys?\n"
    "Assistant: On the hook by the door.\n"
)


class DetectFormatTests(unittest.TestCase):
    def test_detect_claude_jsonl(self):
        self.assertEqual(detect_format(CLAUDE_JSONL), "claude_jsonl")

    def test_detect_chatgpt_json(self):
        self.assertEqual(detect_format(CHATGPT_JSON), "chatgpt_json")

    def test_detect_markdown(self):
        self.assertEqual(detect_format(MARKDOWN), "markdown")
        self.assertEqual(detect_format(MARKDOWN_BOLD), "markdown")

    def test_detect_plaintext(self):
        self.assertEqual(detect_format(PLAINTEXT), "plaintext")

    def test_detect_bytes(self):
        self.assertEqual(detect_format(b"User: hi\nAssistant: yo\n"), "plaintext")


class ParseTests(unittest.TestCase):
    def test_parse_claude_jsonl_roles(self):
        messages = parse_transcript(CLAUDE_JSONL)
        roles = [m.role for m in messages]
        self.assertIn("user", roles)
        self.assertIn("assistant", roles)
        self.assertIn("tool", roles)
        self.assertNotIn("progress", roles)

    def test_parse_claude_jsonl_timestamps(self):
        messages = parse_transcript(CLAUDE_JSONL)
        user = [m for m in messages if m.role == "user"][0]
        self.assertEqual(user.timestamp, 1700000000)

    def test_parse_chatgpt_roles(self):
        messages = parse_transcript(CHATGPT_JSON)
        roles = [m.role for m in messages]
        self.assertEqual(roles, ["system", "user", "assistant"])

    def test_parse_markdown(self):
        messages = parse_transcript(MARKDOWN)
        roles = [m.role for m in messages]
        self.assertEqual(roles, ["user", "assistant", "user"])
        self.assertIn("The build is green.", [m.content for m in messages])

    def test_parse_markdown_bold(self):
        messages = parse_transcript(MARKDOWN_BOLD)
        roles = [m.role for m in messages]
        self.assertEqual(roles, ["user", "assistant"])

    def test_parse_plaintext(self):
        messages = parse_transcript(PLAINTEXT)
        roles = [m.role for m in messages]
        self.assertEqual(roles, ["user", "assistant"])

    def test_parse_plaintext_no_prefix(self):
        messages = parse_transcript("Just some free text.\nSecond line.")
        self.assertEqual(len(messages), 1)
        self.assertEqual(messages[0].role, "user")

    def test_max_turns_enforced(self):
        text = "".join(
            json.dumps({"type": "user", "content": str(i)}) + "\n"
            for i in range(100)
        )
        messages = parse_transcript(text, max_turns=10)
        self.assertLessEqual(len(messages), 10)

    def test_malformed_jsonl_recovery(self):
        text = (
            "not json at all\n"
            + json.dumps({"type": "user", "content": "ok"})
            + "\n\n"
        )
        messages = parse_transcript(text)
        self.assertEqual(len(messages), 1)
        self.assertEqual(messages[0].content, "ok")


class PreviewTests(unittest.TestCase):
    def test_preview_fields(self):
        preview = preview_transcript(CHATGPT_JSON, filename="chat.json")
        self.assertIsInstance(preview, TranscriptPreview)
        self.assertEqual(preview.format_detected, "chatgpt_json")
        self.assertEqual(preview.turn_count, 3)
        self.assertGreater(preview.approx_tokens, 0)
        self.assertEqual(preview.title, "My conversation")
        self.assertTrue(preview.snippet)

    def test_preview_claude(self):
        preview = preview_transcript(CLAUDE_JSONL)
        self.assertEqual(preview.format_detected, "claude_jsonl")
        self.assertGreaterEqual(preview.turn_count, 3)

    def test_preview_returns_parsed_messages(self):
        preview = preview_transcript(MARKDOWN)
        self.assertEqual([m.role for m in preview.messages], ["user", "assistant", "user"])


class MergeTests(unittest.TestCase):
    def test_merge_sequential(self):
        a = [ParsedMessage("user", "one"), ParsedMessage("assistant", "two")]
        b = [ParsedMessage("user", "three")]
        merged = merge_transcripts([a, b])
        self.assertEqual([m.content for m in merged], ["one", "two", "three"])

    def test_merge_by_timestamp(self):
        a = [
            ParsedMessage("user", "late", timestamp=200),
            ParsedMessage("assistant", "early", timestamp=100),
        ]
        merged = merge_transcripts([a])
        self.assertEqual([m.content for m in merged], ["early", "late"])

    def test_merge_untimestamped_after_timestamped(self):
        a = [ParsedMessage("user", "ts", timestamp=100)]
        b = [ParsedMessage("assistant", "no_ts")]
        merged = merge_transcripts([a, b])
        self.assertEqual([m.content for m in merged], ["ts", "no_ts"])

    def test_merge_accepts_previews(self):
        preview = preview_transcript(CHATGPT_JSON)
        merged = merge_transcripts([preview.messages])
        self.assertEqual(len(merged), 3)


class SizeCapTests(unittest.TestCase):
    def test_oversized_input_refused(self):
        small = b"x" * 1024
        with self.assertRaises(ValueError):
            parse_transcript(small * (MAX_RAW_SIZE // 1024 + 1))

    def test_detect_oversized_input_refused(self):
        small = b"x" * 1024
        with self.assertRaises(ValueError):
            detect_format(small * (MAX_RAW_SIZE // 1024 + 1))

    def test_preview_oversized_input_refused(self):
        small = b"x" * 1024
        with self.assertRaises(ValueError):
            preview_transcript(small * (MAX_RAW_SIZE // 1024 + 1))


if __name__ == "__main__":
    unittest.main()
