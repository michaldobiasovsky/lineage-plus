"""CustomTkinter interface for a local genealogy editor."""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path
import sqlite3
import sys
import threading
import tkinter as tk
from tkinter import filedialog, font as tkfont, messagebox
from typing import Any

import customtkinter as ctk

from file_support import (
    UI_SCALE_PREFERENCES,
    default_user_dir,
    discover_startup_files,
    ensure_lineage_extension,
    load_appearance_mode,
    load_auto_check_updates,
    load_detail_panel_width,
    load_language_preference,
    load_people_panel_width,
    load_show_detail_panel,
    load_show_people_panel,
    load_ui_scale_preference,
    open_filetypes,
    record_recent_file,
    resolve_startup_file,
    save_detail_panel_width,
    save_filetypes,
    save_language_preference,
    save_people_panel_width,
    save_show_detail_panel,
    save_show_people_panel,
    save_ui_scale_preference,
)
from genealogy import (
    LINEAGE_EXTENSION,
    RODOKMEN_EXTENSION,
    SUPPORTED_DATABASE_EXTENSIONS,
    GenealogyStore,
)
from graph_cards import AvatarCache
from i18n import app_title, get_language, set_language, t
from ui_dialogs import AppDialogsMixin
from ui_graph_helpers import (
    DETAIL_PANEL_DEFAULT_WIDTH,
    DETAIL_PANEL_MAX_WIDTH,
    DETAIL_PANEL_MIN_WIDTH,
    GRAPH_PANEL_MIN_WIDTH,
    MINIMAP_HEIGHT,
    MINIMAP_MARGIN,
    MINIMAP_PADDING,
    MINIMAP_WIDTH,
    PEOPLE_PANEL_DEFAULT_WIDTH,
    PEOPLE_PANEL_MAX_WIDTH,
    PEOPLE_PANEL_MIN_WIDTH,
    SASH_WIDTH,
    _branch_toggle_label,
    _bridge_arch_points,
    _bridge_radius,
    _capsule_polygon_points,
    _clamp_panel_widths,
    _decode_touchpad_scroll,
    _ease_out_cubic,
    _extract_tag_value,
    _graph_font_sizes,
    _graph_line_width,
    _interpolate_scroll_view,
    _lineage_stripe_width,
    _minimap_local_coords,
    _minimap_point_to_scroll,
    _minimap_transform,
    _minimap_viewport_rect,
    _pan_animation_duration,
    _partner_badge_geometry,
    _scale_graph_data,
    _scroll_pixels_from_wheel,
    _split_spoke_for_bridges,
    _union_hub_half_size,
    _virtual_list_visible_range,
    _wrap_toolbar_rows,
)
from ui_graph_view import GraphViewMixin
from ui_icons import (
    UNION_PICTOGRAM_COLORS,
    UNION_PICTOGRAM_ORDER,
    _blend_hex,
    _hex_to_rgb,
    _hex_to_rgba,
    _make_panel_toggle_icon,
    _make_ui_icon,
    _make_union_legend_icon,
    _render_partner_badge_image,
    _render_union_pictogram_image,
    build_panel_toggle_icons,
    build_ui_icons,
    build_union_legend_icons,
)
from ui_person_editor import PersonEditorMixin
from ui_photos import PhotoDialogsMixin
from ui_platform import (
    _APP_ICON_PHOTOS,
    _APP_WINDOWS_ICO_PATH,
    _apply_icon_to_toplevel,
    _apply_windows_app_icon,
    _calibrate_linux_tk_scaling,
    _database_path,
    _detect_auto_ui_scale,
    _detect_linux_portal_color_scheme,
    _disable_linux_scaling_minmax_lock,
    _format_window_title,
    _install_linux_portal_darkdetect,
    _load_win32_hicons,
    _parse_xft_dpi,
    _prepare_dialog_window,
    _prune_dead_scaling_callbacks,
    _query_xft_dpi,
    _resolve_canvas_font_family,
    _resolve_ui_scale,
    _resource_path,
    _safe_filename,
    _send_win32_window_icon,
    _set_linux_process_name,
    _snap_ui_scale,
    _theme_color,
)
from ui_widgets import (
    PersonPicker,
    _child_relationship_labels,
    _child_relationship_names,
    _children_count_text,
    _format_person_list_name,
    _gender_label_to_value,
    _gender_value_to_label,
    _language_option_labels,
    _language_option_names,
    _no_person_label,
    _parent_role_labels,
    _parent_role_names,
    _people_count_text,
    _person_context_menu_spec,
    _person_matches_search,
    _union_type_labels,
    _union_type_names,
)
from updater import cleanup_stale_update_files, is_flatpak


class GenealogyApp(
    GraphViewMixin,
    PersonEditorMixin,
    PhotoDialogsMixin,
    AppDialogsMixin,
    ctk.CTk,
):
    def __init__(self, initial_file: Path | None = None) -> None:
        if sys.platform.startswith("win"):
            try:
                import ctypes

                ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID(
                    "cz.lineageplus.app"
                )
            except Exception:
                pass
        else:
            _disable_linux_scaling_minmax_lock()
            _install_linux_portal_darkdetect()
        set_language(load_language_preference())
        _set_linux_process_name(app_title())
        ctk.set_appearance_mode(load_appearance_mode(fallback_db=initial_file))
        ctk.set_default_color_theme("blue")
        super().__init__(baseName="lineage-plus", className="lineage-plus")
        if sys.platform.startswith("linux"):
            _calibrate_linux_tk_scaling(self)
        self.store: GenealogyStore | None = None
        self.welcome_frame: ctk.CTkFrame | None = None
        self.header_frame: ctk.CTkFrame | None = None
        self.workspace_frame: ctk.CTkFrame | None = None
        self.people_panel: ctk.CTkFrame | None = None
        self.graph_panel: ctk.CTkFrame | None = None
        self.detail_panel: ctk.CTkFrame | None = None
        self.left_sash: ctk.CTkFrame | None = None
        self.right_sash: ctk.CTkFrame | None = None
        self._left_sash_grip: ctk.CTkFrame | None = None
        self._right_sash_grip: ctk.CTkFrame | None = None
        self._sash_drag: tuple[str, int, int] | None = None
        self._rendered_people_width = (
            load_people_panel_width() or PEOPLE_PANEL_DEFAULT_WIDTH
        )
        self._rendered_detail_width = (
            load_detail_panel_width() or DETAIL_PANEL_DEFAULT_WIDTH
        )
        self.people_panel_width = self._rendered_people_width
        self.detail_panel_width = self._rendered_detail_width
        self.people_panel_visible = load_show_people_panel()
        self.detail_panel_visible = load_show_detail_panel()
        self.toggle_people_button: ctk.CTkButton | None = None
        self.toggle_detail_button: ctk.CTkButton | None = None
        self.workspace_built = False
        self.file_path_label: ctk.CTkLabel | None = None
        self.settings_window: ctk.CTkToplevel | None = None
        self.db_health_window: ctk.CTkToplevel | None = None
        self.update_window: ctk.CTkToplevel | None = None
        self._update_check_job: str | None = None
        self._checking_updates = False
        self.lineage_window: ctk.CTkToplevel | None = None
        self.lineage_filter_window: ctk.CTkToplevel | None = None
        self.pdf_export_window: ctk.CTkToplevel | None = None
        self.photo_manager_window: ctk.CTkToplevel | None = None
        self.person_photo_picker_window: ctk.CTkToplevel | None = None
        self.person_photos_container: ctk.CTkScrollableFrame | None = None
        self.person_photo_images: list[ctk.CTkImage] = []
        self.selected_id: str | None = None
        self.person_fields: dict[str, ctk.CTkEntry] = {}
        self.parent_menus: dict[str, PersonPicker] = {}
        self.visible_person_ids: list[str] = []
        self.gender_menu: ctk.CTkOptionMenu | None = None
        self.notes_field: ctk.CTkTextbox | None = None
        self.person_heading: ctk.CTkLabel | None = None
        self.root_button: ctk.CTkButton | None = None
        self.siblings_label: ctk.CTkLabel | None = None
        self.family_links_container: ctk.CTkFrame | None = None
        self.family_link_labels: list[ctk.CTkLabel] = []
        self.detail_actions_container: ctk.CTkFrame | None = None
        self.detail_action_items: list[tuple[ctk.CTkBaseClass, int]] = []
        self._detail_actions_layout: tuple[list[list[int]], int, tuple[int, ...]] | None = None
        self.person_autosave_job: str | None = None
        self._populating_person = False
        self.search_filter_job: str | None = None
        self.hover_person_id: str | None = None
        self.hover_family_id: str | None = None
        self.hover_branch_control: tuple[str, str] | None = None
        self.hover_partner_badge: tuple[str, str, str] | None = None
        self.hover_job: str | None = None
        self.hover_pointer = (0, 0)
        self.graph_scale = 0.62
        self.graph_positions: dict[str, tuple[float, float]] = {}
        self.graph_gender_by_id: dict[str, str] = {}
        self.graph_branch_controls: dict[str, dict[str, tuple[str, int]]] = {}
        self.graph_partner_badge_targets: dict[str, tuple[str, str, str]] = {}
        self.collapsed_ancestors: set[str] = set()
        self.expanded_ancestors: set[str] = set()
        self.collapsed_descendants: set[str] = set()
        self.expanded_descendants: set[str] = set()
        self.collapsed_siblings: set[str] = set()
        self.expanded_siblings: set[str] = set()
        self.hidden_lineages: set[str] = set()
        self.lineage_filter_button: ctk.CTkButton | None = None
        self.graph_base_size = (1.0, 1.0)
        self.graph_drag_start: tuple[int, int] | None = None
        self.graph_dragged = False
        self.graph_depth: int | None = None
        self._graph_job = 0
        self._busy_count = 0
        self._busy_show_job: str | None = None
        self.busy_overlay: ctk.CTkFrame | None = None
        self.graph_avatar_photos: list[Any] = []
        self._avatar_photo_cache: dict[tuple[int, int], Any] = {}
        self._union_photo_cache: dict[tuple[str, bool, int], Any] = {}
        self._partner_badge_photo_cache: dict[tuple[str, bool, int], Any] = {}
        self.avatar_cache: AvatarCache | None = None
        self._cached_graph_base: dict[str, Any] | None = None
        self._rendered_canvas_scale: float = 0.0
        self._zoom_redraw_job: str | None = None
        self._pan_anim_job: str | None = None
        self.graph_show_siblings = False
        self.graph_show_side_branches = False
        self.graph_toolbar: ctk.CTkFrame | None = None
        self.graph_toolbar_flow: ctk.CTkFrame | None = None
        self.graph_toolbar_items: list[tuple[ctk.CTkBaseClass, int]] = []
        self._graph_toolbar_layout: tuple[list[list[int]], int, tuple[int, ...]] | None = None
        self._minimap_image_id: int | None = None
        self._minimap_viewport_rect_id: int | None = None
        self._minimap_photos: dict[str, Any] = {}
        self._minimap_state: dict[str, Any] | None = None
        self._minimap_hovered = False
        self._minimap_dragging = False
        self._minimap_last_coords: tuple[float, float, float, float, float, float] | None = None
        self._canvas_fonts: dict[tuple[int, str], tkfont.Font] = {}
        self._resolved_canvas_font_family: str | None = None
        self._detail_scroll_bound = False
        self._context_menu: tk.Menu | None = None
        self.lineage_menu: ctk.CTkOptionMenu | None = None

        self.title(app_title())
        from PIL import Image, ImageTk

        icon_path = _resource_path("assets/lineage_plus.png")
        if not icon_path.is_file():
            icon_path = _resource_path("assets/rodokmen_plus.png")
        ico_path = _resource_path("assets/lineage_plus.ico")
        if not ico_path.is_file():
            ico_path = _resource_path("assets/rodokmen_plus.ico")
        with Image.open(icon_path) as icon_source:
            self._app_icons = tuple(
                ImageTk.PhotoImage(
                    icon_source.resize((px, px), Image.Resampling.LANCZOS)
                )
                for px in (16, 24, 32, 48, 64)
            )
            self._app_icon = self._app_icons[-1]
            welcome_icon = icon_source.resize((72, 72), Image.Resampling.LANCZOS)
            self._welcome_icon = ctk.CTkImage(
                light_image=welcome_icon,
                dark_image=welcome_icon,
                size=(72, 72),
            )
        self._panel_toggle_icons = build_panel_toggle_icons()
        self._ui_icons = build_ui_icons()
        self._union_legend_icons = build_union_legend_icons(size=18)
        self._button_tooltip_win: ctk.CTkToplevel | None = None
        self._button_tooltip_job: str | None = None
        self.iconphoto(True, *self._app_icons)
        if sys.platform.startswith("win"):
            _apply_windows_app_icon(
                self,
                ico_path if ico_path.is_file() else None,
                app_icons=self._app_icons,
            )
        try:
            tk_dpi = float(self.winfo_fpixels("1i"))
        except tk.TclError:
            tk_dpi = None
        self._auto_ui_scale = _detect_auto_ui_scale(
            xft_dpi=_query_xft_dpi(),
            tk_dpi=tk_dpi,
            screen_width=self.winfo_screenwidth(),
            screen_height=self.winfo_screenheight(),
            screen_mm_width=self.winfo_screenmmwidth(),
        )
        self.ui_scale = _resolve_ui_scale(
            load_ui_scale_preference(), self._auto_ui_scale
        )
        ctk.set_widget_scaling(self.ui_scale)
        ctk.set_window_scaling(self.ui_scale)
        self.graph_scale = 0.68
        self._apply_window_geometry_for_scale()
        self.protocol("WM_DELETE_WINDOW", self._close)
        self.grid_columnconfigure(0, weight=1)
        self.grid_rowconfigure(1, weight=1)
        self.bind("<Control-n>", self._new_file)
        self.bind("<Control-N>", self._new_file)
        self.bind("<Control-o>", self._open_file_dialog)
        self.bind("<Control-O>", self._open_file_dialog)
        self.bind("<Control-Shift-S>", self._save_file_as)
        self.bind("<Control-Shift-s>", self._save_file_as)
        self.bind("<Control-b>", self._toggle_people_panel)
        self.bind("<Control-B>", self._toggle_people_panel)
        self.bind("<Control-i>", self._toggle_detail_panel)
        self.bind("<Control-I>", self._toggle_detail_panel)

        if initial_file is not None:
            if not self._open_database(initial_file, show_errors=True):
                self._show_welcome_screen()
        else:
            self._show_welcome_screen()

        if not is_flatpak():
            cleanup_stale_update_files()
            if load_auto_check_updates():
                self._update_check_job = self.after(
                    1800, lambda: self._start_update_check(manual=False)
                )

    def _set_scaling(self, new_widget_scaling: float, new_window_scaling: float) -> None:
        if not sys.platform.startswith("win"):
            # CustomTkinter's default _set_scaling locks minsize==maxsize for 1 s
            # (a Windows 11 workaround), which breaks KWin titlebar buttons on Linux.
            super(ctk.CTk, self)._set_scaling(new_widget_scaling, new_window_scaling)
            self._set_scaled_min_max()
            return
        super()._set_scaling(new_widget_scaling, new_window_scaling)

    def _apply_window_geometry_for_scale(self) -> None:
        scale = max(0.75, float(getattr(self, "ui_scale", 1.0)))
        screen_w = max(800, self.winfo_screenwidth())
        screen_h = max(600, self.winfo_screenheight())
        avail_w = max(640, int(screen_w / scale) - 60)
        avail_h = max(480, int(screen_h / scale) - 100)
        win_w = min(1400, avail_w)
        win_h = min(850, avail_h)
        min_w = min(820, avail_w)
        min_h = min(520, avail_h)
        self.maxsize(1_000_000, 1_000_000)
        self.resizable(True, True)
        self.minsize(min_w, min_h)
        self.geometry(f"{win_w}x{win_h}")

    def _effective_display_scale(self) -> float:
        try:
            detected = float(ctk.ScalingTracker.get_widget_scaling(self))
            if detected > 0:
                return detected
        except Exception:
            pass
        return max(0.75, float(getattr(self, "ui_scale", 1.0)))

    def _canvas_font_family(self) -> str:
        cached = getattr(self, "_resolved_canvas_font_family", None)
        if cached:
            return cached
        tk_family: str | None = None
        try:
            tk_family = str(tkfont.nametofont("TkDefaultFont").actual("family") or "")
        except Exception:
            tk_family = None
        theme_family: str | None = None
        try:
            theme_family = str(ctk.ThemeManager.theme["CTkFont"].get("family") or "")
        except Exception:
            theme_family = None
        family = _resolve_canvas_font_family(tk_family, theme_family)
        self._resolved_canvas_font_family = family
        return family

    def _canvas_font(self, size_px: int, weight: str = "normal") -> tkfont.Font:
        pixel_size = max(1, int(size_px))
        norm_weight = "bold" if weight == "bold" else "normal"
        key = (pixel_size, norm_weight)
        cached = self._canvas_fonts.get(key)
        if cached is not None:
            return cached
        font_obj = tkfont.Font(
            root=self,
            family=self._canvas_font_family(),
            size=-pixel_size,
            weight=norm_weight,
        )
        self._canvas_fonts[key] = font_obj
        return font_obj

    def _listbox_font(self) -> tkfont.Font:
        size_px = max(11, round(14 * self._effective_display_scale()))
        return self._canvas_font(size_px)

    def _minimap_box_size(self) -> tuple[int, int]:
        scale = self._effective_display_scale()
        return (round(MINIMAP_WIDTH * scale), round(MINIMAP_HEIGHT * scale))

    def _ui_scale_option_labels(self) -> dict[str, str]:
        auto_pct = round(self._auto_ui_scale * 100)
        options = {t("Auto ({percent} %)", percent=auto_pct): "auto"}
        for pref in UI_SCALE_PREFERENCES:
            if pref == "auto":
                continue
            pct = round(float(pref) * 100)
            options[f"{pct} %"] = pref
        return options

    def _on_ui_scale_selected(
        self, label: str, *, reopen_settings: bool = True
    ) -> None:
        preference = self._ui_scale_option_labels().get(label, "auto")
        save_ui_scale_preference(preference)
        new_scale = _resolve_ui_scale(preference, self._auto_ui_scale)
        if abs(new_scale - self.ui_scale) < 1e-4:
            return
        # Defer until the dropdown finishes its own callback before tearing down settings_window.
        self.after(
            10,
            lambda: self._rebuild_ui_for_language(
                reopen_settings=reopen_settings,
                new_ui_scale=new_scale,
            ),
        )

    def _dialog_initial_dir(self) -> Path:
        if self.store is not None:
            return self.store.path.parent
        discovered = discover_startup_files()
        if discovered:
            return discovered[0].parent
        return default_user_dir()

    def _update_window_title(self) -> None:
        _set_linux_process_name(app_title())
        if self.store is None:
            self.title(app_title())
            return
        self.title(
            _format_window_title(
                app_title(), self.store.title, self.store.path.name
            )
        )
        if self.file_path_label is not None and self.file_path_label.winfo_exists():
            self.file_path_label.configure(text=t("File: {path}", path=self.store.path))

    def _on_language_preference_selected(
        self, label: str, *, reopen_settings: bool = False
    ) -> None:
        preference = _language_option_labels().get(label, "auto")
        previous_lang = get_language()
        save_language_preference(preference)
        new_lang = set_language(preference)
        if new_lang == previous_lang:
            return
        self.after(
            10,
            lambda: self._rebuild_ui_for_language(reopen_settings=reopen_settings),
        )

    def _rebuild_ui_for_language(
        self,
        *,
        reopen_settings: bool = False,
        new_ui_scale: float | None = None,
    ) -> None:
        if self.store is None:
            self._close_auxiliary_windows(include_update=True)
            if self.welcome_frame is not None and self.welcome_frame.winfo_exists():
                self.welcome_frame.destroy()
            self.welcome_frame = None
            if new_ui_scale is not None:
                self.ui_scale = new_ui_scale
                _prune_dead_scaling_callbacks()
                ctk.set_widget_scaling(self.ui_scale)
                ctk.set_window_scaling(self.ui_scale)
                self._apply_window_geometry_for_scale()
            self._update_window_title()
            self._show_welcome_screen()
            if reopen_settings:
                self._open_settings()
            return

        self._flush_person_autosave()
        self._save_title()
        self._cancel_person_autosave()
        self._graph_job += 1
        if self._busy_show_job is not None:
            self.after_cancel(self._busy_show_job)
            self._busy_show_job = None
        self._busy_count = 0
        if self.search_filter_job is not None:
            self.after_cancel(self.search_filter_job)
            self.search_filter_job = None
        self._hide_graph_tooltip()
        self._close_auxiliary_windows(include_update=True)

        saved_selected_id = self.selected_id
        saved_search = (
            self.search_entry.get()
            if hasattr(self, "search_entry") and self.search_entry.winfo_exists()
            else ""
        )
        saved_depth = self.graph_depth
        saved_siblings = self.graph_show_siblings
        saved_side_branches = self.graph_show_side_branches
        saved_hidden_lineages = set(self.hidden_lineages)
        saved_scale = self.graph_scale

        # Clear detail widget references BEFORE destroying workspace_frame so
        # stale destroyed entries/pickers are never touched during rebuild.
        self._clear_detail()

        if hasattr(self, "graph_tooltip") and self.graph_tooltip.winfo_exists():
            self.graph_tooltip.destroy()
        for frame in (self.header_frame, self.workspace_frame, self.busy_overlay):
            if frame is not None and frame.winfo_exists():
                frame.destroy()
        self.header_frame = None
        self.workspace_frame = None
        self.people_panel = None
        self.graph_panel = None
        self.detail_panel = None
        self.left_sash = None
        self.right_sash = None
        self._left_sash_grip = None
        self._right_sash_grip = None
        self._sash_drag = None
        self.toggle_people_button = None
        self.toggle_detail_button = None
        self.lineage_filter_button = None
        self.file_path_label = None
        self.busy_overlay = None
        self.graph_toolbar = None
        self.graph_toolbar_flow = None
        self.graph_toolbar_items.clear()
        self._graph_toolbar_layout = None
        self.graph_positions.clear()
        self.graph_avatar_photos.clear()
        self._avatar_photo_cache.clear()
        self._union_photo_cache.clear()
        self._partner_badge_photo_cache.clear()
        self._cancel_zoom_redraw()
        self._cached_graph_base = None
        self._rendered_canvas_scale = 0.0
        self._minimap_image_id = None
        self._minimap_viewport_rect_id = None
        self._minimap_photos.clear()
        self._minimap_state = None
        self._minimap_hovered = False
        self._minimap_dragging = False
        self._minimap_last_coords = None
        self.workspace_built = False

        if new_ui_scale is not None:
            self.ui_scale = new_ui_scale
            _prune_dead_scaling_callbacks()
            ctk.set_widget_scaling(self.ui_scale)
            ctk.set_window_scaling(self.ui_scale)
            self._apply_window_geometry_for_scale()

        self._build_layout()
        self.workspace_built = True

        self.graph_depth = saved_depth
        self.graph_show_siblings = saved_siblings
        self.graph_show_side_branches = saved_side_branches
        self.hidden_lineages = saved_hidden_lineages
        self.graph_scale = saved_scale
        self.siblings_button.configure(
            text=t("Hide siblings") if self.graph_show_siblings else t("Show siblings")
        )
        self.side_branches_button.configure(
            text=t("Hide side branches")
            if self.graph_show_side_branches
            else t("Show side branches")
        )
        self._update_lineage_filter_button()
        if saved_search:
            self.search_entry.insert(0, saved_search)
        self.title_entry.delete(0, "end")
        self.title_entry.insert(0, self.store.title)
        self._apply_people_list_theme()
        self._update_window_title()
        self._sync_parent_choices()
        self._refresh_people()
        if saved_selected_id and self.store.get_person(saved_selected_id) is not None:
            self.selected_id = None
            self._select_person(saved_selected_id)
        else:
            self._select_initial_person()
        self._draw_graph()
        if reopen_settings:
            self._open_settings()

    def _show_welcome_screen(self) -> None:
        if self.welcome_frame is not None and self.welcome_frame.winfo_exists():
            self.welcome_frame.destroy()
        container = ctk.CTkFrame(self, fg_color="transparent")
        container.grid(row=0, column=0, rowspan=2, sticky="nsew")
        container.grid_columnconfigure(0, weight=1)
        container.grid_rowconfigure(1, weight=1)
        self.welcome_frame = container

        top_bar = ctk.CTkFrame(container, fg_color="transparent")
        top_bar.grid(row=0, column=0, padx=20, pady=(14, 0), sticky="ew")
        top_bar.grid_columnconfigure(0, weight=1)
        welcome_settings_btn = ctk.CTkButton(
            top_bar,
            text="",
            image=self._ui_icons["settings"],
            width=38,
            height=34,
            fg_color="transparent",
            border_width=1,
            command=self._open_settings,
        )
        welcome_settings_btn.grid(row=0, column=1, sticky="e")
        self._attach_button_tooltip(welcome_settings_btn, lambda: t("Settings"))

        card = ctk.CTkFrame(container, corner_radius=16, width=640)
        card.grid(row=1, column=0, padx=24, pady=(8, 24))
        card.grid_columnconfigure(0, weight=1)
        card.grid_columnconfigure(1, weight=1)

        ctk.CTkLabel(card, text="", image=self._welcome_icon).grid(
            row=0, column=0, columnspan=2, pady=(28, 8)
        )
        ctk.CTkLabel(
            card, text=app_title(), font=ctk.CTkFont(size=28, weight="bold")
        ).grid(row=1, column=0, columnspan=2, padx=32, pady=(0, 6))
        ctk.CTkLabel(
            card,
            text=t(
                "Open an existing family tree file ({ext} / {legacy}) or create a new one.",
                ext=LINEAGE_EXTENSION,
                legacy=RODOKMEN_EXTENSION,
            ),
            text_color="gray",
            wraplength=540,
            justify="center",
        ).grid(row=2, column=0, columnspan=2, padx=32, pady=(0, 20))

        ctk.CTkButton(
            card,
            text=t("Open family tree…"),
            height=42,
            font=ctk.CTkFont(size=15, weight="bold"),
            command=self._open_file_dialog,
        ).grid(row=3, column=0, padx=(32, 8), pady=(0, 18), sticky="ew")
        ctk.CTkButton(
            card,
            text=t("New family tree…"),
            height=42,
            font=ctk.CTkFont(size=15, weight="bold"),
            fg_color="transparent",
            border_width=2,
            text_color=("gray10", "gray90"),
            command=self._new_file,
        ).grid(row=3, column=1, padx=(8, 32), pady=(0, 18), sticky="ew")

        discovered = discover_startup_files()
        ctk.CTkLabel(
            card,
            text=t("Recently opened and discovered files"),
            font=ctk.CTkFont(size=14, weight="bold"),
            anchor="w",
        ).grid(row=4, column=0, columnspan=2, padx=32, pady=(4, 6), sticky="ew")

        if discovered:
            recent_list = ctk.CTkScrollableFrame(card, width=560, height=220)
            recent_list.grid(
                row=5, column=0, columnspan=2, padx=32, pady=(0, 16), sticky="ew"
            )
            recent_list.grid_columnconfigure(0, weight=1)
            for index, file_path in enumerate(discovered):
                suffix_note = (
                    t("  (legacy database)")
                    if file_path.suffix.lower() not in SUPPORTED_DATABASE_EXTENSIONS
                    else ""
                )
                row_frame = ctk.CTkFrame(recent_list)
                row_frame.grid(row=index, column=0, padx=4, pady=4, sticky="ew")
                row_frame.grid_columnconfigure(0, weight=1)
                ctk.CTkLabel(
                    row_frame,
                    text=f"{file_path.name}{suffix_note}",
                    font=ctk.CTkFont(size=14, weight="bold"),
                    anchor="w",
                ).grid(row=0, column=0, padx=(12, 8), pady=(8, 0), sticky="ew")
                ctk.CTkLabel(
                    row_frame,
                    text=str(file_path.parent),
                    text_color="gray",
                    font=ctk.CTkFont(size=11),
                    anchor="w",
                ).grid(row=1, column=0, padx=(12, 8), pady=(0, 8), sticky="ew")
                ctk.CTkButton(
                    row_frame,
                    text=t("Open"),
                    width=84,
                    command=lambda target=file_path: self._open_database(target),
                ).grid(row=0, column=1, rowspan=2, padx=(6, 10), pady=8)
        else:
            ctk.CTkLabel(
                card,
                text=t(
                    "No {ext} file has been found yet. Create a new one or open an existing file.",
                    ext=LINEAGE_EXTENSION,
                ),
                text_color="gray",
                wraplength=540,
                justify="left",
                anchor="w",
            ).grid(row=5, column=0, columnspan=2, padx=32, pady=(0, 20), sticky="ew")

        ctk.CTkLabel(
            card,
            text=t(
                "A {ext} file stores the entire family tree including photos and settings. "
                "You can move it freely or open it directly (existing {legacy} files stay supported).",
                ext=LINEAGE_EXTENSION,
                legacy=RODOKMEN_EXTENSION,
            ),
            text_color="gray",
            font=ctk.CTkFont(size=11),
            wraplength=540,
            justify="center",
        ).grid(row=6, column=0, columnspan=2, padx=32, pady=(0, 22))

    def _close_auxiliary_windows(self, *, include_update: bool = False) -> None:
        self._hide_button_tooltip()
        tooltip = getattr(self, "graph_tooltip", None)
        update_win = None if include_update else getattr(self, "update_window", None)
        for child in list(self.winfo_children()):
            if (
                isinstance(child, (tk.Toplevel, ctk.CTkToplevel))
                and child is not tooltip
                and child is not update_win
            ):
                try:
                    child.destroy()
                except tk.TclError:
                    pass
        self.settings_window = None
        self.db_health_window = None
        self.lineage_window = None
        self.lineage_filter_window = None
        self.pdf_export_window = None
        self.photo_manager_window = None
        self.person_photo_picker_window = None
        if include_update:
            self.update_window = None

    def _open_database(
        self,
        path: Path,
        *,
        create_empty: bool = False,
        show_errors: bool = True,
    ) -> bool:
        target = Path(path).expanduser().resolve()
        if not create_empty and not target.exists():
            if show_errors:
                messagebox.showerror(
                    t("File not found"),
                    t('File "{path}" does not exist.', path=target),
                    parent=self,
                )
            return False
        if (
            not create_empty
            and self.store is not None
            and target == self.store.path.resolve()
        ):
            self._update_window_title()
            return True
        if (
            create_empty
            and self.store is not None
            and target == self.store.path.resolve()
        ):
            if show_errors:
                messagebox.showwarning(
                    t("File is currently open"),
                    t(
                        "This file is currently open. Please choose a different "
                        "name to create a new family tree."
                    ),
                    parent=self,
                )
            return False

        try:
            new_store = (
                GenealogyStore.create_empty(target)
                if create_empty
                else GenealogyStore(target)
            )
            current_mode = "Dark" if ctk.get_appearance_mode() == "Dark" else "Light"
            new_store.appearance_mode = current_mode
        except sqlite3.DatabaseError as error:
            if (
                not create_empty
                and show_errors
                and target.is_file()
                and messagebox.askyesno(
                    t("Corrupted database file"),
                    t(
                        "The file could not be opened because the SQLite database appears "
                        "to be corrupted:\n{error}\n\n"
                        "Would you like to create a .bak backup and try to recover readable data?",
                        error=error,
                    ),
                    parent=self,
                )
            ):
                try:
                    recovery = GenealogyStore.recover_corrupted_database(
                        target, create_backup=True
                    )
                    new_store = GenealogyStore(target)
                    current_mode = (
                        "Dark" if ctk.get_appearance_mode() == "Dark" else "Light"
                    )
                    new_store.appearance_mode = current_mode
                    backup_note = (
                        t(
                            "\nBackup saved to: {path}",
                            path=recovery["backup_path"].name,
                        )
                        if recovery.get("backup_path")
                        else ""
                    )
                    messagebox.showinfo(
                        t("Database recovered"),
                        t(
                            "Database recovery succeeded ({people} people recovered).{backup}",
                            people=recovery["recovered_people"],
                            backup=backup_note,
                        ),
                        parent=self,
                    )
                except (OSError, ValueError, RuntimeError, sqlite3.Error) as rec_err:
                    messagebox.showerror(
                        t("Cannot open file"), str(rec_err), parent=self
                    )
                    return False
            else:
                if show_errors:
                    messagebox.showerror(t("Cannot open file"), str(error), parent=self)
                return False
        except (OSError, ValueError) as error:
            if show_errors:
                messagebox.showerror(t("Cannot open file"), str(error), parent=self)
            return False

        self._flush_person_autosave()
        self._close_auxiliary_windows()
        self._graph_job += 1
        if self.search_filter_job is not None:
            self.after_cancel(self.search_filter_job)
            self.search_filter_job = None
        self._hide_graph_tooltip()

        if self.store is not None:
            self.store.close()
        self.store = new_store
        self.avatar_cache = AvatarCache(self.store)
        self._avatar_photo_cache.clear()
        self._cancel_zoom_redraw()
        self._cached_graph_base = None
        self._rendered_canvas_scale = 0.0

        if self.welcome_frame is not None and self.welcome_frame.winfo_exists():
            self.welcome_frame.destroy()
            self.welcome_frame = None
        if not self.workspace_built:
            self._build_layout()
            self.workspace_built = True

        self.selected_id = None
        self.graph_depth = None
        self.graph_show_siblings = False
        self.graph_show_side_branches = False
        self.hidden_lineages.clear()
        self._reset_branch_overrides()
        self.siblings_button.configure(text=t("Show siblings"))
        self.side_branches_button.configure(text=t("Show side branches"))
        self._update_lineage_filter_button()
        self.graph_scale = 0.68
        self.search_entry.delete(0, "end")
        self.title_entry.delete(0, "end")
        self.title_entry.insert(0, self.store.title)
        self._apply_people_list_theme()
        self._update_window_title()
        record_recent_file(self.store.path)
        self._sync_parent_choices()
        self._refresh_people()
        self._select_initial_person()
        self._draw_graph()
        if not create_empty and show_errors:
            self.after(250, self._check_opened_database_health)
        return True

    def _check_opened_database_health(self) -> None:
        if self.store is None:
            return
        try:
            issues = self.store.check_database_health()
        except sqlite3.Error:
            return
        notable = [
            item for item in issues if item.get("severity") in ("error", "warning")
        ]
        if not notable:
            return
        summary_lines = "\n".join(f"• {item['summary']}" for item in notable[:6])
        if messagebox.askyesno(
            t("Database check"),
            t(
                "Potential database issues were detected:\n\n{details}\n\n"
                "Open the database check & repair tool? (A backup will be created before any changes.)",
                details=summary_lines,
            ),
            parent=self,
        ):
            self._open_database_health_dialog()

    def _new_file(self, _event: tk.Event | None = None) -> None:
        path = filedialog.asksaveasfilename(
            title=t("Create new family tree"),
            defaultextension=LINEAGE_EXTENSION,
            initialdir=str(self._dialog_initial_dir()),
            initialfile=f"new-family-tree{LINEAGE_EXTENSION}",
            filetypes=save_filetypes(),
            parent=self,
        )
        if not path:
            return
        target = ensure_lineage_extension(path)
        self._open_database(target, create_empty=True)

    def _open_file_dialog(self, _event: tk.Event | None = None) -> None:
        path = filedialog.askopenfilename(
            title=t("Open family tree"),
            initialdir=str(self._dialog_initial_dir()),
            filetypes=open_filetypes(),
            parent=self,
        )
        if not path:
            return
        self._open_database(Path(path))

    def _save_file_as(self, _event: tk.Event | None = None) -> None:
        if self.store is None:
            return
        self._flush_person_autosave()
        self._save_title()
        suggested = _safe_filename(self.store.title, "family-tree")
        path = filedialog.asksaveasfilename(
            title=t("Save family tree as"),
            defaultextension=LINEAGE_EXTENSION,
            initialdir=str(self._dialog_initial_dir()),
            initialfile=f"{suggested}{LINEAGE_EXTENSION}",
            filetypes=save_filetypes(),
            parent=self,
        )
        if not path:
            return
        target = ensure_lineage_extension(path)
        try:
            self.store.save_copy(target)
        except (OSError, sqlite3.Error) as error:
            messagebox.showerror(t("Save failed"), str(error), parent=self)
            return
        if self._open_database(target):
            messagebox.showinfo(
                t("Family tree saved"),
                t("The family tree was saved to:\n{path}", path=target),
                parent=self,
            )

    def _build_layout(self) -> None:
        self.grid_columnconfigure(0, weight=1)
        self.grid_rowconfigure(1, weight=1)

        header = ctk.CTkFrame(self, corner_radius=0)
        header.grid(row=0, column=0, sticky="ew")
        header.grid_columnconfigure(4, weight=1)
        self.header_frame = header
        self.toggle_people_button = ctk.CTkButton(
            header,
            text="",
            image=self._panel_toggle_icons[("left", self.people_panel_visible)],
            width=38,
            height=30,
            fg_color="transparent",
            border_width=1,
            command=self._toggle_people_panel,
        )
        self.toggle_people_button.grid(row=0, column=0, padx=(14, 6), pady=(12, 4))
        self._attach_button_tooltip(
            self.toggle_people_button,
            lambda: (
                t("Hide people panel (Ctrl+B)")
                if self.people_panel_visible
                else t("Show people panel (Ctrl+B)")
            ),
        )
        new_btn = ctk.CTkButton(
            header,
            text="",
            image=self._ui_icons["new_file"],
            width=36,
            height=30,
            fg_color="transparent",
            border_width=1,
            command=self._new_file,
        )
        new_btn.grid(row=0, column=1, padx=(2, 4), pady=(12, 4))
        self._attach_button_tooltip(new_btn, lambda: t("New"))

        open_btn = ctk.CTkButton(
            header,
            text="",
            image=self._ui_icons["open_folder"],
            width=36,
            height=30,
            fg_color="transparent",
            border_width=1,
            command=self._open_file_dialog,
        )
        open_btn.grid(row=0, column=2, padx=4, pady=(12, 4))
        self._attach_button_tooltip(open_btn, lambda: t("Open"))

        save_as_btn = ctk.CTkButton(
            header,
            text="",
            image=self._ui_icons["save"],
            width=36,
            height=30,
            fg_color="transparent",
            border_width=1,
            command=self._save_file_as,
        )
        save_as_btn.grid(row=0, column=3, padx=(4, 10), pady=(12, 4))
        self._attach_button_tooltip(save_as_btn, lambda: t("Save as"))

        self.title_entry = ctk.CTkEntry(
            header,
            placeholder_text=t("Family tree title"),
            font=ctk.CTkFont(size=20, weight="bold"),
        )
        self.title_entry.insert(0, self.store.title if self.store else "")
        self.title_entry.grid(row=0, column=4, padx=(4, 6), pady=(12, 4), sticky="ew")
        self.title_entry.bind("<FocusOut>", self._save_title)
        self.title_entry.bind("<Return>", self._save_title)

        save_title_btn = ctk.CTkButton(
            header,
            text="",
            image=self._ui_icons["check"],
            width=36,
            height=30,
            fg_color="transparent",
            border_width=1,
            command=self._save_title,
        )
        save_title_btn.grid(row=0, column=5, padx=4, pady=(12, 4))
        self._attach_button_tooltip(save_title_btn, lambda: t("Save title"))

        settings_btn = ctk.CTkButton(
            header,
            text="",
            image=self._ui_icons["settings"],
            width=36,
            height=30,
            fg_color="transparent",
            border_width=1,
            command=self._open_settings,
        )
        settings_btn.grid(row=0, column=6, padx=(4, 4), pady=(12, 4))
        self._attach_button_tooltip(settings_btn, lambda: t("Settings"))
        self.toggle_detail_button = ctk.CTkButton(
            header,
            text="",
            image=self._panel_toggle_icons[("right", self.detail_panel_visible)],
            width=38,
            height=30,
            fg_color="transparent",
            border_width=1,
            command=self._toggle_detail_panel,
        )
        self.toggle_detail_button.grid(row=0, column=7, padx=(4, 14), pady=(12, 4))
        self._attach_button_tooltip(
            self.toggle_detail_button,
            lambda: (
                t("Hide details panel (Ctrl+I)")
                if self.detail_panel_visible
                else t("Show details panel (Ctrl+I)")
            ),
        )
        self.file_path_label = ctk.CTkLabel(
            header,
            text=t("File: {path}", path=self.store.path) if self.store else "",
            text_color="gray",
            font=ctk.CTkFont(size=11),
            anchor="w",
        )
        self.file_path_label.grid(
            row=1, column=0, columnspan=8, padx=18, pady=(0, 8), sticky="ew"
        )

        workspace = ctk.CTkFrame(self, fg_color="transparent")
        workspace.grid(row=1, column=0, padx=14, pady=(0, 14), sticky="nsew")
        self.workspace_frame = workspace
        workspace.grid_columnconfigure(0, weight=0, minsize=0)
        workspace.grid_columnconfigure(1, weight=0, minsize=0)
        workspace.grid_columnconfigure(2, weight=1, minsize=0)
        workspace.grid_columnconfigure(3, weight=0, minsize=0)
        workspace.grid_columnconfigure(4, weight=0, minsize=0)
        workspace.grid_rowconfigure(0, weight=1)
        workspace.bind("<Configure>", self._on_workspace_configure)

        people_panel = ctk.CTkFrame(
            workspace, fg_color="transparent", width=self.people_panel_width
        )
        people_panel.grid(row=0, column=0, sticky="nsew")
        people_panel.grid_propagate(False)

        left_sash, left_grip = self._create_panel_sash(workspace, "left")
        left_sash.grid(row=0, column=1, sticky="ns")

        graph_panel = ctk.CTkFrame(workspace, fg_color="transparent")
        graph_panel.grid(row=0, column=2, sticky="nsew")

        right_sash, right_grip = self._create_panel_sash(workspace, "right")
        right_sash.grid(row=0, column=3, sticky="ns")

        detail_panel = ctk.CTkFrame(
            workspace, fg_color="transparent", width=self.detail_panel_width
        )
        detail_panel.grid(row=0, column=4, sticky="nsew")
        detail_panel.grid_propagate(False)

        self.people_panel = people_panel
        self.left_sash = left_sash
        self._left_sash_grip = left_grip
        self.graph_panel = graph_panel
        self.right_sash = right_sash
        self._right_sash_grip = right_grip
        self.detail_panel = detail_panel
        self._build_people_tab(people_panel)
        self._build_graph_tab(graph_panel)
        self._build_detail_panel(detail_panel)
        self._apply_panel_visibility()

    def _create_panel_sash(
        self, parent: ctk.CTkFrame, side: str
    ) -> tuple[ctk.CTkFrame, ctk.CTkFrame]:
        sash = ctk.CTkFrame(
            parent,
            width=SASH_WIDTH,
            fg_color="transparent",
            cursor="sb_h_double_arrow",
        )
        sash.grid_propagate(False)
        sash.grid_columnconfigure(0, weight=1)
        sash.grid_rowconfigure(0, weight=1)
        grip = ctk.CTkFrame(
            sash,
            width=3,
            height=44,
            corner_radius=2,
            fg_color=("gray78", "gray30"),
            cursor="sb_h_double_arrow",
        )
        grip.grid(row=0, column=0)

        def set_highlight(active: bool) -> None:
            if not grip.winfo_exists():
                return
            grip.configure(
                fg_color=("#2b79c2", "#4c9ae8") if active else ("gray78", "gray30")
            )

        for widget in (sash, grip):
            widget.bind(
                "<Enter>", lambda _e: set_highlight(True), add="+"
            )
            widget.bind(
                "<Leave>",
                lambda _e: set_highlight(
                    self._sash_drag is not None and self._sash_drag[0] == side
                ),
                add="+",
            )
            widget.bind(
                "<ButtonPress-1>",
                lambda event, s=side: self._start_sash_drag(s, event),
                add="+",
            )
            widget.bind(
                "<B1-Motion>",
                lambda event, s=side: self._drag_sash(s, event),
                add="+",
            )
            widget.bind(
                "<ButtonRelease-1>",
                lambda event, s=side: self._finish_sash_drag(s, event),
                add="+",
            )
            widget.bind(
                "<Double-Button-1>",
                lambda _event, s=side: self._reset_sash_width(s),
                add="+",
            )
        return sash, grip

    def _workspace_logical_width(self, physical_width: int | None = None) -> int:
        ws = self.workspace_frame
        if ws is None or not ws.winfo_exists():
            return 0
        raw = physical_width if physical_width is not None else ws.winfo_width()
        if raw <= 1:
            return 0
        return max(0, int(ws._reverse_widget_scaling(raw)))

    def _set_sash_grip_active(self, side: str, active: bool) -> None:
        grip = self._left_sash_grip if side == "left" else self._right_sash_grip
        if grip is not None and grip.winfo_exists():
            grip.configure(
                fg_color=("#2b79c2", "#4c9ae8") if active else ("gray78", "gray30")
            )

    def _apply_panel_widths(
        self,
        *,
        workspace_width: int | None = None,
        active_side: str | None = None,
    ) -> None:
        if (
            self.workspace_frame is None
            or self.people_panel is None
            or self.detail_panel is None
            or not self.workspace_frame.winfo_exists()
        ):
            return
        ws_w = (
            workspace_width
            if workspace_width is not None
            else self._workspace_logical_width()
        )
        p_w, d_w = _clamp_panel_widths(
            self.people_panel_width,
            self.detail_panel_width,
            ws_w,
            people_visible=self.people_panel_visible,
            detail_visible=self.detail_panel_visible,
            active_side=active_side,
        )
        if active_side == "left":
            self.people_panel_width = p_w
        elif active_side == "right":
            self.detail_panel_width = d_w
        self._rendered_people_width = p_w
        self._rendered_detail_width = d_w
        if self.people_panel_visible and self.people_panel.winfo_exists():
            self.people_panel.configure(width=p_w)
        if self.detail_panel_visible and self.detail_panel.winfo_exists():
            self.detail_panel.configure(width=d_w)

    def _on_workspace_configure(self, event: tk.Event) -> None:
        if self._sash_drag is not None:
            return
        ws_w = self._workspace_logical_width(event.width)
        if ws_w > 0:
            self._apply_panel_widths(workspace_width=ws_w)

    def _start_sash_drag(self, side: str, event: tk.Event) -> str:
        self._hide_button_tooltip()
        self._hide_graph_tooltip()
        start_w = (
            self._rendered_people_width
            if side == "left"
            else self._rendered_detail_width
        )
        self._sash_drag = (side, int(event.x_root), int(start_w))
        self._set_sash_grip_active(side, True)
        return "break"

    def _drag_sash(self, side: str, event: tk.Event) -> str:
        if (
            self._sash_drag is None
            or self._sash_drag[0] != side
            or self.workspace_frame is None
            or not self.workspace_frame.winfo_exists()
        ):
            return "break"
        _drag_side, start_x, start_w = self._sash_drag
        delta_phys = float(event.x_root - start_x)
        delta_logical = float(
            self.workspace_frame._reverse_widget_scaling(delta_phys)
        )
        proposed = int(round(start_w + delta_logical if side == "left" else start_w - delta_logical))
        if side == "left":
            self.people_panel_width = proposed
        else:
            self.detail_panel_width = proposed
        self._apply_panel_widths(active_side=side)
        return "break"

    def _finish_sash_drag(self, side: str, _event: tk.Event) -> str:
        if self._sash_drag is None or self._sash_drag[0] != side:
            return "break"
        self._sash_drag = None
        self._set_sash_grip_active(side, False)
        if side == "left":
            save_people_panel_width(self.people_panel_width)
        else:
            save_detail_panel_width(self.detail_panel_width)
        self.after_idle(self._reflow_graph_toolbar)
        self.after_idle(self._update_graph_minimap_viewport)
        self.after_idle(self._on_detail_canvas_configure)
        return "break"

    def _reset_sash_width(self, side: str) -> str:
        self._sash_drag = None
        self._set_sash_grip_active(side, False)
        if side == "left":
            self.people_panel_width = PEOPLE_PANEL_DEFAULT_WIDTH
            self._apply_panel_widths(active_side="left")
            save_people_panel_width(self.people_panel_width)
        else:
            self.detail_panel_width = DETAIL_PANEL_DEFAULT_WIDTH
            self._apply_panel_widths(active_side="right")
            save_detail_panel_width(self.detail_panel_width)
        self.after_idle(self._reflow_graph_toolbar)
        self.after_idle(self._update_graph_minimap_viewport)
        self.after_idle(self._on_detail_canvas_configure)
        return "break"

    def _hide_button_tooltip(self, _event: tk.Event | None = None) -> None:
        if self._button_tooltip_job is not None:
            try:
                self.after_cancel(self._button_tooltip_job)
            except tk.TclError:
                pass
            self._button_tooltip_job = None
        if self._button_tooltip_win is not None:
            try:
                if self._button_tooltip_win.winfo_exists():
                    self._button_tooltip_win.destroy()
            except tk.TclError:
                pass
            self._button_tooltip_win = None

    def _attach_button_tooltip(
        self, widget: ctk.CTkBaseClass, text_provider: Callable[[], str]
    ) -> None:
        def show() -> None:
            self._button_tooltip_job = None
            if not widget.winfo_exists():
                return
            self._hide_button_tooltip()
            tip = ctk.CTkToplevel(self)
            tip.withdraw()
            tip.overrideredirect(True)
            frame = ctk.CTkFrame(tip, corner_radius=6, border_width=1)
            frame.pack(fill="both", expand=True)
            ctk.CTkLabel(
                frame,
                text=text_provider(),
                font=ctk.CTkFont(size=12),
            ).pack(padx=8, pady=4)
            tip.update_idletasks()
            bx = widget.winfo_rootx()
            by = widget.winfo_rooty() + widget.winfo_height() + 6
            tip_w = tip.winfo_reqwidth()
            screen_w = self.winfo_screenwidth()
            x = max(8, min(bx, screen_w - tip_w - 8))
            tip.geometry(f"+{x}+{by}")
            tip.deiconify()
            tip.lift()
            self._button_tooltip_win = tip

        def schedule(_event: tk.Event) -> None:
            self._hide_button_tooltip()
            self._button_tooltip_job = self.after(350, show)

        widget.bind("<Enter>", schedule, add="+")
        widget.bind("<Leave>", self._hide_button_tooltip, add="+")
        widget.bind("<ButtonPress-1>", self._hide_button_tooltip, add="+")

    def _toggle_people_panel(self, _event: tk.Event | None = None) -> None:
        if not self.workspace_built:
            return
        self._hide_button_tooltip()
        self.people_panel_visible = not self.people_panel_visible
        save_show_people_panel(self.people_panel_visible)
        self._apply_panel_visibility()

    def _toggle_detail_panel(self, _event: tk.Event | None = None) -> None:
        if not self.workspace_built:
            return
        self._hide_button_tooltip()
        self.detail_panel_visible = not self.detail_panel_visible
        save_show_detail_panel(self.detail_panel_visible)
        self._apply_panel_visibility()

    def _apply_panel_visibility(self) -> None:
        if (
            self.workspace_frame is None
            or self.people_panel is None
            or self.graph_panel is None
            or self.detail_panel is None
            or not self.workspace_frame.winfo_exists()
        ):
            return
        if self.people_panel_visible:
            self.people_panel.grid()
            if self.left_sash is not None and self.left_sash.winfo_exists():
                self.left_sash.grid()
        else:
            self.people_panel.grid_remove()
            if self.left_sash is not None and self.left_sash.winfo_exists():
                self.left_sash.grid_remove()

        if self.detail_panel_visible:
            self.detail_panel.grid()
            if self.right_sash is not None and self.right_sash.winfo_exists():
                self.right_sash.grid()
        else:
            self.detail_panel.grid_remove()
            if self.right_sash is not None and self.right_sash.winfo_exists():
                self.right_sash.grid_remove()

        self._apply_panel_widths()

        if (
            self.toggle_people_button is not None
            and self.toggle_people_button.winfo_exists()
        ):
            self.toggle_people_button.configure(
                image=self._panel_toggle_icons[("left", self.people_panel_visible)]
            )
        if (
            self.toggle_detail_button is not None
            and self.toggle_detail_button.winfo_exists()
        ):
            self.toggle_detail_button.configure(
                image=self._panel_toggle_icons[("right", self.detail_panel_visible)]
            )
        self.after_idle(self._reflow_graph_toolbar)
        self.after_idle(self._update_graph_minimap_viewport)

    def _build_people_tab(self, tab: ctk.CTkFrame) -> None:
        tab.grid_columnconfigure(0, weight=1)
        tab.grid_rowconfigure(0, weight=1)
        sidebar = ctk.CTkFrame(tab, fg_color="transparent")
        sidebar.grid(row=0, column=0, sticky="nsew")
        sidebar.grid_columnconfigure(0, weight=1)
        sidebar.grid_rowconfigure(2, weight=1)
        ctk.CTkLabel(
            sidebar, text=t("People in family tree"), font=ctk.CTkFont(size=17, weight="bold")
        ).grid(row=0, column=0, padx=8, pady=(8, 8), sticky="w")
        self.search_entry = ctk.CTkEntry(
            sidebar, placeholder_text=t("Search person…")
        )
        self.search_entry.grid(row=1, column=0, padx=8, pady=(0, 8), sticky="ew")
        self.search_entry.bind("<KeyRelease>", self._schedule_people_refresh)
        list_container = ctk.CTkFrame(sidebar, corner_radius=8)
        list_container.grid(row=2, column=0, columnspan=2, padx=8, pady=4, sticky="nsew")
        list_container.grid_columnconfigure(0, weight=1)
        list_container.grid_rowconfigure(0, weight=1)
        dark = ctk.get_appearance_mode() == "Dark"
        self.people_list = tk.Listbox(
            list_container,
            height=12,
            activestyle="none",
            borderwidth=0,
            highlightthickness=0,
            exportselection=False,
            selectmode="browse",
            relief="flat",
            background=_theme_color("CTkFrame", "fg_color", dark),
            foreground=_theme_color("CTkLabel", "text_color", dark),
            selectbackground=_theme_color("CTkButton", "fg_color", dark),
            selectforeground=_theme_color("CTkButton", "text_color", dark),
            font=self._listbox_font(),
        )
        self.people_list.grid(row=0, column=0, padx=(8, 0), pady=8, sticky="nsew")
        list_scrollbar = ctk.CTkScrollbar(
            list_container, command=self.people_list.yview
        )
        list_scrollbar.grid(row=0, column=1, padx=(2, 6), pady=8, sticky="ns")
        self.people_list.configure(yscrollcommand=list_scrollbar.set)
        self.people_list.bind("<<ListboxSelect>>", self._on_people_list_select)
        self.people_list.bind("<Button-3>", self._on_people_list_right_click)
        if sys.platform == "darwin":
            self.people_list.bind("<Button-2>", self._on_people_list_right_click)
        self.count_label = ctk.CTkLabel(sidebar, text=_people_count_text(0), text_color="gray")
        self.count_label.grid(row=3, column=0, padx=8, pady=(4, 8), sticky="w")
        ctk.CTkButton(
            sidebar, text=t("+ Add person"), command=self._add_person
        ).grid(row=4, column=0, columnspan=2, padx=8, pady=(0, 8), sticky="ew")

    def _apply_people_list_theme(self) -> None:
        dark = ctk.get_appearance_mode() == "Dark"
        self.people_list.configure(
            background=_theme_color("CTkFrame", "fg_color", dark),
            foreground=_theme_color("CTkLabel", "text_color", dark),
            selectbackground=_theme_color("CTkButton", "fg_color", dark),
            selectforeground=_theme_color("CTkButton", "text_color", dark),
        )

    def _lineage_colors(self) -> dict[str, str]:
        return {item["key"]: item["color"] for item in self.store.list_lineages()}

    def _lineage_label(self, value: str | None) -> str:
        labels = {item["key"]: item["label"] for item in self.store.list_lineages()}
        return labels.get(value or "other", value or labels.get("other", t("Other")))

    def _lineage_labels(self, current: str | None) -> list[str]:
        lineages = self.store.list_lineages()
        labels = [item["label"] for item in lineages]
        if current and current not in {item["key"] for item in lineages}:
            labels.append(current)
        return labels

    def _lineage_value(self, label: str) -> str:
        for item in self.store.list_lineages():
            if item["label"] == label:
                return item["key"]
        return label or "other"

    def _run_in_background(
        self,
        message: str,
        work: Callable[[], Any],
        on_done: Callable[[Any], None],
        on_error: Callable[[BaseException], None] | None = None,
    ) -> None:
        """Run ``work`` in a thread while a spinner keeps the window responsive."""
        outcome: dict[str, Any] = {}

        def target() -> None:
            try:
                outcome["value"] = work()
            except BaseException as error:  # handed back to the Tk thread
                outcome["error"] = error

        self._show_busy(message)
        thread = threading.Thread(target=target, daemon=True)
        thread.start()

        def poll() -> None:
            if thread.is_alive():
                self.after(30, poll)
                return
            try:
                if "error" in outcome:
                    if on_error is None:
                        raise outcome["error"]
                    on_error(outcome["error"])
                else:
                    on_done(outcome["value"])
            finally:
                self._hide_busy()

        self.after(30, poll)

    def _ensure_busy_overlay(self) -> None:
        # Built outside background work: widget creation starves while a worker holds the GIL.
        if self.busy_overlay is not None and self.busy_overlay.winfo_exists():
            return
        overlay = ctk.CTkFrame(self, corner_radius=0)
        box = ctk.CTkFrame(overlay, corner_radius=12)
        box.place(relx=0.5, rely=0.5, anchor="center")
        self.busy_label = ctk.CTkLabel(box, font=ctk.CTkFont(size=15, weight="bold"))
        self.busy_label.pack(padx=36, pady=(24, 10))
        self.busy_bar = ctk.CTkProgressBar(box, mode="indeterminate", width=240)
        self.busy_bar.pack(padx=36, pady=(0, 26))
        self.busy_overlay = overlay

    def _show_busy(self, message: str) -> None:
        self._ensure_busy_overlay()
        self._busy_count += 1
        if self._busy_count > 1:
            if self.busy_overlay is not None:
                self.busy_label.configure(text=message)
            return

        def reveal() -> None:
            self._busy_show_job = None
            if self._busy_count == 0:
                return
            self._ensure_busy_overlay()
            self.busy_label.configure(text=message)
            self.busy_overlay.place(relx=0, rely=0, relwidth=1, relheight=1)
            self.busy_overlay.lift()
            self.busy_bar.start()

        # Short jobs finish before the delay, so the spinner never flickers.
        self._busy_show_job = self.after(150, reveal)

    def _hide_busy(self) -> None:
        self._busy_count = max(0, self._busy_count - 1)
        if self._busy_count:
            return
        if self._busy_show_job is not None:
            self.after_cancel(self._busy_show_job)
            self._busy_show_job = None
        if self.busy_overlay is not None and self.busy_overlay.winfo_exists():
            self.busy_bar.stop()
            self.busy_overlay.place_forget()

    def _save_title(self, _event: tk.Event | None = None) -> None:
        if self.store is None:
            return
        self.store.title = self.title_entry.get()
        self.title_entry.delete(0, "end")
        self.title_entry.insert(0, self.store.title)
        self._update_window_title()

    def _all_people(self) -> dict[str, dict[str, Any]]:
        return {person["id"]: person for person in self.store.list_people()}

    def _display_name(self, person: dict[str, Any]) -> str:
        return " ".join(
            part for part in (person.get("firstName", ""), person.get("lastName", "")) if part
        ) or t("New person")

    def _list_display_name(self, person: dict[str, Any]) -> str:
        return _format_person_list_name(self._display_name(person), person)

    def _close(self) -> None:
        self._flush_person_autosave()
        self._cancel_person_autosave()
        self._cancel_zoom_redraw()
        if self._update_check_job is not None:
            self.after_cancel(self._update_check_job)
            self._update_check_job = None
        if self.search_filter_job is not None:
            self.after_cancel(self.search_filter_job)
            self.search_filter_job = None
        if self._busy_show_job is not None:
            self.after_cancel(self._busy_show_job)
            self._busy_show_job = None
        self._hide_graph_tooltip()
        self._hide_button_tooltip()
        if self.store is not None:
            self.store.close()
        self.destroy()
        try:
            self.quit()
        except tk.TclError:
            pass


if __name__ == "__main__":
    _set_linux_process_name("Lineage+")
    _install_linux_portal_darkdetect()
    set_language(load_language_preference())
    ctk.set_appearance_mode(load_appearance_mode())
    ctk.set_default_color_theme("blue")
    app = GenealogyApp(initial_file=resolve_startup_file())
    app.mainloop()
