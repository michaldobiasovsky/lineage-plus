import unittest

from main import (
    PersonPicker,
    _decode_touchpad_scroll,
    _extract_tag_value,
    _person_matches_search,
    _scroll_pixels_from_wheel,
    _wrap_toolbar_rows,
)


class PersonPickerTests(unittest.TestCase):
    def test_search_matches_names_maiden_name_and_birth_year(self):
        person = {
            "firstName": "Marie",
            "lastName": "Nováková",
            "maidenName": "Dvořáková",
            "birth": "cca 1874",
        }

        self.assertTrue(_person_matches_search(person, "Marie", "Marie Nováková"))
        self.assertTrue(_person_matches_search(person, "Dvořáková", "Marie Nováková"))
        self.assertTrue(_person_matches_search(person, "1874", "Marie Nováková"))
        self.assertFalse(_person_matches_search(person, "1950", "Marie Nováková"))

    def test_popup_birth_year_uses_first_four_digit_year_in_date(self):
        self.assertEqual(PersonPicker._birth_year("cca 12. 4. 1874"), "1874")
        self.assertEqual(PersonPicker._birth_year("neuvedeno"), "")

    def test_compact_button_caption_truncates_long_names(self):
        self.assertEqual(
            PersonPicker._compact_button_caption("Jan Novák", "1900"),
            "Jan Novák (1900)",
        )
        compact = PersonPicker._compact_button_caption(
            "František Dobiášovský starší", "1874", max_length=24
        )
        self.assertLessEqual(len(compact), 24)
        self.assertTrue(compact.endswith("…"))

    def test_extract_tag_value(self):
        tags = ("family-link", "family:fam-123")
        self.assertEqual(_extract_tag_value(tags, "family:"), "fam-123")
        self.assertIsNone(_extract_tag_value(tags, "person:"))


class ToolbarWrapTests(unittest.TestCase):
    def test_puts_all_items_on_one_row_when_wide_enough(self):
        widths = [38, 38, 102, 72, 162, 96, 142, 150, 156]
        total = sum(widths) + 6 * (len(widths) - 1)
        self.assertEqual(
            _wrap_toolbar_rows(widths, total, gap=6),
            [[0, 1, 2, 3, 4, 5, 6, 7, 8]],
        )

    def test_wraps_overflowing_items_onto_following_rows(self):
        widths = [38, 38, 102, 72, 162, 96, 142, 150, 156]
        self.assertEqual(
            _wrap_toolbar_rows(widths, 600, gap=6),
            [[0, 1, 2, 3, 4, 5], [6, 7, 8]],
        )
        self.assertEqual(
            _wrap_toolbar_rows(widths, 350, gap=6),
            [[0, 1, 2, 3], [4, 5], [6, 7], [8]],
        )

    def test_single_oversized_item_gets_its_own_row(self):
        self.assertEqual(
            _wrap_toolbar_rows([200, 100], 50, gap=6),
            [[0], [1]],
        )


class ScrollWheelHelperTests(unittest.TestCase):
    def test_decode_touchpad_scroll_unpacks_signed_dx_and_dy(self):
        self.assertEqual(_decode_touchpad_scroll((5 << 16) | 12), (5, 12))
        packed_neg = ((-4) << 16) | ((-15) & 0xFFFF)
        self.assertEqual(_decode_touchpad_scroll(packed_neg), (-4, -15))
        self.assertEqual(_decode_touchpad_scroll(0), (0, 0))

    def test_scroll_pixels_from_wheel_supports_linux_windows_and_touchpad_deltas(self):
        self.assertEqual(_scroll_pixels_from_wheel(0, 4, "linux"), -36)
        self.assertEqual(_scroll_pixels_from_wheel(0, 5, "linux"), 36)
        self.assertEqual(_scroll_pixels_from_wheel(120, 0, "linux"), -36)
        self.assertEqual(_scroll_pixels_from_wheel(-120, 0, "win32"), 36)
        # Small precision-touchpad deltas must never round down to zero.
        self.assertEqual(_scroll_pixels_from_wheel(1, 0, "win32"), -1)
        self.assertEqual(_scroll_pixels_from_wheel(-1, 0, "win32"), 1)
        self.assertEqual(_scroll_pixels_from_wheel(0, 0, "win32"), 0)


if __name__ == "__main__":
    unittest.main()
