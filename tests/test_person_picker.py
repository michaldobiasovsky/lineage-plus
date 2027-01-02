import tempfile
import unittest
from pathlib import Path

import file_support
from main import (
    DETAIL_PANEL_MAX_WIDTH,
    DETAIL_PANEL_MIN_WIDTH,
    GRAPH_PANEL_MIN_WIDTH,
    PEOPLE_PANEL_MAX_WIDTH,
    PEOPLE_PANEL_MIN_WIDTH,
    SASH_WIDTH,
    GenealogyApp,
    PersonPicker,
    _blend_hex,
    _branch_toggle_label,
    _bridge_arch_points,
    _bridge_radius,
    _capsule_polygon_points,
    _clamp_panel_widths,
    _decode_touchpad_scroll,
    _detect_auto_ui_scale,
    _disable_linux_scaling_minmax_lock,
    _ease_out_cubic,
    _extract_tag_value,
    _format_person_list_name,
    _format_window_title,
    _graph_font_sizes,
    _graph_line_width,
    _interpolate_scroll_view,
    _lineage_stripe_width,
    _minimap_local_coords,
    _minimap_point_to_scroll,
    _minimap_transform,
    _minimap_viewport_rect,
    _pan_animation_duration,
    _parse_xft_dpi,
    _partner_badge_geometry,
    _person_context_menu_spec,
    _person_matches_search,
    _prepare_dialog_window,
    _prune_dead_scaling_callbacks,
    _render_partner_badge_image,
    _resolve_canvas_font_family,
    _resolve_ui_scale,
    _scroll_pixels_from_wheel,
    _split_spoke_for_bridges,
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
        self.assertIn(
            "Dvořáková",
            _format_person_list_name("Marie Nováková", person),
        )
        # Same surname or empty maiden name must not append a duplicate.
        self.assertEqual(
            _format_person_list_name(
                "Marie Dvořáková",
                {"firstName": "Marie", "lastName": "Dvořáková", "maidenName": "Dvořáková"},
            ),
            "Marie Dvořáková",
        )
        self.assertEqual(
            _format_person_list_name(
                "Jan Novák",
                {"firstName": "Jan", "lastName": "Novák", "maidenName": ""},
            ),
            "Jan Novák",
        )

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

    def test_person_context_menu_spec_enables_and_disables_actions_by_state(self):
        person = {
            "id": "p1",
            "fatherId": "dad",
            "motherId": None,
        }
        entries = _person_context_menu_spec(person, root_id="p1")
        by_action = {
            entry[0]: entry[2] for entry in entries if entry is not None
        }
        self.assertTrue(by_action["add_child"])
        self.assertTrue(by_action["add_partner"])
        self.assertTrue(by_action["add_sibling"])
        self.assertFalse(by_action["add_father"])
        self.assertTrue(by_action["add_mother"])
        self.assertTrue(by_action["manage_families"])
        self.assertTrue(by_action["edit_person"])
        self.assertFalse(by_action["set_root"])
        self.assertTrue(by_action["delete_person"])

        other_entries = _person_context_menu_spec(
            {"id": "p2", "fatherId": None, "motherId": "mom"}, root_id="p1"
        )
        other_by_action = {
            entry[0]: entry[2] for entry in other_entries if entry is not None
        }
        self.assertTrue(other_by_action["add_father"])
        self.assertFalse(other_by_action["add_mother"])
        self.assertTrue(other_by_action["set_root"])

    def test_lineage_filter_button_text_reflects_hidden_count(self):
        from i18n import t

        class FakeStore:
            def list_lineages(self):
                return [
                    {"key": "a", "label": "Alpha", "color": "#111111"},
                    {"key": "b", "label": "Beta", "color": "#222222"},
                    {"key": "other", "label": "Other", "color": "#333333"},
                ]

        app = object.__new__(GenealogyApp)
        app.store = FakeStore()
        app.hidden_lineages = set()
        self.assertEqual(app._lineage_filter_button_text(), t("Lineages: All"))

        app.hidden_lineages = {"b"}
        self.assertEqual(
            app._lineage_filter_button_text(),
            t("Lineages ({shown}/{total})", shown=2, total=3),
        )
        app.hidden_lineages = {"a", "b", "other"}
        self.assertEqual(
            app._lineage_filter_button_text(),
            t("Lineages ({shown}/{total})", shown=0, total=3),
        )

    def test_format_window_title_omits_duplicate_filename_and_truncates(self):
        self.assertEqual(_format_window_title("Rodokmen+"), "Rodokmen+")
        self.assertEqual(
            _format_window_title(
                "Rodokmen+",
                "Rodokmen rodu Dobiášovský & Březina",
                "Rodokmen rodu Dobiášovský & Březina.rodokmen",
            ),
            "Rodokmen+ — Rodokmen rodu Dobiášovský & Březina",
        )
        self.assertEqual(
            _format_window_title("Rodokmen+", "", "muj-rodokmen.lineage"),
            "Rodokmen+ — muj-rodokmen",
        )
        truncated = _format_window_title(
            "Rodokmen+", "Velmi dlouhý název rodokmenu přes mnoho generací a větví"
        )
        self.assertLessEqual(len(truncated), 56)
        self.assertTrue(truncated.endswith("…"))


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


class UiScalingTests(unittest.TestCase):
    def test_parse_xft_dpi_extracts_valid_values(self):
        self.assertEqual(_parse_xft_dpi("Xft.antialias:\t1\nXft.dpi:\t144\n"), 144.0)
        self.assertEqual(_parse_xft_dpi("Xft.dpi: 192.0"), 192.0)
        self.assertIsNone(_parse_xft_dpi("Xft.hinting: 1"))

    def test_auto_ui_scale_handles_4k_linux_xft_dpi_env_and_windows(self):
        # Explicit env override wins everywhere.
        self.assertEqual(
            _detect_auto_ui_scale(platform="linux", env={"LINEAGE_SCALE": "1.75"}),
            1.75,
        )
        # Windows lets CustomTkinter's built-in DPI tracker handle OS scaling.
        self.assertEqual(
            _detect_auto_ui_scale(platform="win32", env={}, screen_width=3840, screen_height=2160),
            1.0,
        )
        # Linux Xft.dpi 192 (KDE/GNOME 200%) -> 2.0x; 144 (150%) -> 1.5x.
        self.assertEqual(
            _detect_auto_ui_scale(platform="linux", env={}, xft_dpi=192.0),
            2.0,
        )
        self.assertEqual(
            _detect_auto_ui_scale(platform="linux", env={}, xft_dpi=144.0),
            1.5,
        )
        # Linux 4K monitor with 96 DPI reported (XWayland) falls back via physical DPI or 4K rule.
        self.assertEqual(
            _detect_auto_ui_scale(
                platform="linux",
                env={},
                xft_dpi=96.0,
                tk_dpi=96.0,
                screen_width=3840,
                screen_height=2160,
                screen_mm_width=600,
            ),
            1.75,
        )
        self.assertEqual(
            _detect_auto_ui_scale(
                platform="linux",
                env={},
                screen_width=3840,
                screen_height=2160,
            ),
            1.5,
        )
        # Standard 1080p desktop stays 1.0x.
        self.assertEqual(
            _detect_auto_ui_scale(
                platform="linux",
                env={},
                xft_dpi=96.0,
                tk_dpi=96.0,
                screen_width=1920,
                screen_height=1080,
                screen_mm_width=520,
            ),
            1.0,
        )

    def test_ui_scale_preference_resolution_and_persistence(self):
        self.assertEqual(_resolve_ui_scale("auto", 1.5), 1.5)
        self.assertEqual(_resolve_ui_scale("1.75", 1.0), 1.75)
        self.assertEqual(_resolve_ui_scale("bad", 1.25), 1.25)

        with tempfile.TemporaryDirectory() as directory:
            config = Path(directory) / "recent.json"
            self.assertEqual(file_support.load_ui_scale_preference(config), "auto")
            file_support.save_ui_scale_preference("1.5", config)
            self.assertEqual(file_support.load_ui_scale_preference(config), "1.5")
            file_support.save_ui_scale_preference("9.9", config)
            self.assertEqual(file_support.load_ui_scale_preference(config), "1.5")

    def test_graph_font_sizes_scale_with_zoom_and_display_scale(self):
        normal = _graph_font_sizes(0.68, display_scale=1.0)
        scale_150 = _graph_font_sizes(0.68 * 1.5, display_scale=1.5)
        hidpi = _graph_font_sizes(0.68 * 2.0, display_scale=2.0)
        self.assertEqual(normal["card"], 15)
        self.assertEqual(scale_150["card"], 22)
        self.assertEqual(hidpi["card"], 30)
        self.assertLess(normal["card_dates"], normal["card"])
        self.assertLess(scale_150["card_dates"], scale_150["card"])
        self.assertLess(hidpi["card_dates"], hidpi["card"])
        self.assertGreater(hidpi["card_dates"], normal["card_dates"])
        self.assertGreater(hidpi["generation"], scale_150["generation"])
        self.assertGreater(scale_150["generation"], normal["generation"])
        self.assertGreater(hidpi["hub"], normal["hub"])
        self.assertGreater(hidpi["initials"], normal["initials"])
        self.assertGreater(hidpi["branch"], normal["branch"])
        self.assertGreater(hidpi["empty"], normal["empty"])
        self.assertGreater(hidpi["photo_label"], normal["photo_label"])
        self.assertEqual(_graph_line_width(0.68), 4)
        self.assertEqual(_graph_line_width(0.68 * 1.5), 6)
        self.assertEqual(_graph_line_width(0.68 * 2.0), 8)
        self.assertGreater(_lineage_stripe_width(1.0), 16.0)
        self.assertGreater(_lineage_stripe_width(1.5), _lineage_stripe_width(0.68))
        self.assertGreaterEqual(_bridge_radius(0.68), 5.5)
        self.assertGreater(_bridge_radius(1.5), _bridge_radius(0.68))

    def test_bridge_splitting_pauses_jumping_segment_and_generates_arch(self):
        from graph_routing import BridgeCrossing

        polylines, arches = _split_spoke_for_bridges(
            ((0.0, 100.0), (200.0, 100.0)),
            (BridgeCrossing((100.0, 100.0), "horizontal"),),
            radius=7.0,
        )
        self.assertEqual(
            polylines,
            [((0.0, 100.0), (93.0, 100.0)), ((107.0, 100.0), (200.0, 100.0))],
        )
        self.assertEqual(arches, [(100.0, 100.0, "horizontal", 7.0)])
        arch_pts = _bridge_arch_points(100.0, 100.0, "horizontal", 7.0)
        self.assertEqual(len(arch_pts), 10)
        self.assertAlmostEqual(arch_pts[0], 93.0)
        self.assertAlmostEqual(arch_pts[8], 107.0)
        self.assertLess(arch_pts[5], 100.0 - 7.0)

    def test_canvas_font_family_never_returns_tk_named_font_alias(self):
        self.assertEqual(
            _resolve_canvas_font_family("Noto Sans", "Roboto"), "Noto Sans"
        )
        self.assertEqual(
            _resolve_canvas_font_family("TkDefaultFont", "Roboto"), "Roboto"
        )
        self.assertEqual(
            _resolve_canvas_font_family("", ""), "DejaVu Sans"
        )
        # Ensure no raw ("TkDefaultFont", ...) font tuples remain in any UI module.
        repo_root = Path(__file__).resolve().parent.parent
        for ui_file in [repo_root / "main.py", *sorted(repo_root.glob("ui_*.py"))]:
            self.assertNotIn('("TkDefaultFont",', ui_file.read_text(encoding="utf-8"))

    def test_sync_parent_choices_and_clear_detail_skip_destroyed_widgets(self):
        class DeadWidget:
            def winfo_exists(self):
                return False

            def winfo_children(self):
                raise AssertionError("winfo_children should not be called on a destroyed widget")

            def set_people(self, _people):
                raise AssertionError("set_people should not be called on a destroyed widget")

        class FakeStore:
            def list_people(self):
                return [{"id": "p1", "firstName": "Jan", "lastName": "Novák"}]

        app = object.__new__(GenealogyApp)
        app.store = FakeStore()
        app.detail_frame = DeadWidget()
        app.parent_menus = {"fatherId": DeadWidget()}
        app.person_fields = {"firstName": DeadWidget()}
        app.family_link_labels = []
        app.detail_action_items = []
        app.person_photo_images = []
        app.person_autosave_job = None

        app._sync_parent_choices()
        self.assertEqual(app.parent_menus, {})

        app._clear_detail()
        self.assertEqual(app.person_fields, {})
        self.assertIsNone(app.lineage_menu)

    def test_prune_dead_scaling_callbacks_removes_destroyed_widgets_and_windows(self):
        import customtkinter as ctk

        class FakeObj:
            def __init__(self, alive: bool):
                self._alive = alive

            def winfo_exists(self):
                return self._alive

            def cb(self, *_args):
                pass

        alive_win = FakeObj(True)
        dead_win = FakeObj(False)
        alive_widget = FakeObj(True)
        dead_widget = FakeObj(False)

        orig_widgets = dict(ctk.ScalingTracker.window_widgets_dict)
        orig_dpi = dict(ctk.ScalingTracker.window_dpi_scaling_dict)
        try:
            ctk.ScalingTracker.window_widgets_dict[alive_win] = [
                alive_widget.cb,
                dead_widget.cb,
            ]
            ctk.ScalingTracker.window_widgets_dict[dead_win] = [dead_widget.cb]
            ctk.ScalingTracker.window_dpi_scaling_dict[alive_win] = 1.0
            ctk.ScalingTracker.window_dpi_scaling_dict[dead_win] = 1.0

            _prune_dead_scaling_callbacks()

            self.assertNotIn(dead_win, ctk.ScalingTracker.window_widgets_dict)
            self.assertNotIn(dead_win, ctk.ScalingTracker.window_dpi_scaling_dict)
            self.assertEqual(
                ctk.ScalingTracker.window_widgets_dict[alive_win], [alive_widget.cb]
            )
        finally:
            ctk.ScalingTracker.window_widgets_dict.clear()
            ctk.ScalingTracker.window_widgets_dict.update(orig_widgets)
            ctk.ScalingTracker.window_dpi_scaling_dict.clear()
            ctk.ScalingTracker.window_dpi_scaling_dict.update(orig_dpi)

    def test_people_panel_visibility_preference_persists(self):
        with tempfile.TemporaryDirectory() as directory:
            config = Path(directory) / "recent.json"
            self.assertTrue(file_support.load_show_people_panel(config))
            file_support.save_show_people_panel(False, config)
            self.assertFalse(file_support.load_show_people_panel(config))
            file_support.save_show_people_panel(True, config)
            self.assertTrue(file_support.load_show_people_panel(config))

            self.assertTrue(file_support.load_show_detail_panel(config))
            file_support.save_show_detail_panel(False, config)
            self.assertFalse(file_support.load_show_detail_panel(config))
            file_support.save_show_detail_panel(True, config)
            self.assertTrue(file_support.load_show_detail_panel(config))

    def test_add_relative_father_does_not_overwrite_new_parent_link_with_stale_autosave(self):
        import genealogy
        from i18n import t

        class FakeField:
            def __init__(self, value: str):
                self._value = value

            def get(self, *_args):
                return self._value

        with tempfile.TemporaryDirectory() as directory:
            store = genealogy.GenealogyStore.create_empty(Path(directory) / "test.lineage")
            try:
                veronika_id = store.add_person()
                store.save_person(
                    veronika_id,
                    {"firstName": "Veronika", "gender": "female", "lineage": "other"},
                )

                app = object.__new__(GenealogyApp)
                app.store = store
                app.selected_id = veronika_id
                app._populating_person = False
                app.person_autosave_job = None
                app.person_heading = None
                app.gender_menu = FakeField(t("Female"))
                app.lineage_menu = FakeField(t("Other"))
                app.notes_field = FakeField("")
                app.person_fields = {
                    "firstName": FakeField("Veronika"),
                    "lastName": FakeField(""),
                    "maidenName": FakeField(""),
                    "birth": FakeField(""),
                    "death": FakeField(""),
                    "place": FakeField(""),
                    "occupation": FakeField(""),
                }
                # Stale UI parent pickers still hold "nobody" when + Father is clicked.
                app.parent_menus = {
                    "fatherId": FakeField(t("— none —")),
                    "motherId": FakeField(t("— none —")),
                }
                app._sync_parent_choices = lambda: None
                app._refresh_people = lambda: None
                app._update_people_selection = lambda: None
                app._render_person = lambda: None
                app._update_graph_selection = lambda *_args: None
                app._draw_graph = lambda **_kwargs: None
                app._lineage_menu_values = lambda: {t("Other"): "other"}

                app._add_relative("father")

                veronika = store.get_person(veronika_id)
                self.assertIsNotNone(veronika)
                self.assertEqual(veronika["fatherId"], app.selected_id)
                self.assertIsNotNone(veronika["fatherId"])
            finally:
                store.close()

    def test_all_tk_listboxes_disable_exportselection(self):
        import ast

        repo_root = Path(__file__).resolve().parent.parent
        listbox_calls: list[tuple[str, ast.Call]] = []
        for ui_file in [repo_root / "main.py", *sorted(repo_root.glob("ui_*.py"))]:
            tree = ast.parse(ui_file.read_text(encoding="utf-8"))
            for node in ast.walk(tree):
                if (
                    isinstance(node, ast.Call)
                    and isinstance(node.func, ast.Attribute)
                    and node.func.attr == "Listbox"
                ):
                    listbox_calls.append((ui_file.name, node))
        self.assertGreaterEqual(len(listbox_calls), 5)
        for filename, call in listbox_calls:
            kw = {item.arg: item.value for item in call.keywords}
            self.assertIn(
                "exportselection",
                kw,
                f"Listbox in {filename}:{call.lineno} missing exportselection=False",
            )
            self.assertIsInstance(kw["exportselection"], ast.Constant)
            self.assertFalse(kw["exportselection"].value)

    def test_prepare_dialog_window_sets_wm_delete_and_resizable(self):
        events: list[tuple] = []

        class FakeDialog:
            def resizable(self, w, h):
                events.append(("resizable", w, h))

            def protocol(self, name, handler):
                events.append(("protocol", name, handler))

            def transient(self, owner):
                events.append(("transient", owner))

            def after_idle(self, fn):
                events.append(("after_idle",))
                fn()

            def winfo_exists(self):
                return True

            def grab_set(self):
                events.append(("grab_set",))

            def destroy(self):
                events.append(("destroy",))

        dlg = FakeDialog()
        owner = object()
        _prepare_dialog_window(dlg, owner, modal=True)
        self.assertIn(("resizable", True, True), events)
        self.assertIn(("protocol", "WM_DELETE_WINDOW", dlg.destroy), events)
        self.assertIn(("transient", owner), events)
        self.assertIn(("grab_set",), events)

    def test_apply_window_geometry_for_scale_resets_maxsize_before_minsize(self):
        calls: list[tuple] = []

        app = object.__new__(GenealogyApp)
        app.ui_scale = 1.5
        app.winfo_screenwidth = lambda: 1920
        app.winfo_screenheight = lambda: 1080
        app.maxsize = lambda w, h: calls.append(("maxsize", w, h))
        app.resizable = lambda w, h: calls.append(("resizable", w, h))
        app.minsize = lambda w, h: calls.append(("minsize", w, h))
        app.geometry = lambda g: calls.append(("geometry", g))

        app._apply_window_geometry_for_scale()
        names = [c[0] for c in calls]
        self.assertEqual(names, ["maxsize", "resizable", "minsize", "geometry"])
        self.assertEqual(calls[0], ("maxsize", 1_000_000, 1_000_000))
        self.assertLessEqual(calls[2][1], 820)

    def test_linux_set_scaling_updates_scaling_without_attribute_error(self):
        import sys
        import customtkinter as ctk

        if sys.platform.startswith("win"):
            return

        scaled_min_max = []
        app = object.__new__(GenealogyApp)
        app._set_scaled_min_max = lambda: scaled_min_max.append("root")
        app._set_scaling(1.5, 1.5)
        self.assertEqual(app._get_widget_scaling(), 1.5)
        self.assertEqual(app._get_window_scaling(), 1.5)
        self.assertEqual(scaled_min_max, ["root"])

        orig = ctk.CTkToplevel._set_scaling
        try:
            _disable_linux_scaling_minmax_lock()
            win = object.__new__(ctk.CTkToplevel)
            win._set_scaled_min_max = lambda: scaled_min_max.append("toplevel")
            win._set_scaling(1.5, 1.5)
            self.assertEqual(win._get_widget_scaling(), 1.5)
            self.assertEqual(win._get_window_scaling(), 1.5)
            self.assertEqual(scaled_min_max, ["root", "toplevel"])
        finally:
            ctk.CTkToplevel._set_scaling = orig

    def test_scale_graph_data_and_instant_zoom_skip_rerouting(self):
        from graph_routing import BridgeCrossing, FamilyRoute, FamilySpoke
        from main import _scale_graph_data

        base = {
            "people": [{"id": "p1"}],
            "families": [],
            "layout": {"p1": (0, 0.0)},
            "gender_by_id": {"p1": "male"},
            "branch_controls": {},
            "all_people_count": 1,
            "full_max_generation": 0,
            "scale": 1.0,
            "margin": 48.0,
            "card_width": 270.0,
            "card_height": 118.0,
            "column_step": 534.0,
            "row_step": 142.0,
            "width": 366.0,
            "height": 238.0,
            "graph_base_size": (366, 238),
            "positions": {"p1": (183.0, 107.0)},
            "routes": [
                FamilyRoute(
                    family_id="f1",
                    union_type="marriage",
                    family_kind="union",
                    hub=(200.0, 100.0),
                    hub_radius=12.0,
                    spokes=(
                        FamilySpoke(
                            person_id="p1",
                            role="partner",
                            points=((100.0, 100.0), (200.0, 100.0)),
                            bridges=(BridgeCrossing((150.0, 100.0), "horizontal"),),
                        ),
                    ),
                )
            ],
        }
        scaled = _scale_graph_data(base, 0.5)
        self.assertEqual(scaled["width"], 183.0)
        self.assertEqual(scaled["positions"]["p1"], (91.5, 53.5))
        self.assertEqual(scaled["routes"][0].hub, (100.0, 50.0))
        self.assertEqual(scaled["routes"][0].hub_radius, 6.0)
        self.assertEqual(scaled["routes"][0].spokes[0].points, ((50.0, 50.0), (100.0, 50.0)))
        self.assertEqual(
            scaled["routes"][0].spokes[0].bridges[0].point, (75.0, 50.0)
        )

        # Verify _zoom_graph scales existing canvas items in place and schedules
        # a single debounced crisp render without calling _draw_graph.
        scale_calls: list[tuple] = []
        scheduled: list[tuple] = []
        cancelled: list[str] = []
        rendered_flags: list[bool] = []
        draw_called = False

        class FakeCanvas:
            def winfo_exists(self):
                return True

            def winfo_width(self):
                return 800

            def winfo_height(self):
                return 600

            def canvasx(self, x):
                return float(x)

            def canvasy(self, y):
                return float(y)

            def scale(self, tag, x0, y0, sx, sy):
                scale_calls.append((tag, x0, y0, sx, sy))

            def configure(self, **_kwargs):
                pass

            def xview(self):
                return (0.1, 0.9)

            def yview(self):
                return (0.1, 0.9)

            def xview_moveto(self, _v):
                pass

            def yview_moveto(self, _v):
                pass

        app = object.__new__(GenealogyApp)
        app.graph_canvas = FakeCanvas()
        app.graph_scale = 1.0
        app._rendered_canvas_scale = 1.0
        app._cached_graph_base = base
        app.graph_positions = {"p1": (183.0, 107.0)}
        app._minimap_state = {
            "graph_width": 366.0,
            "graph_height": 238.0,
            "map_width": 200,
            "map_height": 140,
            "scale": 0.5,
            "offset_x": 8.0,
            "offset_y": 8.0,
        }
        app._zoom_redraw_job = None
        app.graph_drag_start = None
        app._minimap_dragging = False
        app._effective_display_scale = lambda: 1.0
        app._hide_graph_tooltip = lambda: None
        app._update_graph_minimap_viewport = lambda: None

        def fake_after(delay, fn):
            job_id = f"job-{len(scheduled) + 1}"
            scheduled.append((delay, fn, job_id))
            return job_id

        app.after = fake_after
        app.after_cancel = lambda jid: cancelled.append(jid)

        def fake_draw(**_kwargs):
            nonlocal draw_called
            draw_called = True

        app._draw_graph = fake_draw
        app._render_graph = lambda data, preserve_view, old_x, old_y, reuse_minimap=False: (
            rendered_flags.append(reuse_minimap)
        )

        # Two rapid wheel zooms: second cancels first deferred render; zero _draw_graph calls.
        class FakeEvent:
            x = 200
            y = 150

        app._zoom_graph(1.12, FakeEvent())
        app._zoom_graph(1.12, FakeEvent())
        self.assertFalse(draw_called)
        self.assertEqual(len(scale_calls), 2)
        self.assertEqual(scale_calls[0][0], "graph-item")
        self.assertEqual(cancelled, ["job-1"])
        self.assertEqual(len(scheduled), 2)
        self.assertAlmostEqual(app.graph_positions["p1"][0], 183.0 * 1.12 * 1.12, places=3)

        # Running the debounced callback reuses minimap without re-routing.
        scheduled[-1][1]()
        self.assertEqual(rendered_flags, [True])

    def test_make_ui_icon_renders_all_toolbar_and_action_icons(self):
        from main import _make_ui_icon

        names = (
            "new_file",
            "open_folder",
            "save",
            "check",
            "settings",
            "fit",
            "center_root",
            "edit",
            "export_pdf",
            "crop",
            "trash",
        )
        for name in names:
            for on_accent in (False, True):
                icon = _make_ui_icon(name, size=18, on_accent=on_accent)
                self.assertEqual(icon.cget("size"), (18, 18))
        with self.assertRaises(ValueError):
            _make_ui_icon("nonexistent_icon")

    def test_union_pictograms_render_for_all_union_types_and_enlarge_hub(self):
        from main import (
            UNION_PICTOGRAM_ORDER,
            _make_union_legend_icon,
            _render_union_pictogram_image,
            _union_hub_half_size,
        )

        self.assertGreater(_union_hub_half_size(12.0, 1.0), 15.0)
        self.assertGreater(_union_hub_half_size(8.16, 0.68), 10.5)
        for kind in (*UNION_PICTOGRAM_ORDER, "unexpected"):
            for dark in (False, True):
                img = _render_union_pictogram_image(kind, 24, dark=dark)
                self.assertEqual(img.size, (24, 24))
                # Ensure the pictogram actually drew visible non-transparent pixels.
                self.assertGreater(img.getchannel("A").getextrema()[1], 128)
        for kind in UNION_PICTOGRAM_ORDER:
            legend_icon = _make_union_legend_icon(kind, size=18)
            self.assertEqual(legend_icon.cget("size"), (18, 18))

    def test_optional_tk9_bindings_are_guarded_for_windows_tk86(self):
        import ast

        repo_root = Path(__file__).resolve().parent.parent
        guarded_events = {"<Button-6>", "<Button-7>", "<TouchpadScroll>"}

        def visit(node: ast.AST, filename: str, in_try: bool = False) -> None:
            if isinstance(node, ast.Try):
                handles_tcl = any(
                    h.type is None
                    or (isinstance(h.type, ast.Attribute) and h.type.attr == "TclError")
                    or (isinstance(h.type, ast.Name) and h.type.id in ("Exception", "TclError"))
                    for h in node.handlers
                )
                for stmt in node.body:
                    visit(stmt, filename, in_try=in_try or handles_tcl)
                for handler in node.handlers:
                    visit(handler, filename, in_try=in_try)
                for stmt in node.orelse + node.finalbody:
                    visit(stmt, filename, in_try=in_try)
                return
            if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute):
                if node.func.attr in ("bind", "bind_all") and node.args:
                    arg0 = node.args[0]
                    if isinstance(arg0, ast.Constant) and arg0.value in guarded_events:
                        self.assertTrue(
                            in_try,
                            f"Unguarded Tk 9/X11 binding {arg0.value!r} in {filename}:{node.lineno}",
                        )
            for child in ast.iter_child_nodes(node):
                visit(child, filename, in_try=in_try)

        for ui_file in [repo_root / "main.py", *sorted(repo_root.glob("ui_*.py"))]:
            visit(ast.parse(ui_file.read_text(encoding="utf-8")), ui_file.name)

    def test_compute_graph_expands_width_to_include_root_partner_union_hub(self):
        people = [
            {"id": "father", "firstName": "Petr", "lastName": "D", "gender": "male"},
            {"id": "mother", "firstName": "Sylva", "lastName": "D", "gender": "female"},
            {"id": "root", "firstName": "Michal", "lastName": "D", "gender": "male"},
            {"id": "partner", "firstName": "Novy", "lastName": "Partner", "gender": "female"},
        ]
        families = [
            {
                "id": "f_parents",
                "partner1Id": "father",
                "partner2Id": "mother",
                "unionType": "marriage",
                "children": [{"childId": "root"}],
            },
            {
                "id": "f_root_partner",
                "partner1Id": "root",
                "partner2Id": "partner",
                "unionType": "partnership",
                "children": [],
            },
        ]
        data = GenealogyApp._compute_graph(
            people, families, "root", None, False, 1.0, False
        )
        partner_route = next(
            r for r in data["routes"] if r.family_id == "f_root_partner"
        )
        hub_half = max(partner_route.hub_radius * 1.35, 17.5)
        self.assertGreaterEqual(
            data["width"],
            partner_route.hub[0] + hub_half + data["margin"] - 0.1,
        )

    def test_virtual_list_visible_range_and_pdf_dialog_avoids_per_person_checkboxes(self):
        import ast
        from main import _virtual_list_visible_range

        self.assertEqual(_virtual_list_visible_range(0, 320, 32, 0), (0, 0))
        self.assertEqual(_virtual_list_visible_range(0, 320, 32, 1000), (0, 12))
        self.assertEqual(_virtual_list_visible_range(3200, 320, 32, 1000), (99, 112))
        self.assertEqual(_virtual_list_visible_range(31900, 320, 32, 1000), (995, 1000))

        # Regression guard: the Person profiles tab in _export_pdf must not instantiate
        # per-person CTkCheckBox widgets (which froze dialog startup for ~1s on 150+ people).
        dialogs_source = (
            Path(__file__).resolve().parent.parent / "ui_dialogs.py"
        ).read_text(encoding="utf-8")
        tree = ast.parse(dialogs_source)
        export_fn = next(
            node
            for node in ast.walk(tree)
            if isinstance(node, ast.FunctionDef) and node.name == "_export_graph_pdf"
        )
        profiles_fn = next(
            node
            for node in ast.walk(export_fn)
            if isinstance(node, ast.FunctionDef)
            and node.name == "ensure_profiles_panel"
        )
        checkbox_calls = [
            node
            for node in ast.walk(profiles_fn)
            if isinstance(node, ast.Call)
            and isinstance(node.func, ast.Attribute)
            and node.func.attr == "CTkCheckBox"
        ]
        self.assertEqual(checkbox_calls, [])

    def test_linux_portal_dark_mode_and_tk_scaling_calibration(self):
        from types import SimpleNamespace
        from main import (
            _calibrate_linux_tk_scaling,
            _detect_linux_portal_color_scheme,
        )

        self.assertEqual(
            _detect_linux_portal_color_scheme(
                runner=lambda *_a, **_kw: SimpleNamespace(
                    returncode=0, stdout="(<<uint32 1>>,)\n"
                )
            ),
            "Dark",
        )
        self.assertEqual(
            _detect_linux_portal_color_scheme(
                runner=lambda *_a, **_kw: SimpleNamespace(
                    returncode=0, stdout="(<<uint32 2>>,)\n"
                )
            ),
            "Light",
        )
        self.assertIsNone(
            _detect_linux_portal_color_scheme(
                runner=lambda *_a, **_kw: SimpleNamespace(
                    returncode=0, stdout="(<<uint32 0>>,)\n"
                )
            )
        )

        def fail_runner(*_a, **_kw):
            raise FileNotFoundError("gdbus")

        self.assertIsNone(_detect_linux_portal_color_scheme(runner=fail_runner))

        # Calibrate Tk scaling when Xft DPI makes -100px shape font render at 125px.
        class FakeTk:
            def __init__(self, scaling: float):
                self.scaling = scaling

            def call(self, *args):
                if args == ("tk", "scaling"):
                    return self.scaling
                if len(args) == 3 and args[:2] == ("tk", "scaling"):
                    self.scaling = float(args[2])
                    return self.scaling
                raise AssertionError(f"Unexpected call: {args}")

        class FakeRoot:
            def __init__(self, scaling: float):
                self.tk = FakeTk(scaling)

        flatpak_root = FakeRoot(1.334)
        calibrated = _calibrate_linux_tk_scaling(
            flatpak_root,
            families_fn=lambda _r: ("DejaVu Sans", "CustomTkinter_shapes_font"),
            measure_fn=lambda _r, _fam, _sz: 125,
        )
        self.assertIsNotNone(calibrated)
        self.assertAlmostEqual(flatpak_root.tk.scaling, 1.334 * 1.25, places=4)

        # Already-calibrated host (100px) should not touch tk scaling.
        host_root = FakeRoot(1.667)
        self.assertIsNone(
            _calibrate_linux_tk_scaling(
                host_root,
                families_fn=lambda _r: ("CustomTkinter_shapes_font",),
                measure_fn=lambda _r, _fam, _sz: 100,
            )
        )
        self.assertAlmostEqual(host_root.tk.scaling, 1.667, places=4)


class SiblingCountAndPartnerBadgeTests(unittest.TestCase):
    def test_branch_toggle_label_shows_count_on_sibling_expand(self):
        self.assertEqual(_branch_toggle_label("siblings", "expand", 1), "+1")
        self.assertEqual(_branch_toggle_label("siblings", "expand", 4), "+4")
        self.assertEqual(_branch_toggle_label("siblings", "expand", 12), "+12")
        self.assertEqual(_branch_toggle_label("siblings", "collapse", 4), "−")
        self.assertEqual(_branch_toggle_label("ancestors", "expand", 3), "+")
        self.assertEqual(_branch_toggle_label("ancestors", "collapse", 3), "−")
        self.assertEqual(_branch_toggle_label("descendants", "expand", 2), "+")
        self.assertEqual(_branch_toggle_label("descendants", "collapse", 2), "−")

    def test_capsule_polygon_points_matches_expected_bounds(self):
        pts = _capsule_polygon_points(100.0, 50.0, half_w=24.0, half_h=10.0, steps=8)
        xs = pts[0::2]
        ys = pts[1::2]
        self.assertEqual(len(xs), len(ys))
        self.assertAlmostEqual(min(xs), 76.0, places=5)
        self.assertAlmostEqual(max(xs), 124.0, places=5)
        self.assertAlmostEqual(min(ys), 40.0, places=5)
        self.assertAlmostEqual(max(ys), 60.0, places=5)

    def test_partner_badge_hit_detection_and_jump_to_partner(self):
        class FakeCanvas:
            def find_overlapping(self, *_args):
                return (1, 2)

            def gettags(self, item):
                if item == 1:
                    return ("graph-item", "person:p1")
                if item == 2:
                    return ("graph-item", "partner-badge", "partner_badge:0")
                return ()

        class FakeStore:
            def get_person(self, pid):
                return {"id": pid, "firstName": "Partner"} if pid == "p2" else None

        calls: list[tuple[str, str | None]] = []
        app = object.__new__(GenealogyApp)
        app.graph_canvas = FakeCanvas()
        app.graph_partner_badge_targets = {"0": ("p1", "p2", "marriage")}
        app.store = FakeStore()
        app._select_person = lambda pid: calls.append(("select", pid))
        app._focus_person_editor = lambda: calls.append(("focus_editor", None))
        app._show_person_in_graph = lambda pid: calls.append(("show_in_graph", pid))

        self.assertEqual(app._graph_partner_badge_at(10.0, 20.0), ("p1", "p2", "marriage"))

        app._jump_to_partner("p2")
        self.assertEqual(
            calls,
            [
                ("select", "p2"),
                ("focus_editor", None),
                ("show_in_graph", "p2"),
            ],
        )

        # Missing partner ID is safely ignored.
        calls.clear()
        app._jump_to_partner("missing")
        self.assertEqual(calls, [])

        # Detail panel "Show in graph" button centers on selected person (and ignores missing).
        app.selected_id = "p2"
        app._focus_selected_in_graph()
        self.assertEqual(calls, [("show_in_graph", "p2")])

        calls.clear()
        app.selected_id = "missing"
        app._focus_selected_in_graph()
        self.assertEqual(calls, [])

    def test_partner_badges_stay_fully_inside_card_rectangle(self):
        from graph_routing import CARD_WIDTH, MIN_CARD_HEIGHT

        for scale in (0.45, 0.62, 1.0, 1.5, 2.0):
            left, top = 100.0, 80.0
            right = left + CARD_WIDTH * scale
            bottom = top + MIN_CARD_HEIGHT * scale
            center_y = (top + bottom) / 2.0
            btn_radius = max(7.0, 10.5 * scale)
            stripe_w = _lineage_stripe_width(scale)
            for count in (1, 2, 4):
                radius, _pad, centers = _partner_badge_geometry(
                    left, top, right, stripe_w, count, scale
                )
                self.assertEqual(len(centers), count)
                for cx, cy in centers:
                    self.assertGreaterEqual(cx - radius, left + stripe_w)
                    self.assertLessEqual(cx + radius, right)
                    self.assertGreaterEqual(cy - radius, top)
                    self.assertLessEqual(cy + radius, bottom)
                    # Must stay clear above the right-edge descendants +/- toggle.
                    self.assertLess(cy + radius, center_y - btn_radius)

    def test_partner_badge_image_renders_crisply_at_all_sizes(self):
        for union_type in ("marriage", "partnership", "unmarried", "biological", "unknown"):
            for diameter in (17, 23, 34):
                img = _render_partner_badge_image(union_type, diameter, dark=True)
                self.assertEqual(img.size, (diameter, diameter))
                self.assertEqual(img.mode, "RGBA")
                # Center circle must have opaque pixels while corners stay transparent.
                self.assertEqual(img.getpixel((0, 0))[3], 0)
                self.assertGreater(img.getpixel((diameter // 2, diameter // 2))[3], 200)

    def test_smooth_pan_animation_easing_and_duration(self):
        self.assertEqual(_ease_out_cubic(0.0), 0.0)
        self.assertEqual(_ease_out_cubic(1.0), 1.0)
        # Cubic ease-out accelerates quickly and decelerates smoothly near 1.0.
        self.assertGreater(_ease_out_cubic(0.5), 0.8)
        self.assertEqual(
            _interpolate_scroll_view((0.1, 0.2), (0.5, 0.8), 0.0), (0.1, 0.2)
        )
        self.assertEqual(
            _interpolate_scroll_view((0.1, 0.2), (0.5, 0.8), 1.0), (0.5, 0.8)
        )
        mid_x, mid_y = _interpolate_scroll_view((0.0, 0.0), (1.0, 0.5), 0.5)
        self.assertAlmostEqual(mid_x, 0.875, places=5)
        self.assertAlmostEqual(mid_y, 0.4375, places=5)

        self.assertAlmostEqual(_pan_animation_duration(50.0), 0.18, places=5)
        self.assertAlmostEqual(_pan_animation_duration(5000.0), 0.38, places=5)
        self.assertGreater(_pan_animation_duration(600.0), _pan_animation_duration(50.0))

    def test_resizable_panel_width_clamping_and_persistence(self):
        # Static min/max bounds enforced on wide windows.
        self.assertEqual(
            _clamp_panel_widths(
                50, 1000, 1800, people_visible=True, detail_visible=True
            ),
            (PEOPLE_PANEL_MIN_WIDTH, DETAIL_PANEL_MAX_WIDTH),
        )
        self.assertEqual(
            _clamp_panel_widths(
                900, 100, 1800, people_visible=True, detail_visible=True
            ),
            (PEOPLE_PANEL_MAX_WIDTH, DETAIL_PANEL_MIN_WIDTH),
        )

        # Dragging left sash respects center graph min width without shrinking right panel.
        ws_w = 1000
        p, d = _clamp_panel_widths(
            480,
            400,
            ws_w,
            people_visible=True,
            detail_visible=True,
            active_side="left",
        )
        self.assertEqual(d, 400)
        self.assertEqual(p, ws_w - GRAPH_PANEL_MIN_WIDTH - 2 * SASH_WIDTH - d)
        self.assertGreaterEqual(p, PEOPLE_PANEL_MIN_WIDTH)

        # Dragging right sash respects center graph min width without shrinking left panel.
        p, d = _clamp_panel_widths(
            300,
            600,
            ws_w,
            people_visible=True,
            detail_visible=True,
            active_side="right",
        )
        self.assertEqual(p, 300)
        self.assertEqual(d, ws_w - GRAPH_PANEL_MIN_WIDTH - 2 * SASH_WIDTH - p)
        self.assertGreaterEqual(d, DETAIL_PANEL_MIN_WIDTH)

        # Window narrowing shrinks both panels proportionally while honoring minimums.
        p, d = _clamp_panel_widths(
            450, 550, 900, people_visible=True, detail_visible=True
        )
        self.assertGreaterEqual(p, PEOPLE_PANEL_MIN_WIDTH)
        self.assertGreaterEqual(d, DETAIL_PANEL_MIN_WIDTH)
        self.assertLessEqual(p + d + 2 * SASH_WIDTH + GRAPH_PANEL_MIN_WIDTH, 900)

        # Hidden opposite panel frees space up to the panel's static max.
        p, _d = _clamp_panel_widths(
            480, 500, 900, people_visible=True, detail_visible=False
        )
        self.assertEqual(p, PEOPLE_PANEL_MAX_WIDTH)

        # Preferences persist cleanly in config JSON.
        with tempfile.TemporaryDirectory() as directory:
            config = Path(directory) / "recent.json"
            self.assertIsNone(file_support.load_people_panel_width(config))
            self.assertIsNone(file_support.load_detail_panel_width(config))
            file_support.save_people_panel_width(310, config)
            file_support.save_detail_panel_width(470, config)
            self.assertEqual(file_support.load_people_panel_width(config), 310)
            self.assertEqual(file_support.load_detail_panel_width(config), 470)


if __name__ == "__main__":
    unittest.main()
