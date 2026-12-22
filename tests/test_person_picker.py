import unittest

from main import (
    PersonPicker,
    _blend_hex,
    _decode_touchpad_scroll,
    _extract_tag_value,
    _minimap_local_coords,
    _minimap_point_to_scroll,
    _minimap_transform,
    _minimap_viewport_rect,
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


class MinimapGeometryTests(unittest.TestCase):
    def test_minimap_transform_fits_and_centers_graph_preserving_aspect(self):
        scale, off_x, off_y = _minimap_transform(
            graph_width=2000, graph_height=1000, map_width=220, map_height=140, padding=10
        )
        self.assertAlmostEqual(scale, 0.1)
        self.assertAlmostEqual(off_x, 10.0)
        self.assertAlmostEqual(off_y, 20.0)

        scale_tall, off_x_tall, off_y_tall = _minimap_transform(
            graph_width=500, graph_height=2000, map_width=220, map_height=140, padding=10
        )
        self.assertAlmostEqual(scale_tall, 0.06)
        self.assertAlmostEqual(off_y_tall, 10.0)
        self.assertAlmostEqual(off_x_tall, (220 - 500 * 0.06) / 2)

    def test_minimap_viewport_rect_projects_scroll_fractions_and_enforces_min_size(self):
        scale, off_x, off_y = _minimap_transform(2000, 1000, 220, 140, padding=10)
        rx0, ry0, rx1, ry1 = _minimap_viewport_rect(
            (0.25, 0.75), (0.2, 0.6), 2000, 1000, scale, off_x, off_y
        )
        self.assertAlmostEqual(rx0, 60.0)
        self.assertAlmostEqual(rx1, 160.0)
        self.assertAlmostEqual(ry0, 40.0)
        self.assertAlmostEqual(ry1, 80.0)

        # Tiny zoomed-in viewport still renders at least min_size px.
        tx0, ty0, tx1, ty1 = _minimap_viewport_rect(
            (0.5, 0.505), (0.5, 0.505), 2000, 1000, scale, off_x, off_y, min_size=6.0
        )
        self.assertGreaterEqual(tx1 - tx0, 6.0)
        self.assertGreaterEqual(ty1 - ty0, 6.0)

    def test_minimap_click_centers_viewport_and_clamps_to_bounds(self):
        scale, off_x, off_y = _minimap_transform(2000, 1000, 220, 140, padding=10)
        # Center of minimap -> viewport of span 0.4 x 0.4 should start at 0.3, 0.3
        tx, ty = _minimap_point_to_scroll(
            110.0, 70.0, (0.0, 0.4), (0.0, 0.4), 2000, 1000, scale, off_x, off_y
        )
        self.assertAlmostEqual(tx, 0.3)
        self.assertAlmostEqual(ty, 0.3)

        # Clicking far past bottom-right clamps cleanly to 1 - span (0.6, 0.6).
        cx, cy = _minimap_point_to_scroll(
            220.0, 140.0, (0.0, 0.4), (0.0, 0.4), 2000, 1000, scale, off_x, off_y
        )
        self.assertAlmostEqual(cx, 0.6)
        self.assertAlmostEqual(cy, 0.6)

        # Clicking top-left clamps to 0.0, 0.0.
        lx, ly = _minimap_point_to_scroll(
            0.0, 0.0, (0.2, 0.6), (0.2, 0.6), 2000, 1000, scale, off_x, off_y
        )
        self.assertAlmostEqual(lx, 0.0)
        self.assertAlmostEqual(ly, 0.0)

    def test_blend_hex_and_minimap_hit_detection(self):
        self.assertEqual(_blend_hex("#ffffff", "#000000", 0.0), "#000000")
        self.assertEqual(_blend_hex("#ffffff", "#000000", 1.0), "#ffffff")
        self.assertEqual(_blend_hex("#ff0000", "#0000ff", 0.5), "#800080")

        # Bottom-left box for canvas height 600: x in [12, 232], y in [448, 588]
        self.assertEqual(_minimap_local_coords(22, 468, 600), (10.0, 20.0))
        self.assertIsNone(_minimap_local_coords(5, 500, 600))
        self.assertIsNone(_minimap_local_coords(300, 500, 600))
        self.assertIsNone(_minimap_local_coords(100, 100, 600))


if __name__ == "__main__":
    unittest.main()
