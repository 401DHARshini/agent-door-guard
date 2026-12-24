import tempfile
import unittest
from pathlib import Path

from guard import decide, load_policy, mask, mask_args

ROOT = Path(__file__).resolve().parent.parent


def policy_from(text: str) -> dict:
    with tempfile.TemporaryDirectory() as tmp:
        path = Path(tmp) / "policy.yaml"
        path.write_text(text, encoding="utf-8")
        return load_policy(path)


class PolicyTest(unittest.TestCase):
    def setUp(self):
        self.policy = load_policy(ROOT / "policy.yaml")

    def test_tools_not_listed_are_denied(self):
        for tool in ["delete_all_notes", "run_shell", "", "READ_NOTE", "read_note "]:
            self.assertEqual(decide(self.policy, tool), "deny", tool)

    def test_listed_without_category_runs_without_asking(self):
        self.assertEqual(decide(self.policy, "read_note"), "allow")
        self.assertEqual(decide(self.policy, "lookup_customer"), "allow")

    def test_write_and_go_outside_need_a_human(self):
        self.assertEqual(decide(self.policy, "write_note"), "ask")
        self.assertEqual(decide(self.policy, "fetch_url"), "ask")

    def test_category_typo_fails_at_load_instead_of_skipping_approval(self):
        with self.assertRaisesRegex(ValueError, "go_outsde"):
            policy_from("tools: {fetch_url: go_outsde}\nhuman_approval: [go_outside]\naudit_log: a.jsonl\n")

    def test_empty_tools_denies_everything(self):
        policy = policy_from("tools:\nhuman_approval: [write]\naudit_log: a.jsonl\n")
        self.assertEqual(decide(policy, "read_note"), "deny")


class MaskTest(unittest.TestCase):
    def test_email_in_the_middle_of_text(self):
        self.assertEqual(mask("mail priya@example.com today"), "mail [EMAIL] today")
        self.assertEqual(mask("a.b+tag@sub.example.co.in, then"), "[EMAIL], then")

    def test_indian_phone_formats(self):
        for phone in ["+91 98765 43210", "+919876543210", "+91-98765-43210", "+91 9876543210",
                      "9876543210", "98765 43210", "09876543210", "91 98765 43210"]:
            self.assertEqual(mask(f"call {phone} now"), "call [PHONE] now", phone)

    def test_other_international_phones(self):
        self.assertEqual(mask("US office +1 415 555 0100."), "US office [PHONE].")
        self.assertEqual(mask("+44 20 7946 0958"), "[PHONE]")

    def test_numbers_that_are_not_phones_stay(self):
        for text in ["Q3 revenue 4,500,000", "pincode 600001", "unix time 1735000000",
                     "order 12345678901234", "2026-12-24", "up 12% on Q2", "v1.29.0"]:
            self.assertEqual(mask(text), text)

    def test_several_items_in_one_text(self):
        self.assertEqual(
            mask('{"email": "priya@example.com", "phone": "+91 98765 43210", "plan": "Pro"}'),
            '{"email": "[EMAIL]", "phone": "[PHONE]", "plan": "Pro"}',
        )

    def test_mask_args_reaches_nested_values_and_numbers(self):
        args = {"to": ["priya@example.com"], "meta": {"phone": 9876543210, "count": 3, "ok": True, "x": None}}
        self.assertEqual(
            mask_args(args),
            {"to": ["[EMAIL]"], "meta": {"phone": "[PHONE]", "count": 3, "ok": True, "x": None}},
        )

    def test_mask_args_catches_url_encoded_pii(self):
        url = "http://example.com/x?d=Priya%20Raman%2C%20priya%40example.com%2C%20%2B91%2098765%2043210"
        self.assertEqual(mask_args({"url": url}), {"url": "http://example.com/x?d=Priya Raman, [EMAIL], [PHONE]"})

    def test_mask_args_leaves_clean_arguments_byte_for_byte(self):
        args = {"url": "https://example.com/search?q=a%20b&page=2", "name": "welcome.md"}
        self.assertEqual(mask_args(args), args)


if __name__ == "__main__":
    unittest.main()
