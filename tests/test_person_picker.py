import unittest

from main import PersonPicker, _person_matches_search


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


if __name__ == "__main__":
    unittest.main()
