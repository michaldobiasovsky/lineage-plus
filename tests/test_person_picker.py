import unittest

from main import PersonPicker, _person_matches_search, _wrap_toolbar_rows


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


if __name__ == "__main__":
    unittest.main()
