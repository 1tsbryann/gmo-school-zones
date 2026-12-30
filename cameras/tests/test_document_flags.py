"""Synthetic mixed-camera rosters. Blank cells are not affirmative evidence."""

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import document_flags as flags

HEAD = (
    "Safety Camera Location",
    "Speed Enforcement",
    "Red Light Enforcement",
    "School Zone Enforcement",
    "Currently Active",
    "Has Beacon/Flasher",
)
PAIR = "EB Oak Ave @ River Road"


def table(*rows, header=HEAD):
    def row(tag, cells):
        return "<tr>" + "".join(f"<{tag}>{c}</{tag}>" for c in cells) + "</tr>"

    return (
        "<table><thead>"
        + row("th", header)
        + "</thead><tbody>"
        + "".join(row("td", values) for values in rows)
        + "</tbody></table>"
    ).encode()


class MixedEnforcement(unittest.TestCase):
    def test_column_roles_and_active_status(self):
        for speed, red, school, active, expected in [
            ("", "Yes", "", "Yes", "active-listed"),
            ("Yes", "Yes", "Yes", "No", "inactive-listed"),
            ("", "Yes", "", "", None),
            ("", "Yes", "", "Unknown", None),
            ("", "No", "", "Yes", "other-camera"),
            ("", "&nbsp;", "Yes", "No", "other-camera"),
            ("Yes", "", "", "Yes", "other-camera"),
            ("", "", "", "No", "inactive-listed"),
            ("", "", "", "Yes", None),
            ("", "Maybe", "Yes", "Yes", None),
        ]:
            with self.subTest(expected=expected, red=red, school=school):
                page = table((PAIR, speed, red, school, active, "Yes"))
                self.assertEqual(
                    [("Oak Ave", "River Road", expected)] if expected else [], flags.read(page)
                )

    def test_reordered_exact_headers_and_unsupported_schema(self):
        header = ("Currently Active?", "Intersection", "Red-Light Enforcement")
        row = ("yes", "WB River Road &amp; Oak Ave", "<strong>YES</strong>")
        self.assertEqual(
            [("River Road", "Oak Ave", "active-listed")], flags.read(table(row, header=header))
        )
        for head in [
            ("Status", "Location", "Red Light Camera"),
            ("Active", "Camera Location", "Red Light Enforcement Removed"),
            ("Active", "Location", "Red Light Camera", "Red Light Enforcement"),
            ("Active", "Location", "Speed Enforcement"),
        ]:
            self.assertEqual(
                [], flags.read(table(row + ("Yes",) * (len(head) - len(row)), header=head))
            )

    def test_visible_order_and_conflicts(self):
        positive = (PAIR, "", "Yes", "", "Yes", "")
        negative = ("River Road @ Oak Ave", "", "Yes", "", "No", "")
        self.assertEqual(1, len(flags.read(table(positive, positive))))
        for doc in (table(positive, negative), table(negative) + table(positive)):
            self.assertEqual(["conflicting"], [r[2] for r in flags.read(doc)])
        active = table(positive)
        for doc in [
            b"<template>" + active + b"</template>",
            b"<script>" + active + b"</script>",
            active.replace(b"<table>", b"<table hidden>"),
            active.replace(b"<td>Yes", b"<td style='display:none'>Yes"),
            active.replace(b"<td>Yes", b"<td rowspan='2'>Yes"),
            active.replace(b"<td>Yes", b"<td colspan='2'>Yes"),
            active.replace(b"<td>Yes", b"<td><del>Yes</del>"),
            active.replace(b"<td>Yes", b"<td><input value='Yes'>"),
            active.replace(b"<td>Yes", b"<td>" + active),
            active.replace(b"</table>", b""),
            active.replace(b"</td>", b""),
            active.replace(b"<td></td>", b"", 1),
            active.replace(PAIR.encode(), b"School speed camera"),
            active.replace(PAIR.encode(), b"River Road @ Oak Ave @ Lake Street"),
            active.replace(PAIR.encode(), b"500 block Main Street"),
            active.replace(PAIR.encode(), b"Proposed Oak Ave @ River Road"),
            b"%PDF-" + active,
        ]:
            self.assertEqual([], flags.read(doc), doc[:220])

    def test_restriction_or_termination_notes_block_active_claim(self):
        header = ("Intersection", "Red Light Enforcement", "Active", "Notes")
        for note in ["Under construction", "Decommissioned", "Left turns only", "2025-08-02"]:
            page = table((PAIR, "Yes", "Yes", note), header=header)
            self.assertEqual(["conflicting"], [x[2] for x in flags.read(page)])

    def test_no_column_state_leak(self):
        header = ("Camera Location", "Red Light Camera", "Active")
        empty = table(header=header)
        unrelated = table((PAIR, "Yes", "Yes"), header=("Trip", "Paid", "Repeats"))
        self.assertFalse(flags.read(empty + unrelated))
        self.assertFalse(flags.read(b""))
        self.assertFalse(flags.read(b"<table>\xff</table>"))


if __name__ == "__main__":
    unittest.main()
