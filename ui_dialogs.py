"""Settings, updates, lineage manager, JSON backup, and PDF export dialogs."""

from __future__ import annotations

import json
from pathlib import Path
import sqlite3
import subprocess
import sys
import tempfile
import threading
import tkinter as tk
from tkinter import filedialog, messagebox
from typing import Any
import webbrowser

import customtkinter as ctk

from file_support import (
    is_windows_file_association_registered,
    load_appearance_mode,
    load_auto_check_updates,
    load_language_preference,
    load_skipped_update_version,
    load_ui_scale_preference,
    register_windows_file_association,
    save_appearance_mode,
    save_auto_check_updates,
    save_skipped_update_version,
    supports_windows_file_association,
    unregister_windows_file_association,
)
from genealogy import LINEAGE_EXTENSION, RODOKMEN_EXTENSION
from i18n import app_title, t
from pdf_export import (
    export_graph_pdf,
    export_people_profiles_pdf,
    filter_graph_for_export,
)
from ui_graph_helpers import (
    _decode_touchpad_scroll,
    _scale_graph_data,
    _scroll_pixels_from_wheel,
    _virtual_list_visible_range,
)
from ui_platform import _prepare_dialog_window, _safe_filename
from ui_widgets import (
    _language_option_labels,
    _language_option_names,
    _people_count_text,
    _person_matches_search,
)
from updater import (
    ReleaseInfo,
    can_fedora_dnf_update,
    can_self_update,
    check_for_update,
    download_rpm_update,
    download_update,
    install_fedora_rpm_update,
    is_flatpak,
    launch_windows_self_update,
)
from version import APP_VERSION


class AppDialogsMixin:
    def _open_settings(self) -> None:
        if self.settings_window and self.settings_window.winfo_exists():
            self.settings_window.focus()
            return

        has_open_store = self.store is not None
        window = ctk.CTkToplevel(self)
        self.settings_window = window
        window.title(t("Settings"))
        window.geometry("600x660" if has_open_store else "580x560")
        _prepare_dialog_window(window, self)
        window.grid_columnconfigure(0, weight=1)
        window.grid_rowconfigure(1, weight=1)
        window.protocol("WM_DELETE_WINDOW", window.destroy)

        ctk.CTkLabel(
            window, text=t("Application settings"), font=ctk.CTkFont(size=23, weight="bold")
        ).grid(row=0, column=0, padx=24, pady=(20, 10), sticky="w")
        content = ctk.CTkScrollableFrame(window)
        content.grid(row=1, column=0, padx=18, pady=(0, 18), sticky="nsew")
        content.grid_columnconfigure(0, weight=1)

        section_row = 0

        if has_open_store or supports_windows_file_association():
            file_section = ctk.CTkFrame(content)
            file_section.grid(row=section_row, column=0, padx=6, pady=6, sticky="ew")
            section_row += 1
            file_section.grid_columnconfigure(0, weight=1)
            file_section.grid_columnconfigure(1, weight=1)
            ctk.CTkLabel(
                file_section,
                text=t("Family tree file ({ext})", ext=LINEAGE_EXTENSION),
                font=ctk.CTkFont(size=17, weight="bold"),
            ).grid(row=0, column=0, columnspan=2, padx=14, pady=(12, 4), sticky="w")
            file_row = 1
            if self.store is not None:
                ctk.CTkLabel(
                    file_section,
                    text=t("Currently open file:\n{path}", path=self.store.path),
                    wraplength=470,
                    justify="left",
                    anchor="w",
                ).grid(row=file_row, column=0, columnspan=2, padx=14, pady=(0, 8), sticky="ew")
                file_row += 1

            if supports_windows_file_association():
                assoc_status = ctk.CTkLabel(
                    file_section,
                    text="",
                    text_color="gray",
                    wraplength=470,
                    justify="left",
                    anchor="w",
                )
                assoc_status.grid(
                    row=file_row, column=0, columnspan=2, padx=14, pady=(0, 8), sticky="ew"
                )
                register_btn = ctk.CTkButton(file_section, text="")
                register_btn.grid(row=file_row + 1, column=0, padx=(14, 6), pady=(0, 12), sticky="ew")
                unregister_btn = ctk.CTkButton(
                    file_section,
                    text=t("Remove association"),
                    fg_color="transparent",
                    border_width=1,
                    text_color=("gray10", "gray90"),
                )
                unregister_btn.grid(row=file_row + 1, column=1, padx=(6, 14), pady=(0, 12), sticky="ew")

                def refresh_assoc_ui() -> None:
                    registered = is_windows_file_association_registered()
                    if registered:
                        assoc_status.configure(
                            text=t(
                                "Extensions {ext} and {legacy} are associated with {app} "
                                "(open by double-clicking in Windows).",
                                ext=LINEAGE_EXTENSION,
                                legacy=RODOKMEN_EXTENSION,
                                app=app_title(),
                            )
                        )
                        register_btn.configure(
                            text=t("Update {ext} association", ext=LINEAGE_EXTENSION)
                        )
                        unregister_btn.configure(state="normal")
                    else:
                        assoc_status.configure(
                            text=t(
                                "Associate {ext} and {legacy} files to open them by "
                                "double-clicking in Windows (no administrator rights needed).",
                                ext=LINEAGE_EXTENSION,
                                legacy=RODOKMEN_EXTENSION,
                            )
                        )
                        register_btn.configure(
                            text=t("Associate {ext} files (Windows)", ext=LINEAGE_EXTENSION)
                        )
                        unregister_btn.configure(state="disabled")

                def do_register() -> None:
                    try:
                        register_windows_file_association(Path(__file__).resolve())
                    except (OSError, RuntimeError) as error:
                        messagebox.showerror(
                            t("Association failed"), str(error), parent=window
                        )
                        return
                    refresh_assoc_ui()
                    messagebox.showinfo(
                        t("File association registered"),
                        t(
                            "{ext} and {legacy} files will now open in {app} when double-clicked.",
                            ext=LINEAGE_EXTENSION,
                            legacy=RODOKMEN_EXTENSION,
                            app=app_title(),
                        ),
                        parent=window,
                    )

                def do_unregister() -> None:
                    try:
                        unregister_windows_file_association()
                    except (OSError, RuntimeError) as error:
                        messagebox.showerror(
                            t("Failed to remove association"), str(error), parent=window
                        )
                        return
                    refresh_assoc_ui()
                    messagebox.showinfo(
                        t("Association removed"),
                        t(
                            "File association for {ext} and {legacy} has been removed.",
                            ext=LINEAGE_EXTENSION,
                            legacy=RODOKMEN_EXTENSION,
                        ),
                        parent=window,
                    )

                register_btn.configure(command=do_register)
                unregister_btn.configure(command=do_unregister)
                refresh_assoc_ui()
            else:
                ctk.CTkLabel(
                    file_section,
                    text=t(
                        "Automatic {ext} double-click association in Windows is available on Windows. "
                        "On Linux/Fedora it is installed by the RPM package, or you can open files "
                        "via Open or as a command-line argument.",
                        ext=LINEAGE_EXTENSION,
                    ),
                    text_color="gray",
                    wraplength=470,
                    justify="left",
                    anchor="w",
                ).grid(row=file_row, column=0, columnspan=2, padx=14, pady=(0, 12), sticky="ew")

        appearance = ctk.CTkFrame(content)
        appearance.grid(row=section_row, column=0, padx=6, pady=6, sticky="ew")
        section_row += 1
        appearance.grid_columnconfigure(0, weight=1)
        ctk.CTkLabel(
            appearance, text=t("Appearance"), font=ctk.CTkFont(size=17, weight="bold")
        ).grid(row=0, column=0, padx=14, pady=(12, 4), sticky="w")
        ctk.CTkLabel(
            appearance,
            text=t("Changes take effect immediately across the entire application."),
        ).grid(row=1, column=0, padx=14, pady=(0, 12), sticky="w")
        mode_selector = ctk.CTkSegmentedButton(
            appearance,
            values=[t("Light"), t("Dark")],
            command=self._on_appearance_mode_selected,
        )
        mode_selector.set(
            t("Dark") if ctk.get_appearance_mode() == "Dark" else t("Light")
        )
        mode_selector.grid(row=0, column=1, rowspan=2, padx=14, pady=12)

        ctk.CTkLabel(
            appearance, text=t("UI scale"), font=ctk.CTkFont(size=14, weight="bold")
        ).grid(row=2, column=0, padx=14, pady=(4, 2), sticky="w")
        ctk.CTkLabel(
            appearance,
            text=t("Adjust text and control size (helpful on 4K / HiDPI displays)."),
            text_color="gray",
            wraplength=330,
            justify="left",
            anchor="w",
        ).grid(row=3, column=0, padx=14, pady=(0, 12), sticky="ew")
        scale_options = self._ui_scale_option_labels()
        scale_names = {value: label for label, value in scale_options.items()}
        scale_menu = ctk.CTkOptionMenu(
            appearance,
            values=list(scale_options.keys()),
            width=160,
            command=lambda label: self._on_ui_scale_selected(
                label, reopen_settings=True
            ),
        )
        scale_menu.set(
            scale_names.get(
                load_ui_scale_preference(), next(iter(scale_options.keys()))
            )
        )
        scale_menu.grid(row=2, column=1, rowspan=2, padx=14, pady=(4, 12), sticky="e")

        language_section = ctk.CTkFrame(content)
        language_section.grid(row=section_row, column=0, padx=6, pady=6, sticky="ew")
        section_row += 1
        language_section.grid_columnconfigure(0, weight=1)
        ctk.CTkLabel(
            language_section, text=t("Language"), font=ctk.CTkFont(size=17, weight="bold")
        ).grid(row=0, column=0, padx=14, pady=(12, 4), sticky="w")
        ctk.CTkLabel(
            language_section,
            text=t("Choose the interface language. System follows your operating system locale."),
            wraplength=470,
            justify="left",
            anchor="w",
        ).grid(row=1, column=0, padx=14, pady=(0, 8), sticky="ew")
        lang_options = _language_option_labels()
        lang_selector = ctk.CTkSegmentedButton(
            language_section,
            values=list(lang_options.keys()),
            command=lambda label: self._on_language_preference_selected(
                label, reopen_settings=True
            ),
        )
        lang_selector.set(
            _language_option_names().get(load_language_preference(), t("System"))
        )
        lang_selector.grid(row=2, column=0, padx=14, pady=(0, 12), sticky="w")

        if has_open_store:
            backup = ctk.CTkFrame(content)
            backup.grid(row=section_row, column=0, padx=6, pady=6, sticky="ew")
            section_row += 1
            backup.grid_columnconfigure(0, weight=1)
            backup.grid_columnconfigure(1, weight=1)
            ctk.CTkLabel(
                backup, text=t("JSON backup"), font=ctk.CTkFont(size=17, weight="bold")
            ).grid(row=0, column=0, columnspan=2, padx=14, pady=(12, 4), sticky="w")
            include_photos = ctk.BooleanVar(value=True)
            ctk.CTkCheckBox(
                backup,
                text=t("Include photos (larger file)"),
                variable=include_photos,
            ).grid(row=1, column=0, columnspan=2, padx=14, pady=(4, 10), sticky="w")
            ctk.CTkButton(
                backup,
                text=t("Export JSON"),
                command=lambda: self._export_json(include_photos.get()),
            ).grid(row=2, column=0, padx=14, pady=(0, 12), sticky="ew")
            ctk.CTkButton(
                backup, text=t("Import JSON"), command=self._import_json
            ).grid(row=2, column=1, padx=14, pady=(0, 12), sticky="ew")

            photo_section = ctk.CTkFrame(content)
            photo_section.grid(row=section_row, column=0, padx=6, pady=6, sticky="ew")
            section_row += 1
            photo_section.grid_columnconfigure(0, weight=1)
            ctk.CTkLabel(
                photo_section, text=t("Photos"), font=ctk.CTkFont(size=17, weight="bold")
            ).grid(row=0, column=0, padx=14, pady=(12, 4), sticky="w")
            ctk.CTkLabel(
                photo_section,
                text=t(
                    "Photos are stored directly inside the {ext} file. Tag people by "
                    "drawing a box around their face.",
                    ext=LINEAGE_EXTENSION,
                ),
                wraplength=470,
                justify="left",
            ).grid(row=1, column=0, padx=14, pady=(0, 10), sticky="w")
            ctk.CTkButton(
                photo_section, text=t("Manage photos…"), command=self._open_photo_manager
            ).grid(row=2, column=0, padx=14, pady=(0, 12), sticky="ew")

            lineage_section = ctk.CTkFrame(content)
            lineage_section.grid(row=section_row, column=0, padx=6, pady=6, sticky="ew")
            section_row += 1
            lineage_section.grid_columnconfigure(0, weight=1)
            ctk.CTkLabel(
                lineage_section, text=t("Lineages"), font=ctk.CTkFont(size=17, weight="bold")
            ).grid(row=0, column=0, padx=14, pady=(12, 4), sticky="w")
            ctk.CTkLabel(
                lineage_section,
                text=t(
                    "Lineage names and colors (card stripe and connector color). "
                    "Lineages can be added or removed."
                ),
                wraplength=470,
                justify="left",
            ).grid(row=1, column=0, padx=14, pady=(0, 10), sticky="w")
            ctk.CTkButton(
                lineage_section,
                text=t("Manage lineages…"),
                command=self._open_lineage_manager,
            ).grid(row=2, column=0, padx=14, pady=(0, 12), sticky="ew")

            health_section = ctk.CTkFrame(content)
            health_section.grid(row=section_row, column=0, padx=6, pady=6, sticky="ew")
            section_row += 1
            health_section.grid_columnconfigure(0, weight=1)
            ctk.CTkLabel(
                health_section,
                text=t("Database maintenance"),
                font=ctk.CTkFont(size=17, weight="bold"),
            ).grid(row=0, column=0, padx=14, pady=(12, 4), sticky="w")
            ctk.CTkLabel(
                health_section,
                text=t(
                    "Checks SQLite file integrity and family tree consistency. "
                    "Before repairing, a timestamped .bak backup is automatically saved next to your file."
                ),
                wraplength=470,
                justify="left",
            ).grid(row=1, column=0, padx=14, pady=(0, 10), sticky="w")
            ctk.CTkButton(
                health_section,
                text=t("Check & repair database…"),
                command=self._open_database_health_dialog,
            ).grid(row=2, column=0, padx=14, pady=(0, 12), sticky="ew")

        update_section = ctk.CTkFrame(content)
        update_section.grid(row=section_row, column=0, padx=6, pady=6, sticky="ew")
        update_section.grid_columnconfigure(0, weight=1)
        if is_flatpak():
            ctk.CTkLabel(
                update_section,
                text=t("Application version"),
                font=ctk.CTkFont(size=17, weight="bold"),
            ).grid(row=0, column=0, padx=14, pady=(12, 4), sticky="w")
            ctk.CTkLabel(
                update_section,
                text=t("Current application version: {version}", version=APP_VERSION),
                anchor="w",
            ).grid(row=1, column=0, padx=14, pady=(0, 4), sticky="ew")
            ctk.CTkLabel(
                update_section,
                text=t("Updates are managed automatically through Flatpak."),
                text_color="gray",
                anchor="w",
                justify="left",
                wraplength=470,
            ).grid(row=2, column=0, padx=14, pady=(0, 12), sticky="ew")
        else:
            ctk.CTkLabel(
                update_section,
                text=t("Updates"),
                font=ctk.CTkFont(size=17, weight="bold"),
            ).grid(row=0, column=0, padx=14, pady=(12, 4), sticky="w")
            ctk.CTkLabel(
                update_section,
                text=t("Current application version: {version}", version=APP_VERSION),
                text_color="gray",
                anchor="w",
            ).grid(row=1, column=0, padx=14, pady=(0, 6), sticky="ew")
            auto_check_var = ctk.BooleanVar(value=load_auto_check_updates())
            ctk.CTkCheckBox(
                update_section,
                text=t("Automatically check for updates on startup"),
                variable=auto_check_var,
                command=lambda: save_auto_check_updates(auto_check_var.get()),
            ).grid(row=2, column=0, padx=14, pady=(0, 10), sticky="w")
            check_updates_btn = ctk.CTkButton(
                update_section,
                text=t("Check for updates"),
                command=lambda: self._start_update_check(
                    manual=True, parent=window, trigger_button=check_updates_btn
                ),
            )
            check_updates_btn.grid(row=3, column=0, padx=14, pady=(0, 12), sticky="ew")
        window.bind("<Escape>", lambda _event: window.destroy())

    def _start_update_check(
        self,
        *,
        manual: bool,
        parent: tk.Misc | None = None,
        trigger_button: ctk.CTkButton | None = None,
    ) -> None:
        self._update_check_job = None
        if self._checking_updates:
            return
        self._checking_updates = True
        if trigger_button is not None and trigger_button.winfo_exists():
            trigger_button.configure(state="disabled", text=t("Checking for updates…"))

        outcome: dict[str, Any] = {}

        def worker() -> None:
            try:
                outcome["release"] = check_for_update(APP_VERSION)
            except Exception as error:
                outcome["error"] = error

        thread = threading.Thread(target=worker, daemon=True)
        thread.start()

        def poll() -> None:
            if not self.winfo_exists():
                return
            if thread.is_alive():
                self.after(60, poll)
                return
            self._checking_updates = False
            if trigger_button is not None and trigger_button.winfo_exists():
                trigger_button.configure(state="normal", text=t("Check for updates"))
            owner = parent if (parent is not None and parent.winfo_exists()) else self
            if "error" in outcome:
                if manual:
                    messagebox.showerror(
                        t("Update check"), str(outcome["error"]), parent=owner
                    )
                return
            release: ReleaseInfo | None = outcome.get("release")
            if release is None:
                if manual:
                    messagebox.showinfo(
                        t("Updates"),
                        t(
                            "You are using the latest version of the application ({version}).",
                            version=APP_VERSION,
                        ),
                        parent=owner,
                    )
                return
            if not manual and release.version == load_skipped_update_version():
                return
            self._show_update_dialog(release, parent=owner)

        self.after(60, poll)

    def _show_update_dialog(
        self, release: ReleaseInfo, parent: tk.Misc | None = None
    ) -> None:
        if self.update_window is not None and self.update_window.winfo_exists():
            self.update_window.focus()
            return
        owner = parent if (parent is not None and parent.winfo_exists()) else self
        window = ctk.CTkToplevel(owner)
        self.update_window = window
        window.title(t("Update available — {version}", version=release.version))
        window.geometry("540x430")
        window.minsize(460, 360)
        _prepare_dialog_window(window, owner)
        window.grid_columnconfigure(0, weight=1)
        window.grid_rowconfigure(2, weight=1)

        ctk.CTkLabel(
            window,
            text=t("A new version of {app} is available", app=app_title()),
            font=ctk.CTkFont(size=20, weight="bold"),
            anchor="w",
        ).grid(row=0, column=0, padx=20, pady=(18, 4), sticky="ew")
        use_fedora_dnf = can_fedora_dnf_update() and bool(release.rpm_asset_url)
        displayed_size = (
            release.rpm_asset_size if use_fedora_dnf else release.asset_size
        )
        size_mb = (
            f" · {displayed_size / (1024 * 1024):.1f} MB"
            if displayed_size > 0
            else ""
        )
        ctk.CTkLabel(
            window,
            text=t(
                "Current version: {current}  →  New version: {latest}{size}",
                current=APP_VERSION,
                latest=release.version,
                size=size_mb,
            ),
            text_color="gray",
            anchor="w",
        ).grid(row=1, column=0, padx=20, pady=(0, 10), sticky="ew")

        notes_box = ctk.CTkTextbox(window)
        notes_box.grid(row=2, column=0, padx=20, pady=(0, 10), sticky="nsew")
        notes_box.insert(
            "1.0",
            release.notes
            or t("See release details on the GitHub releases page."),
        )
        notes_box.configure(state="disabled")

        progress_frame = ctk.CTkFrame(window, fg_color="transparent")
        progress_frame.grid(row=3, column=0, padx=20, pady=(0, 8), sticky="ew")
        progress_frame.grid_columnconfigure(0, weight=1)
        progress_label = ctk.CTkLabel(progress_frame, text="", text_color="gray", anchor="w")
        progress_label.grid(row=0, column=0, sticky="ew")
        progress_bar = ctk.CTkProgressBar(progress_frame)
        progress_bar.set(0)
        progress_bar.grid(row=1, column=0, pady=(4, 0), sticky="ew")
        progress_frame.grid_remove()

        actions = ctk.CTkFrame(window, fg_color="transparent")
        actions.grid(row=4, column=0, padx=20, pady=(4, 18), sticky="ew")
        actions.grid_columnconfigure(1, weight=1)

        cancelled = {"flag": False}
        downloading = {"active": False}

        def close_dialog() -> None:
            cancelled["flag"] = True
            if window.winfo_exists():
                window.destroy()

        def skip_version() -> None:
            save_skipped_update_version(release.version)
            close_dialog()

        def open_release_page() -> None:
            webbrowser.open(release.html_url)

        skip_btn = ctk.CTkButton(
            actions,
            text=t("Skip version"),
            width=120,
            fg_color="transparent",
            border_width=1,
            text_color=("gray10", "gray90"),
            command=skip_version,
        )
        skip_btn.grid(row=0, column=0, sticky="w")

        later_btn = ctk.CTkButton(
            actions,
            text=t("Later"),
            width=86,
            fg_color="transparent",
            border_width=1,
            text_color=("gray10", "gray90"),
            command=close_dialog,
        )
        later_btn.grid(row=0, column=2, padx=(0, 8))

        if can_self_update() and release.asset_url:
            install_btn = ctk.CTkButton(
                actions, text=t("Download and update"), width=180
            )
            install_btn.grid(row=0, column=3)

            def start_download() -> None:
                if downloading["active"]:
                    return
                downloading["active"] = True
                cancelled["flag"] = False
                install_btn.configure(state="disabled", text=t("Downloading…"))
                skip_btn.configure(state="disabled")
                later_btn.configure(text=t("Cancel"))
                progress_frame.grid()
                progress_label.configure(text=t("Downloading update…"))
                progress_bar.set(0)

                current_exe = Path(sys.executable).resolve()
                staged_path = current_exe.with_name(current_exe.name + ".new")
                state: dict[str, Any] = {"downloaded": 0, "total": release.asset_size}

                def on_progress(downloaded: int, total: int) -> None:
                    state["downloaded"] = downloaded
                    state["total"] = total

                def worker() -> None:
                    try:
                        download_update(
                            release,
                            staged_path,
                            on_progress=on_progress,
                            should_cancel=lambda: cancelled["flag"],
                        )
                        state["done"] = True
                    except Exception as error:
                        state["error"] = error

                thread = threading.Thread(target=worker, daemon=True)
                thread.start()

                def poll_download() -> None:
                    if not window.winfo_exists():
                        cancelled["flag"] = True
                        return
                    downloaded = state["downloaded"]
                    total = state["total"]
                    if total > 0:
                        fraction = min(1.0, downloaded / total)
                        progress_bar.set(fraction)
                        progress_label.configure(
                            text=t(
                                "Downloading update… {downloaded:.1f} / {total:.1f} MB ({percent} %)",
                                downloaded=downloaded / (1024 * 1024),
                                total=total / (1024 * 1024),
                                percent=int(fraction * 100),
                            )
                        )
                    else:
                        progress_label.configure(
                            text=t(
                                "Downloading update… {downloaded:.1f} MB",
                                downloaded=downloaded / (1024 * 1024),
                            )
                        )
                    if thread.is_alive():
                        window.after(80, poll_download)
                        return
                    downloading["active"] = False
                    if "error" in state:
                        progress_frame.grid_remove()
                        install_btn.configure(
                            state="normal", text=t("Download and update")
                        )
                        skip_btn.configure(state="normal")
                        later_btn.configure(text=t("Later"))
                        if not cancelled["flag"]:
                            if messagebox.askyesno(
                                t("Update failed"),
                                t(
                                    "{error}\n\nWould you like to open the release page in your browser instead?",
                                    error=state["error"],
                                ),
                                parent=window,
                            ):
                                open_release_page()
                        return

                    progress_label.configure(
                        text=t("Update downloaded. Restarting application…")
                    )
                    progress_bar.set(1.0)
                    window.update_idletasks()
                    self._flush_person_autosave()
                    self._save_title()
                    open_file = self.store.path if self.store is not None else None
                    try:
                        launch_windows_self_update(
                            staged_path,
                            target_exe=current_exe,
                            reopen_file=open_file,
                        )
                    except OSError as error:
                        messagebox.showerror(
                            t("Cannot start update"), str(error), parent=window
                        )
                        return
                    self._close()

                window.after(80, poll_download)

            install_btn.configure(command=start_download)
        elif use_fedora_dnf:
            install_btn = ctk.CTkButton(
                actions, text=t("Download and update (DNF)"), width=215
            )
            install_btn.grid(row=0, column=3)

            def start_fedora_download() -> None:
                if downloading["active"]:
                    return
                downloading["active"] = True
                cancelled["flag"] = False
                install_btn.configure(state="disabled", text=t("Downloading…"))
                skip_btn.configure(state="disabled")
                later_btn.configure(text=t("Cancel"))
                progress_frame.grid()
                progress_label.configure(text=t("Downloading RPM package…"))
                progress_bar.configure(mode="determinate")
                progress_bar.set(0)

                rpm_filename = (
                    release.rpm_asset_name
                    or f"lineage-plus-{release.version}.rpm"
                )
                staged_rpm = Path(tempfile.gettempdir()) / rpm_filename
                state: dict[str, Any] = {
                    "downloaded": 0,
                    "total": release.rpm_asset_size,
                }

                def on_progress(downloaded: int, total: int) -> None:
                    state["downloaded"] = downloaded
                    state["total"] = total

                def worker() -> None:
                    try:
                        download_rpm_update(
                            release,
                            staged_rpm,
                            on_progress=on_progress,
                            should_cancel=lambda: cancelled["flag"],
                        )
                        state["done"] = True
                    except Exception as error:
                        state["error"] = error

                thread = threading.Thread(target=worker, daemon=True)
                thread.start()

                def reset_controls() -> None:
                    downloading["active"] = False
                    progress_bar.stop()
                    progress_bar.configure(mode="determinate")
                    progress_frame.grid_remove()
                    install_btn.configure(
                        state="normal", text=t("Download and update (DNF)")
                    )
                    skip_btn.configure(state="normal")
                    later_btn.configure(state="normal", text=t("Later"))

                def poll_download() -> None:
                    if not window.winfo_exists():
                        cancelled["flag"] = True
                        return
                    downloaded = state["downloaded"]
                    total = state["total"]
                    if total > 0:
                        fraction = min(1.0, downloaded / total)
                        progress_bar.set(fraction)
                        progress_label.configure(
                            text=t(
                                "Downloading RPM package… {downloaded:.1f} / {total:.1f} MB ({percent} %)",
                                downloaded=downloaded / (1024 * 1024),
                                total=total / (1024 * 1024),
                                percent=int(fraction * 100),
                            )
                        )
                    else:
                        progress_label.configure(
                            text=t(
                                "Downloading RPM package… {downloaded:.1f} MB",
                                downloaded=downloaded / (1024 * 1024),
                            )
                        )
                    if thread.is_alive():
                        window.after(80, poll_download)
                        return
                    if "error" in state:
                        reset_controls()
                        if not cancelled["flag"]:
                            if messagebox.askyesno(
                                t("Update failed"),
                                t(
                                    "{error}\n\nWould you like to open the release page in your browser instead?",
                                    error=state["error"],
                                ),
                                parent=window,
                            ):
                                open_release_page()
                        return

                    self._flush_person_autosave()
                    self._save_title()
                    open_file = self.store.path if self.store is not None else None
                    install_btn.configure(text=t("Installing…"))
                    later_btn.configure(state="disabled")
                    progress_label.configure(
                        text=t("Installing update via DNF (confirm authorization)…")
                    )
                    progress_bar.configure(mode="indeterminate")
                    progress_bar.start()

                    install_state: dict[str, Any] = {}

                    def install_worker() -> None:
                        try:
                            install_fedora_rpm_update(
                                staged_rpm, reopen_file=open_file
                            )
                            install_state["done"] = True
                        except Exception as error:
                            install_state["error"] = error

                    install_thread = threading.Thread(
                        target=install_worker, daemon=True
                    )
                    install_thread.start()

                    def poll_install() -> None:
                        if install_thread.is_alive():
                            if window.winfo_exists():
                                window.after(120, poll_install)
                            return
                        if "error" in install_state:
                            if window.winfo_exists():
                                reset_controls()
                                if messagebox.askyesno(
                                    t("Update failed"),
                                    t(
                                        "{error}\n\nWould you like to open the release page in your browser instead?",
                                        error=install_state["error"],
                                    ),
                                    parent=window,
                                ):
                                    open_release_page()
                            return
                        self._close()

                    window.after(120, poll_install)

                window.after(80, poll_download)

            install_btn.configure(command=start_fedora_download)
        else:
            ctk.CTkButton(
                actions,
                text=t("Open release on GitHub"),
                width=190,
                command=open_release_page,
            ).grid(row=0, column=3)

        window.protocol("WM_DELETE_WINDOW", close_dialog)
        window.bind("<Escape>", lambda _event: close_dialog())

    def _open_database_health_dialog(self) -> None:
        if self.store is None:
            return
        self._flush_person_autosave()
        existing = getattr(self, "db_health_window", None)
        if existing is not None and existing.winfo_exists():
            existing.lift()
            existing.focus_force()
            return

        dialog = ctk.CTkToplevel(self)
        dialog.title(t("Database check & repair"))
        dialog.geometry("660x520")
        dialog.minsize(520, 400)
        _prepare_dialog_window(dialog, self)
        dialog.grid_columnconfigure(0, weight=1)
        dialog.grid_rowconfigure(2, weight=1)
        self.db_health_window = dialog

        ctk.CTkLabel(
            dialog,
            text=t("Database check & repair"),
            font=ctk.CTkFont(size=20, weight="bold"),
            anchor="w",
        ).grid(row=0, column=0, padx=20, pady=(16, 4), sticky="ew")

        status_label = ctk.CTkLabel(
            dialog,
            text="",
            justify="left",
            anchor="w",
            wraplength=530,
        )
        status_label.grid(row=1, column=0, padx=20, pady=(0, 8), sticky="ew")

        results_box = ctk.CTkScrollableFrame(dialog)
        results_box.grid(row=2, column=0, padx=20, pady=(0, 10), sticky="nsew")
        results_box.grid_columnconfigure(0, weight=1)

        actions = ctk.CTkFrame(dialog, fg_color="transparent")
        actions.grid(row=3, column=0, padx=20, pady=(0, 16), sticky="ew")
        actions.grid_columnconfigure(0, weight=1)

        recheck_btn = ctk.CTkButton(
            actions,
            text=t("Re-check"),
            fg_color="transparent",
            border_width=1,
            text_color=("gray10", "gray90"),
            width=110,
        )
        recheck_btn.grid(row=0, column=0, sticky="w")

        repair_btn = ctk.CTkButton(
            actions,
            text=t("Create backup & repair"),
            width=190,
        )
        repair_btn.grid(row=0, column=1, padx=(8, 8), sticky="e")

        close_btn = ctk.CTkButton(
            actions,
            text=t("Close"),
            fg_color="transparent",
            border_width=1,
            text_color=("gray10", "gray90"),
            width=96,
            command=dialog.destroy,
        )
        close_btn.grid(row=0, column=2, sticky="e")

        severity_badges = {
            "error": ("#c94a4a", t("Error")),
            "warning": ("#c98a2c", t("Warning")),
            "info": ("#4a80b5", t("Info")),
        }

        def render_issues(
            issues: list[dict[str, Any]],
            *,
            banner: str | None = None,
        ) -> None:
            for child in results_box.winfo_children():
                child.destroy()

            fixable_count = sum(1 for item in issues if item.get("auto_fixable"))
            if banner is not None:
                status_label.configure(text=banner)
            elif not issues:
                status_label.configure(
                    text=t("Database is healthy — no integrity or consistency issues found.")
                )
            elif fixable_count > 0:
                status_label.configure(
                    text=t(
                        "Found {total} issue(s) ({fixable} can be repaired automatically after creating a .bak backup).",
                        total=len(issues),
                        fixable=fixable_count,
                    )
                )
            else:
                status_label.configure(
                    text=t(
                        "Found {total} issue(s) requiring manual review.",
                        total=len(issues),
                    )
                )

            if not issues:
                ctk.CTkLabel(
                    results_box,
                    text=t("✓ SQLite file integrity, foreign keys, root person, unions, and lineages are valid."),
                    text_color=("#1f7a3f", "#6fd494"),
                    justify="left",
                    anchor="w",
                    wraplength=500,
                ).grid(row=0, column=0, padx=8, pady=12, sticky="ew")
            else:
                for row_idx, item in enumerate(issues):
                    card = ctk.CTkFrame(results_box)
                    card.grid(row=row_idx, column=0, padx=4, pady=5, sticky="ew")
                    card.grid_columnconfigure(1, weight=1)
                    color, badge_text = severity_badges.get(
                        item.get("severity", "info"), ("#4a80b5", t("Info"))
                    )
                    ctk.CTkLabel(
                        card,
                        text=badge_text,
                        fg_color=color,
                        text_color="#ffffff",
                        corner_radius=6,
                        width=76,
                        font=ctk.CTkFont(size=11, weight="bold"),
                    ).grid(row=0, column=0, padx=(10, 10), pady=(10, 4), sticky="nw")
                    ctk.CTkLabel(
                        card,
                        text=item["summary"],
                        font=ctk.CTkFont(size=13, weight="bold"),
                        justify="left",
                        anchor="w",
                        wraplength=470,
                    ).grid(row=0, column=1, padx=(0, 12), pady=(10, 2), sticky="ew")

                    next_row = 1
                    description = str(item.get("description") or "").strip()
                    if description:
                        ctk.CTkLabel(
                            card,
                            text=description,
                            text_color=("gray30", "gray72"),
                            font=ctk.CTkFont(size=12),
                            justify="left",
                            anchor="w",
                            wraplength=470,
                        ).grid(
                            row=next_row,
                            column=1,
                            padx=(0, 12),
                            pady=(0, 6 if item.get("items") else 10),
                            sticky="ew",
                        )
                        next_row += 1

                    raw_items = list(item.get("items") or ())
                    if raw_items:
                        max_shown = 10
                        shown = [f"• {entry}" for entry in raw_items[:max_shown]]
                        if len(raw_items) > max_shown:
                            shown.append(
                                t("… and {count} more", count=len(raw_items) - max_shown)
                            )
                        ctk.CTkLabel(
                            card,
                            text="\n".join(shown),
                            font=ctk.CTkFont(size=12),
                            justify="left",
                            anchor="w",
                            wraplength=470,
                        ).grid(
                            row=next_row,
                            column=1,
                            padx=(4, 12),
                            pady=(0, 10),
                            sticky="ew",
                        )

            repair_btn.configure(state="normal" if fixable_count > 0 else "disabled")

        def run_check() -> None:
            if self.store is None:
                return
            issues = self.store.check_database_health()
            render_issues(issues)

        def run_repair() -> None:
            if self.store is None:
                return
            try:
                result = self.store.repair_database(create_backup=True)
            except (OSError, ValueError, RuntimeError, sqlite3.Error) as error:
                messagebox.showerror(
                    t("Database repair failed"), str(error), parent=dialog
                )
                return

            self._sync_parent_choices()
            self._refresh_people()
            if self.selected_id and self.store.get_person(self.selected_id):
                self._render_person()
            else:
                self._select_initial_person()
            self._draw_graph(preserve_view=False)

            backup_path = result.get("backup_path")
            backup_msg = (
                t(" Backup saved as {name}.", name=backup_path.name)
                if backup_path is not None
                else ""
            )
            fixed_count = len(result.get("fixed", []))
            remaining = result.get("remaining", [])
            if not remaining:
                banner = t(
                    "Repaired {count} issue(s). Database is now healthy.{backup}",
                    count=fixed_count,
                    backup=backup_msg,
                )
            else:
                banner = t(
                    "Repaired {count} issue(s); {remaining} still require manual review.{backup}",
                    count=fixed_count,
                    remaining=len(remaining),
                    backup=backup_msg,
                )
            render_issues(remaining, banner=banner)

        recheck_btn.configure(command=run_check)
        repair_btn.configure(command=run_repair)
        dialog.bind("<Escape>", lambda _event: dialog.destroy())
        run_check()

    def _open_lineage_manager(self) -> None:
        if self.lineage_window and self.lineage_window.winfo_exists():
            self.lineage_window.focus()
            return
        window = ctk.CTkToplevel(self)
        self.lineage_window = window
        window.title(t("Lineages"))
        window.geometry("560x520")
        _prepare_dialog_window(window, self)
        window.grid_columnconfigure(0, weight=1)
        window.grid_rowconfigure(1, weight=1)
        ctk.CTkLabel(
            window, text=t("Lineages"), font=ctk.CTkFont(size=22, weight="bold")
        ).grid(row=0, column=0, padx=20, pady=(18, 8), sticky="w")
        rows = ctk.CTkScrollableFrame(window)
        rows.grid(row=1, column=0, padx=16, pady=8, sticky="nsew")
        rows.grid_columnconfigure(1, weight=1)

        def changed() -> None:
            self._on_lineages_changed()
            fill()

        def fail(error: ValueError) -> None:
            messagebox.showerror(t("Lineage"), str(error), parent=window)
            fill()

        def pick_color(item: dict[str, str]) -> None:
            from tkinter import colorchooser

            _rgb, color = colorchooser.askcolor(
                item["color"],
                parent=window,
                title=t("Color — {label}", label=item["label"]),
            )
            if not color:
                return
            try:
                self.store.update_lineage(item["key"], item["label"], color)
            except ValueError as error:
                fail(error)
                return
            changed()

        def rename(item: dict[str, str], entry: ctk.CTkEntry) -> None:
            label = entry.get().strip()
            if label == item["label"]:
                return
            try:
                self.store.update_lineage(item["key"], label, item["color"])
            except ValueError as error:
                fail(error)
                return
            changed()

        def remove(item: dict[str, str]) -> None:
            if not messagebox.askyesno(
                t("Remove lineage"),
                t(
                    'Remove lineage "{label}"? People assigned to it will be moved to Other.',
                    label=item["label"],
                ),
                parent=window,
            ):
                return
            try:
                self.store.delete_lineage(item["key"])
            except ValueError as error:
                fail(error)
                return
            changed()

        def add() -> None:
            self.store.add_lineage(t("New lineage"), "#8a8f98")
            changed()

        def fill() -> None:
            for child in rows.winfo_children():
                child.destroy()
            for index, item in enumerate(self.store.list_lineages()):
                ctk.CTkButton(
                    rows,
                    text="",
                    width=40,
                    fg_color=item["color"],
                    hover_color=item["color"],
                    command=lambda item=item: pick_color(item),
                ).grid(row=index, column=0, padx=(6, 8), pady=4)
                entry = ctk.CTkEntry(rows)
                entry.insert(0, item["label"])
                entry.grid(row=index, column=1, padx=4, pady=4, sticky="ew")
                entry.bind("<Return>", lambda _e, item=item, entry=entry: rename(item, entry))
                entry.bind("<FocusOut>", lambda _e, item=item, entry=entry: rename(item, entry))
                ctk.CTkButton(
                    rows,
                    text=t("Remove"),
                    width=80,
                    fg_color="#a64242",
                    hover_color="#873737",
                    state="disabled" if item["key"] == "other" else "normal",
                    command=lambda item=item: remove(item),
                ).grid(row=index, column=2, padx=(8, 6), pady=4)

        ctk.CTkButton(window, text=t("+ Add lineage"), command=add).grid(
            row=2, column=0, padx=18, pady=(8, 18), sticky="ew"
        )
        fill()

    def _on_lineages_changed(self) -> None:
        valid_keys = {item["key"] for item in self.store.list_lineages()}
        self.hidden_lineages &= valid_keys
        self._update_lineage_filter_button()
        if (
            self.lineage_filter_window is not None
            and self.lineage_filter_window.winfo_exists()
        ):
            self.lineage_filter_window.destroy()
            self.lineage_filter_window = None
        if self.lineage_menu is not None and self.selected_id:
            person = self.store.get_person(self.selected_id)
            if person is not None:
                self.lineage_menu.configure(
                    values=self._lineage_labels(person.get("lineage"))
                )
                self.lineage_menu.set(self._lineage_label(person.get("lineage")))
        self._draw_graph(preserve_view=True)

    def _on_appearance_mode_selected(self, label: str) -> None:
        mode = "Dark" if label == t("Dark") else "Light"
        ctk.set_appearance_mode(mode)
        save_appearance_mode(mode)
        if self.store is not None:
            self.store.appearance_mode = mode
        if self.workspace_built:
            self._apply_people_list_theme()
            if (
                self._cached_graph_base is not None
                and hasattr(self, "graph_canvas")
                and self.graph_canvas.winfo_exists()
            ):
                self._cancel_zoom_redraw()
                canvas = self.graph_canvas
                effective_scale = self.graph_scale * self._effective_display_scale()
                self._render_graph(
                    _scale_graph_data(self._cached_graph_base, effective_scale),
                    preserve_view=True,
                    old_x=canvas.xview()[0],
                    old_y=canvas.yview()[0],
                    reuse_minimap=False,
                )
            else:
                self._draw_graph(preserve_view=True)

    def _export_json(self, include_photos: bool = True) -> None:
        self._flush_person_autosave()
        path = filedialog.asksaveasfilename(
            title=t("Export family tree"),
            defaultextension=".json",
            initialfile="family-tree-backup.json",
            filetypes=[("JSON", "*.json")],
        )
        if not path:
            return
        try:
            with open(path, "w", encoding="utf-8") as file:
                json.dump(
                    self.store.export_backup(include_photos=include_photos),
                    file,
                    ensure_ascii=False,
                    indent=2,
                )
        except OSError as error:
            messagebox.showerror(t("Export failed"), str(error), parent=self)
            return
        contents = t("including photos") if include_photos else t("without photos")
        messagebox.showinfo(
            t("Export complete"),
            t("Family tree backup was saved ({mode}).", mode=contents),
            parent=self,
        )

    def _export_graph_pdf(self) -> None:
        if self.store is None:
            return
        self._flush_person_autosave()
        if (
            self.pdf_export_window is not None
            and self.pdf_export_window.winfo_exists()
        ):
            self.pdf_export_window.focus()
            return

        all_people = self.store.list_people()
        if not all_people:
            messagebox.showwarning(
                t("PDF export failed"),
                t("An empty family tree cannot be exported."),
                parent=self,
            )
            return

        all_families = self.store.list_families()
        lineages = self.store.list_lineages()
        ordered_people = [
            person for person, _depth in self._ordered_people(all_people)
        ]

        window = ctk.CTkToplevel(self)
        self.pdf_export_window = window
        window.title(t("Export to PDF"))
        window.geometry("620x640")
        window.minsize(520, 500)
        _prepare_dialog_window(window, self)
        window.grid_columnconfigure(0, weight=1)
        window.grid_rowconfigure(2, weight=1)

        ctk.CTkLabel(
            window,
            text=t("Export to PDF"),
            font=ctk.CTkFont(size=22, weight="bold"),
        ).grid(row=0, column=0, padx=20, pady=(16, 8), sticky="w")

        mode_graph_label = t("Family tree graph")
        mode_profiles_label = t("Person profiles")
        mode_selector = ctk.CTkSegmentedButton(
            window, values=[mode_graph_label, mode_profiles_label]
        )
        mode_selector.set(mode_graph_label)
        mode_selector.grid(row=1, column=0, padx=20, pady=(0, 10), sticky="ew")

        body = ctk.CTkFrame(window, fg_color="transparent")
        body.grid(row=2, column=0, padx=20, pady=(0, 8), sticky="nsew")
        body.grid_columnconfigure(0, weight=1)
        body.grid_rowconfigure(0, weight=1)

        # --- Panel 1: Family tree graph export options ---
        graph_panel = ctk.CTkFrame(body, fg_color="transparent")
        graph_panel.grid_columnconfigure(0, weight=1)
        graph_panel.grid_rowconfigure(3, weight=1)

        ctk.CTkLabel(
            graph_panel,
            text=t("Exports the family tree diagram onto a single A0 page."),
            text_color="gray",
            anchor="w",
            justify="left",
            wraplength=540,
        ).grid(row=0, column=0, pady=(0, 10), sticky="ew")

        scope_var = ctk.StringVar(value="current")
        scope_box = ctk.CTkFrame(graph_panel)
        scope_box.grid(row=1, column=0, pady=(0, 10), sticky="ew")
        scope_box.grid_columnconfigure(0, weight=1)

        ctk.CTkRadioButton(
            scope_box,
            text=t("Use current graph view"),
            variable=scope_var,
            value="current",
        ).grid(row=0, column=0, padx=14, pady=(12, 6), sticky="w")
        ctk.CTkRadioButton(
            scope_box,
            text=t("Custom filter for export"),
            variable=scope_var,
            value="custom",
        ).grid(row=1, column=0, padx=14, pady=(4, 12), sticky="w")

        custom_box = ctk.CTkFrame(graph_panel)
        custom_box.grid(row=3, column=0, sticky="nsew")
        custom_box.grid_columnconfigure(0, weight=1)
        custom_box.grid_rowconfigure(3, weight=1)

        custom_siblings_var = ctk.BooleanVar(value=self.graph_show_siblings)
        custom_side_var = ctk.BooleanVar(value=self.graph_show_side_branches)
        toggles_row = ctk.CTkFrame(custom_box, fg_color="transparent")
        toggles_row.grid(row=0, column=0, padx=12, pady=(10, 6), sticky="ew")
        sib_cb = ctk.CTkCheckBox(
            toggles_row, text=t("Include siblings"), variable=custom_siblings_var
        )
        sib_cb.pack(side="left", padx=(0, 18))
        side_cb = ctk.CTkCheckBox(
            toggles_row, text=t("Include side branches"), variable=custom_side_var
        )
        side_cb.pack(side="left")

        lineage_header = ctk.CTkFrame(custom_box, fg_color="transparent")
        lineage_header.grid(row=1, column=0, padx=12, pady=(4, 4), sticky="ew")
        lineage_header.grid_columnconfigure(0, weight=1)
        ctk.CTkLabel(
            lineage_header,
            text=t("Lineages to include"),
            font=ctk.CTkFont(weight="bold"),
            anchor="w",
        ).grid(row=0, column=0, sticky="w")

        lineage_list = ctk.CTkScrollableFrame(custom_box)
        lineage_list.grid(row=3, column=0, padx=12, pady=(0, 12), sticky="nsew")
        lineage_list.grid_columnconfigure(1, weight=1)

        lineage_counts: dict[str, int] = {}
        for person in all_people:
            lkey = person.get("lineage") or "other"
            lineage_counts[lkey] = lineage_counts.get(lkey, 0) + 1

        lineage_vars: dict[str, ctk.BooleanVar] = {}
        lineage_cbs: list[ctk.CTkCheckBox] = []
        for idx, item in enumerate(lineages):
            lkey = item["key"]
            var = ctk.BooleanVar(value=lkey not in self.hidden_lineages)
            lineage_vars[lkey] = var
            swatch = ctk.CTkFrame(
                lineage_list,
                width=16,
                height=16,
                corner_radius=4,
                fg_color=item["color"],
            )
            swatch.grid(row=idx, column=0, padx=(6, 8), pady=5)
            swatch.grid_propagate(False)
            cb = ctk.CTkCheckBox(
                lineage_list,
                text=f"{item['label']} ({lineage_counts.get(lkey, 0)})",
                variable=var,
            )
            cb.grid(row=idx, column=1, padx=(0, 8), pady=5, sticky="w")
            lineage_cbs.append(cb)

        def set_all_lineages(enabled: bool) -> None:
            for var in lineage_vars.values():
                var.set(enabled)

        lin_all_btn = ctk.CTkButton(
            lineage_header,
            text=t("Select all"),
            width=92,
            command=lambda: set_all_lineages(True),
        )
        lin_all_btn.grid(row=0, column=1, padx=(6, 4))
        lin_none_btn = ctk.CTkButton(
            lineage_header,
            text=t("Clear all"),
            width=92,
            fg_color="transparent",
            border_width=1,
            text_color=("gray10", "gray90"),
            command=lambda: set_all_lineages(False),
        )
        lin_none_btn.grid(row=0, column=2, padx=(4, 0))

        def update_graph_scope_state(*_args: Any) -> None:
            state = "normal" if scope_var.get() == "custom" else "disabled"
            for widget in (sib_cb, side_cb, lin_all_btn, lin_none_btn, *lineage_cbs):
                widget.configure(state=state)

        scope_var.trace_add("write", update_graph_scope_state)
        update_graph_scope_state()

        # --- Panel 2: Person profiles (1 person per A4 page, lazy + virtualized) ---
        profiles_panel = ctk.CTkFrame(body, fg_color="transparent")
        profiles_panel.grid_columnconfigure(0, weight=1)
        profiles_panel.grid_rowconfigure(3, weight=1)

        selected_ids: set[str] = {p["id"] for p in ordered_people}
        profiles_built = False

        def ensure_profiles_panel() -> None:
            nonlocal profiles_built
            if profiles_built:
                return
            profiles_built = True

            ctk.CTkLabel(
                profiles_panel,
                text=t(
                    "Exports detailed information and photos for each selected person "
                    "(one person per A4 page)."
                ),
                text_color="gray",
                anchor="w",
                justify="left",
                wraplength=540,
            ).grid(row=0, column=0, pady=(0, 8), sticky="ew")

            search_var = ctk.StringVar(value="")
            search_entry = ctk.CTkEntry(
                profiles_panel,
                textvariable=search_var,
                placeholder_text=t("Search person…"),
            )
            search_entry.grid(row=1, column=0, pady=(0, 8), sticky="ew")

            prof_toolbar = ctk.CTkFrame(profiles_panel, fg_color="transparent")
            prof_toolbar.grid(row=2, column=0, pady=(0, 6), sticky="ew")
            prof_toolbar.grid_columnconfigure(3, weight=1)

            selected_count_label = ctk.CTkLabel(
                prof_toolbar, text="", text_color="gray", anchor="e"
            )
            selected_count_label.grid(row=0, column=3, sticky="e")

            list_container = ctk.CTkFrame(profiles_panel, corner_radius=8)
            list_container.grid(row=3, column=0, sticky="nsew")
            list_container.grid_columnconfigure(0, weight=1)
            list_container.grid_rowconfigure(0, weight=1)

            dark = ctk.get_appearance_mode().lower() == "dark"
            bg_color = "#2b2b2b" if dark else "#f2f2f2"
            hover_color = "#363b42" if dark else "#e3e8ee"
            text_color = "#dce4ee" if dark else "#1c242b"
            box_border = "#8b949e" if dark else "#6b7280"
            box_fill = "#1f6aa5"
            check_color = "#ffffff"

            dscale = self._effective_display_scale()
            row_h = max(28, round(32 * dscale))
            font_family = self._canvas_font_family()
            font_size = max(10, round(11.5 * dscale))
            row_font = (font_family, font_size)

            lineage_color_map = self._lineage_colors()
            # Precompute lightweight row metadata once (no per-person Tk widgets).
            all_entries: list[tuple[str, str, str, str]] = []
            for person in ordered_people:
                pid = person["id"]
                lcolor = lineage_color_map.get(
                    person.get("lineage") or "other", "#7c7265"
                )
                years = " – ".join(
                    v for v in (person.get("birth"), person.get("death")) if v
                )
                caption = self._list_display_name(person) + (
                    f"  ·  {years}" if years else ""
                )
                searchable = " ".join(
                    str(person.get(f) or "")
                    for f in ("firstName", "lastName", "maidenName", "birth", "death")
                ).casefold()
                all_entries.append((pid, caption, lcolor, searchable))

            filtered_entries: list[tuple[str, str, str, str]] = list(all_entries)
            hovered_index: int | None = None

            people_canvas = tk.Canvas(
                list_container,
                bg=bg_color,
                highlightthickness=0,
                bd=0,
                yscrollincrement=1,
            )
            people_canvas.grid(row=0, column=0, padx=(6, 0), pady=6, sticky="nsew")

            last_scrollregion: tuple[int, int] | None = None
            redrawing_list = False

            def redraw_people_list() -> None:
                nonlocal last_scrollregion, redrawing_list
                if redrawing_list or not people_canvas.winfo_exists():
                    return
                redrawing_list = True
                try:
                    width = max(120, people_canvas.winfo_width())
                    height = max(1, people_canvas.winfo_height())
                    total_h = max(height, len(filtered_entries) * row_h)
                    region = (width, total_h)
                    if region != last_scrollregion:
                        last_scrollregion = region
                        people_canvas.configure(scrollregion=(0, 0, width, total_h))
                    top_y = people_canvas.canvasy(0)
                    start_idx, end_idx = _virtual_list_visible_range(
                        top_y, height, row_h, len(filtered_entries)
                    )
                    people_canvas.delete("all")
                    dot_r = max(4, round(5 * dscale))
                    dot_cx = max(12, round(14 * dscale))
                    cb_size = max(15, round(18 * dscale))
                    cb_x0 = dot_cx + dot_r + max(10, round(12 * dscale))
                    cb_x1 = cb_x0 + cb_size
                    text_x = cb_x1 + max(9, round(11 * dscale))
                    for idx in range(start_idx, end_idx):
                        pid, caption, lcolor, _searchable = filtered_entries[idx]
                        y0 = idx * row_h
                        ym = y0 + row_h / 2.0
                        if idx == hovered_index:
                            people_canvas.create_rectangle(
                                0,
                                y0,
                                width,
                                y0 + row_h,
                                fill=hover_color,
                                outline="",
                            )
                        people_canvas.create_oval(
                            dot_cx - dot_r,
                            ym - dot_r,
                            dot_cx + dot_r,
                            ym + dot_r,
                            fill=lcolor,
                            outline="",
                        )
                        cb_y0 = ym - cb_size / 2.0
                        cb_y1 = ym + cb_size / 2.0
                        checked = pid in selected_ids
                        people_canvas.create_rectangle(
                            cb_x0,
                            cb_y0,
                            cb_x1,
                            cb_y1,
                            fill=box_fill if checked else "",
                            outline=box_fill if checked else box_border,
                            width=max(1.5, 1.8 * dscale),
                        )
                        if checked:
                            people_canvas.create_line(
                                cb_x0 + cb_size * 0.22,
                                ym + cb_size * 0.02,
                                cb_x0 + cb_size * 0.44,
                                cb_y1 - cb_size * 0.24,
                                cb_x1 - cb_size * 0.20,
                                cb_y0 + cb_size * 0.24,
                                fill=check_color,
                                width=max(1.8, 2.2 * dscale),
                                capstyle=tk.ROUND,
                                joinstyle=tk.ROUND,
                            )
                        people_canvas.create_text(
                            text_x,
                            ym,
                            text=caption,
                            anchor="w",
                            fill=text_color,
                            font=row_font,
                        )
                finally:
                    redrawing_list = False

            def on_scrollbar(*args: Any) -> None:
                people_canvas.yview(*args)
                redraw_people_list()

            people_scrollbar = ctk.CTkScrollbar(
                list_container, command=on_scrollbar
            )
            people_scrollbar.grid(row=0, column=1, padx=(2, 4), pady=6, sticky="ns")

            def on_yscroll(first: str, last: str) -> None:
                people_scrollbar.set(first, last)
                redraw_people_list()

            people_canvas.configure(yscrollcommand=on_yscroll)

            def refresh_selected_count() -> None:
                selected_count_label.configure(
                    text=t(
                        "Selected: {selected} / {total}",
                        selected=len(selected_ids),
                        total=len(ordered_people),
                    )
                )

            def on_click(event: tk.Event) -> None:
                cy = people_canvas.canvasy(event.y)
                idx = int(cy // row_h)
                if 0 <= idx < len(filtered_entries):
                    pid = filtered_entries[idx][0]
                    if pid in selected_ids:
                        selected_ids.remove(pid)
                    else:
                        selected_ids.add(pid)
                    refresh_selected_count()
                    redraw_people_list()

            def on_motion(event: tk.Event) -> None:
                nonlocal hovered_index
                cy = people_canvas.canvasy(event.y)
                idx = int(cy // row_h)
                new_hover = idx if 0 <= idx < len(filtered_entries) else None
                if new_hover != hovered_index:
                    hovered_index = new_hover
                    redraw_people_list()

            def on_leave(_event: tk.Event) -> None:
                nonlocal hovered_index
                if hovered_index is not None:
                    hovered_index = None
                    redraw_people_list()

            def on_wheel(event: tk.Event) -> str:
                pixels_y = _scroll_pixels_from_wheel(
                    getattr(event, "delta", 0),
                    getattr(event, "num", 0),
                    sys.platform,
                )
                if pixels_y and people_canvas.yview() != (0.0, 1.0):
                    people_canvas.yview_scroll(pixels_y, "units")
                    redraw_people_list()
                return "break"

            def on_touchpad(event: tk.Event) -> str:
                _dx, dy = _decode_touchpad_scroll(getattr(event, "delta", 0))
                if dy and people_canvas.yview() != (0.0, 1.0):
                    people_canvas.yview_scroll(-dy, "units")
                    redraw_people_list()
                return "break"

            people_canvas.bind("<Button-1>", on_click)
            people_canvas.bind("<Motion>", on_motion)
            people_canvas.bind("<Leave>", on_leave)
            people_canvas.bind("<Configure>", lambda _e: redraw_people_list())
            people_canvas.bind("<MouseWheel>", on_wheel)
            people_canvas.bind("<Button-4>", on_wheel)
            people_canvas.bind("<Button-5>", on_wheel)
            try:
                people_canvas.bind("<TouchpadScroll>", on_touchpad)
            except tk.TclError:
                pass

            def filter_person_rows(*_args: Any) -> None:
                nonlocal filtered_entries, hovered_index
                query = search_var.get().strip().casefold()
                if not query:
                    filtered_entries = list(all_entries)
                else:
                    filtered_entries = [
                        entry for entry in all_entries if query in entry[3]
                    ]
                hovered_index = None
                people_canvas.yview_moveto(0.0)
                redraw_people_list()

            search_var.trace_add("write", filter_person_rows)

            def set_people_selection(
                predicate: Callable[[dict[str, Any]], bool]
            ) -> None:
                selected_ids.clear()
                selected_ids.update(
                    p["id"] for p in ordered_people if predicate(p)
                )
                refresh_selected_count()
                redraw_people_list()

            ctk.CTkButton(
                prof_toolbar,
                text=t("Select all"),
                width=96,
                command=lambda: set_people_selection(lambda _p: True),
            ).grid(row=0, column=0, padx=(0, 6))
            ctk.CTkButton(
                prof_toolbar,
                text=t("Clear all"),
                width=96,
                fg_color="transparent",
                border_width=1,
                text_color=("gray10", "gray90"),
                command=lambda: set_people_selection(lambda _p: False),
            ).grid(row=0, column=1, padx=(0, 6))
            ctk.CTkButton(
                prof_toolbar,
                text=t("Visible in graph"),
                width=128,
                fg_color="transparent",
                border_width=1,
                text_color=("gray10", "gray90"),
                command=lambda: set_people_selection(
                    lambda p: p["id"] in self.graph_positions
                ),
            ).grid(row=0, column=2, padx=(0, 6))
            refresh_selected_count()
            window.after_idle(redraw_people_list)

        def switch_mode(label: str) -> None:
            if label == mode_graph_label:
                profiles_panel.grid_forget()
                graph_panel.grid(row=0, column=0, sticky="nsew")
            else:
                ensure_profiles_panel()
                graph_panel.grid_forget()
                profiles_panel.grid(row=0, column=0, sticky="nsew")

        mode_selector.configure(command=switch_mode)
        switch_mode(mode_graph_label)

        def start_export() -> None:
            mode = mode_selector.get()
            title = self.store.title
            base_name = _safe_filename(title, "family-tree")
            lineage_colors = self._lineage_colors()

            if mode == mode_graph_label:
                if scope_var.get() == "current":
                    exp_people, exp_families = filter_graph_for_export(
                        all_people,
                        all_families,
                        self.store.root_id,
                        max_depth=self.graph_depth,
                        show_siblings=self.graph_show_siblings,
                        show_side_branches=self.graph_show_side_branches,
                        hidden_lineages=set(self.hidden_lineages),
                        collapsed_ancestors=set(self.collapsed_ancestors),
                        expanded_ancestors=set(self.expanded_ancestors),
                        collapsed_descendants=set(self.collapsed_descendants),
                        expanded_descendants=set(self.expanded_descendants),
                        collapsed_siblings=set(self.collapsed_siblings),
                        expanded_siblings=set(self.expanded_siblings),
                    )
                else:
                    hidden = {
                        k for k, var in lineage_vars.items() if not var.get()
                    }
                    exp_people, exp_families = filter_graph_for_export(
                        all_people,
                        all_families,
                        self.store.root_id,
                        max_depth=None,
                        show_siblings=custom_siblings_var.get(),
                        show_side_branches=custom_side_var.get(),
                        hidden_lineages=hidden,
                    )
                if not exp_people:
                    messagebox.showwarning(
                        t("PDF export failed"),
                        t("No people match the selected export filter."),
                        parent=window,
                    )
                    return

                path = filedialog.asksaveasfilename(
                    title=t("Export graph to PDF"),
                    defaultextension=".pdf",
                    initialfile=f"{base_name}.pdf",
                    filetypes=[("PDF", "*.pdf")],
                    parent=window,
                )
                if not path:
                    return
                root_id = self.store.root_id
                window.destroy()

                def work_graph() -> None:
                    export_graph_pdf(
                        path,
                        title,
                        exp_people,
                        root_id,
                        exp_families,
                        lineage_colors=lineage_colors,
                    )

                def done_graph(_result: None) -> None:
                    messagebox.showinfo(
                        t("Export complete"),
                        t("The graph was saved to PDF."),
                        parent=self,
                    )

                def failed(error: BaseException) -> None:
                    if not isinstance(error, (OSError, RuntimeError, ValueError)):
                        raise error
                    messagebox.showerror(t("PDF export failed"), str(error), parent=self)

                self._run_in_background(
                    t("Exporting graph to PDF…"), work_graph, done_graph, failed
                )
                return

            # Person profiles export (1 person per A4 page).
            chosen_people = [
                p for p in ordered_people if p["id"] in selected_ids
            ]
            if not chosen_people:
                messagebox.showwarning(
                    t("PDF export failed"),
                    t("Select at least one person to export."),
                    parent=window,
                )
                return

            path = filedialog.asksaveasfilename(
                title=t("Export to PDF"),
                defaultextension=".pdf",
                initialfile=f"{base_name}-profiles.pdf",
                filetypes=[("PDF", "*.pdf")],
                parent=window,
            )
            if not path:
                return

            # Gather photos & events on the main thread (SQLite connection lives here).
            lineage_labels = {item["key"]: item["label"] for item in lineages}
            photo_blob_cache: dict[str, dict[str, Any] | None] = {}
            photos_by_person: dict[str, list[dict[str, Any]]] = {}
            events_by_person: dict[str, list[dict[str, Any]]] = {}
            for person in chosen_people:
                pid = person["id"]
                events_by_person[pid] = self.store.list_events(person_id=pid)
                person_photos: list[dict[str, Any]] = []
                for meta in self.store.list_person_photos(pid):
                    ph_id = meta["id"]
                    if ph_id not in photo_blob_cache:
                        photo_blob_cache[ph_id] = self.store.get_photo(ph_id)
                    full_photo = photo_blob_cache[ph_id]
                    if full_photo is not None:
                        person_photos.append(
                            {**meta, "imageData": full_photo["imageData"]}
                        )
                photos_by_person[pid] = person_photos

            window.destroy()

            def work_profiles() -> None:
                export_people_profiles_pdf(
                    path,
                    title,
                    chosen_people,
                    all_people,
                    all_families,
                    lineage_labels=lineage_labels,
                    lineage_colors=lineage_colors,
                    photos_by_person=photos_by_person,
                    events_by_person=events_by_person,
                )

            def done_profiles(_result: None) -> None:
                messagebox.showinfo(
                    t("Export complete"),
                    t("Person profiles were saved to PDF."),
                    parent=self,
                )

            def failed_profiles(error: BaseException) -> None:
                if not isinstance(error, (OSError, RuntimeError, ValueError)):
                    raise error
                messagebox.showerror(t("PDF export failed"), str(error), parent=self)

            self._run_in_background(
                t("Exporting person profiles to PDF…"),
                work_profiles,
                done_profiles,
                failed_profiles,
            )

        footer = ctk.CTkFrame(window, fg_color="transparent")
        footer.grid(row=3, column=0, padx=20, pady=(4, 16), sticky="ew")
        footer.grid_columnconfigure(0, weight=1)
        ctk.CTkButton(
            footer,
            text=t("Cancel"),
            width=100,
            fg_color="transparent",
            border_width=1,
            text_color=("gray10", "gray90"),
            command=window.destroy,
        ).grid(row=0, column=1, padx=(0, 8))
        ctk.CTkButton(
            footer,
            text=t("Export PDF…"),
            width=140,
            command=start_export,
        ).grid(row=0, column=2)
        window.bind("<Escape>", lambda _event: window.destroy())

    def _import_json(self) -> None:
        path = filedialog.askopenfilename(
            title=t("Import family tree"),
            filetypes=[("JSON", "*.json"), (t("All files"), "*.*")],
        )
        if not path:
            return
        if self.store.count() and not messagebox.askyesno(
            t("Replace current family tree"),
            t("Importing will replace all current data in the application. Continue?"),
            parent=self,
        ):
            return
        try:
            with open(path, encoding="utf-8") as file:
                backup = json.load(file)
            self.store.import_backup(backup)
        except (OSError, json.JSONDecodeError, ValueError, sqlite3.Error) as error:
            messagebox.showerror(t("Import failed"), str(error), parent=self)
            return
        self.title_entry.delete(0, "end")
        self.title_entry.insert(0, self.store.title)
        self._update_window_title()
        self.selected_id = None
        self.hidden_lineages.clear()
        self._update_lineage_filter_button()
        self._reset_branch_overrides()
        self._sync_parent_choices()
        self._refresh_people()
        self._select_initial_person()
        self._draw_graph()
        messagebox.showinfo(
            t("Import complete"),
            t("The family tree was imported successfully."),
            parent=self,
        )
