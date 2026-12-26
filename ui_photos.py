"""Person photo strip, photo viewer, photo manager, and face-crop editor dialogs."""

from __future__ import annotations

from io import BytesIO
from math import ceil
from pathlib import Path
import sqlite3
import tkinter as tk
from tkinter import filedialog, messagebox
from typing import Any

import customtkinter as ctk

from i18n import t
from ui_graph_helpers import _graph_font_sizes
from ui_platform import _prepare_dialog_window
from ui_widgets import PersonPicker, _no_person_label


class PhotoDialogsMixin:
    def _refresh_person_photos(self, person_id: str) -> None:
        container = self.person_photos_container
        if container is None or not container.winfo_exists():
            return
        for widget in container.winfo_children():
            widget.destroy()
        self.person_photo_images.clear()
        photos = self.store.list_person_photos(person_id)
        if not photos:
            ctk.CTkLabel(
                container, text=t("No photos are assigned to this person yet.")
            ).grid(row=0, column=0, padx=8, pady=12)
            return

        from PIL import Image, UnidentifiedImageError

        for index, photo_info in enumerate(photos):
            card = ctk.CTkFrame(container, width=154)
            card.grid(row=0, column=index, padx=4, pady=4, sticky="ns")
            card.grid_columnconfigure(0, weight=1)
            title = photo_info["title"] or photo_info["filename"]
            if photo_info["year"]:
                title = f"{title}\n{photo_info['year']}"
            photo = self.store.get_photo(photo_info["id"])
            preview: ctk.CTkImage | None = None
            if photo is not None:
                try:
                    with Image.open(BytesIO(photo["imageData"])) as source:
                        original = source.convert("RGB")
                    width, height = original.size
                    left = int(photo_info["x1"] * width)
                    top = int(photo_info["y1"] * height)
                    crop = original.crop(
                        (
                            left,
                            top,
                            min(width, max(left + 1, ceil(photo_info["x2"] * width))),
                            min(height, max(top + 1, ceil(photo_info["y2"] * height))),
                        )
                    )
                    crop.thumbnail((136, 94), Image.Resampling.LANCZOS)
                    preview = ctk.CTkImage(
                        light_image=crop,
                        dark_image=crop,
                        size=crop.size,
                    )
                    self.person_photo_images.append(preview)
                except (OSError, UnidentifiedImageError, ValueError):
                    preview = None
            if preview is None:
                preview_button = ctk.CTkButton(
                    card,
                    text=t("Cannot load preview"),
                    width=136,
                    height=94,
                    command=lambda photo_id=photo_info["id"], pid=person_id: self._show_person_photo(
                        photo_id, pid
                    ),
                )
            else:
                preview_button = ctk.CTkButton(
                    card,
                    text="",
                    image=preview,
                    width=136,
                    height=94,
                    command=lambda photo_id=photo_info["id"], pid=person_id: self._show_person_photo(
                        photo_id, pid
                    ),
                )
            preview_button.grid(row=0, column=0, padx=5, pady=(5, 2))
            ctk.CTkLabel(
                card,
                text=title,
                wraplength=136,
                justify="center",
                height=34,
            ).grid(row=1, column=0, padx=4, pady=(0, 5), sticky="ew")
            photo_actions = ctk.CTkFrame(card, fg_color="transparent")
            photo_actions.grid(row=2, column=0, padx=5, pady=(0, 5), sticky="ew")
            photo_actions.grid_columnconfigure(0, weight=1)
            photo_actions.grid_columnconfigure(1, weight=1)
            crop_btn = ctk.CTkButton(
                photo_actions,
                text="",
                image=self._ui_icons["crop_white"],
                height=26,
                command=lambda photo_id=photo_info["id"], pid=person_id: self._edit_person_photo(
                    photo_id, pid
                ),
            )
            crop_btn.grid(row=0, column=0, padx=(0, 3), sticky="ew")
            self._attach_button_tooltip(crop_btn, lambda: t("Edit crop"))
            remove_btn = ctk.CTkButton(
                photo_actions,
                text="",
                image=self._ui_icons["trash_white"],
                height=26,
                fg_color="#a64242",
                hover_color="#873737",
                command=lambda photo_id=photo_info["id"], pid=person_id: self._remove_person_photo(
                    photo_id, pid
                ),
            )
            remove_btn.grid(row=0, column=1, padx=(3, 0), sticky="ew")
            self._attach_button_tooltip(remove_btn, lambda: t("Remove"))

    def _remove_person_photo(self, photo_id: str, person_id: str) -> None:
        if self.store is None:
            return
        if not messagebox.askyesno(
            t("Remove photo"),
            t(
                "Remove this photo from the person? The photo itself will remain "
                "in the family tree gallery."
            ),
            parent=self,
        ):
            return
        self.store.remove_photo_person(photo_id, person_id)
        self._refresh_person_photos_if_selected(person_id)
        self._draw_graph(preserve_view=True)

    def _edit_person_photo(self, photo_id: str, person_id: str) -> None:
        self._open_photo_editor(
            photo_id,
            on_change=lambda: (
                self._refresh_person_photos_if_selected(person_id),
                self._draw_graph(preserve_view=True),
            ),
            person_id=person_id,
        )

    def _open_selected_person_photo_picker(self) -> None:
        if self.selected_id:
            self._open_person_photo_picker(self.selected_id)

    def _refresh_person_photos_if_selected(self, person_id: str) -> None:
        if self.selected_id == person_id:
            self._refresh_person_photos(person_id)

    def _show_person_photo(self, photo_id: str, person_id: str) -> None:
        from PIL import Image, ImageTk, UnidentifiedImageError

        photo = self.store.get_photo(photo_id)
        person = self.store.get_person(person_id)
        if photo is None or person is None:
            messagebox.showerror(
                t("Cannot display photo"),
                t("The photo or person is no longer in the database."),
                parent=self,
            )
            return
        annotation = next(
            (item for item in photo["people"] if item["personId"] == person_id), None
        )
        if annotation is None:
            messagebox.showerror(
                t("Cannot display photo"),
                t("No crop region is saved for this person on this photo."),
                parent=self,
            )
            return
        try:
            with Image.open(BytesIO(photo["imageData"])) as source:
                original = source.convert("RGB")
        except (OSError, UnidentifiedImageError) as error:
            messagebox.showerror(t("Cannot display photo"), str(error), parent=self)
            return

        screen_width = max(500, self.winfo_screenwidth() - 100)
        screen_height = max(400, self.winfo_screenheight() - 180)
        scale = min(1.0, 1100 / original.width, 760 / original.height)
        scale = min(scale, screen_width / original.width, screen_height / original.height)
        image_width = max(1, int(original.width * scale))
        image_height = max(1, int(original.height * scale))
        rendered = original.resize(
            (image_width, image_height), Image.Resampling.LANCZOS
        )
        window = ctk.CTkToplevel(self)
        window.title(photo["title"] or photo["filename"])
        window.geometry(f"{image_width + 32}x{image_height + 100}")
        window.minsize(420, 300)
        _prepare_dialog_window(window, self)
        window.grid_columnconfigure(0, weight=1)
        ctk.CTkLabel(
            window,
            text=f"{self._display_name(person)} — {photo['title'] or photo['filename']}",
            font=ctk.CTkFont(size=16, weight="bold"),
            wraplength=image_width,
        ).grid(row=0, column=0, padx=14, pady=(12, 6), sticky="ew")
        canvas = tk.Canvas(
            window,
            width=image_width,
            height=image_height,
            highlightthickness=0,
            background="#1c1e22" if ctk.get_appearance_mode() == "Dark" else "#e8e8e8",
        )
        canvas.grid(row=1, column=0, padx=12, pady=4)
        image_reference = ImageTk.PhotoImage(rendered)
        canvas.create_image(0, 0, anchor="nw", image=image_reference)
        canvas.image = image_reference
        x1 = annotation["x1"] * image_width
        y1 = annotation["y1"] * image_height
        x2 = annotation["x2"] * image_width
        y2 = annotation["y2"] * image_height
        canvas.create_rectangle(x1, y1, x2, y2, outline="#ffb74d", width=3)
        photo_font_px = _graph_font_sizes(1.0, self._effective_display_scale())["photo_label"]
        canvas.create_text(
            x1 + 5,
            y1 + 5,
            text=self._display_name(person),
            anchor="nw",
            fill="#ffb74d",
            font=self._canvas_font(photo_font_px, "bold"),
        )
        ctk.CTkButton(window, text=t("Close"), command=window.destroy).grid(
            row=2, column=0, padx=14, pady=(4, 12), sticky="e"
        )
        window.bind("<Escape>", lambda _event: window.destroy())

    def _open_photo_manager(self) -> None:
        if self.photo_manager_window and self.photo_manager_window.winfo_exists():
            self.photo_manager_window.focus()
            return
        window = ctk.CTkToplevel(self)
        self.photo_manager_window = window
        window.title(t("Photos"))
        window.geometry("760x620")
        _prepare_dialog_window(window, self)
        window.grid_columnconfigure(0, weight=1)
        window.grid_rowconfigure(1, weight=1)
        window.protocol("WM_DELETE_WINDOW", window.destroy)
        ctk.CTkLabel(
            window, text=t("Photos in family tree"), font=ctk.CTkFont(size=22, weight="bold")
        ).grid(row=0, column=0, padx=20, pady=(18, 8), sticky="w")
        photo_list = ctk.CTkScrollableFrame(window)
        photo_list.grid(row=1, column=0, padx=16, pady=8, sticky="nsew")
        photo_list.grid_columnconfigure(0, weight=1)
        ctk.CTkButton(
            window, text=t("Add photo…"), command=lambda: self._upload_photo(photo_list)
        ).grid(row=2, column=0, padx=18, pady=(8, 18), sticky="ew")
        self._refresh_photo_manager(photo_list)

    def _refresh_photo_manager(self, photo_list: ctk.CTkScrollableFrame) -> None:
        for child in photo_list.winfo_children():
            child.destroy()
        photos = self.store.list_photos()
        if not photos:
            ctk.CTkLabel(photo_list, text=t("There are no photos yet.")).grid(
                row=0, column=0, padx=12, pady=20, sticky="w"
            )
            return
        for index, photo in enumerate(photos):
            card = ctk.CTkFrame(photo_list)
            card.grid(row=index, column=0, padx=5, pady=5, sticky="ew")
            card.grid_columnconfigure(0, weight=1)
            title = photo["title"] or photo["filename"]
            detail = photo["filename"] + t(
                " · tagged people: {count}", count=len(photo["people"])
            )
            if photo["year"]:
                detail = f"{photo['year']} · {detail}"
            ctk.CTkLabel(
                card, text=title, font=ctk.CTkFont(size=15, weight="bold"), anchor="w"
            ).grid(row=0, column=0, padx=12, pady=(8, 0), sticky="ew")
            ctk.CTkLabel(card, text=detail, text_color="gray", anchor="w").grid(
                row=1, column=0, padx=12, pady=(0, 8), sticky="ew"
            )
            ctk.CTkButton(
                card,
                text=t("Tag people"),
                width=120,
                command=lambda photo_id=photo["id"]: self._open_photo_editor(
                    photo_id, lambda: self._refresh_photo_manager_if_open(photo_list)
                ),
            ).grid(row=0, column=1, rowspan=2, padx=6, pady=8)
            ctk.CTkButton(
                card,
                text=t("Delete"),
                width=76,
                fg_color="#a64242",
                hover_color="#873737",
                command=lambda photo_id=photo["id"]: self._delete_photo(
                    photo_id, photo_list
                ),
            ).grid(row=0, column=2, rowspan=2, padx=(0, 8), pady=8)

    def _open_person_photo_picker(self, person_id: str) -> None:
        if (
            self.person_photo_picker_window
            and self.person_photo_picker_window.winfo_exists()
        ):
            self.person_photo_picker_window.focus()
            return
        from PIL import Image, UnidentifiedImageError

        person = self.store.get_person(person_id)
        if person is None:
            return
        photos = self.store.list_photos()
        window = ctk.CTkToplevel(self)
        self.person_photo_picker_window = window
        window.title(t("Assign photo — {name}", name=self._display_name(person)))
        window.geometry("760x580")
        window.minsize(580, 420)
        _prepare_dialog_window(window, self, modal=True)
        window.grid_columnconfigure(0, weight=1)
        window.grid_rowconfigure(1, weight=1)
        ctk.CTkLabel(
            window,
            text=t("Choose a photo. You can then draw a box around the person in the editor."),
            anchor="w",
            justify="left",
        ).grid(row=0, column=0, padx=18, pady=(16, 8), sticky="ew")
        photo_grid = ctk.CTkScrollableFrame(window)
        photo_grid.grid(row=1, column=0, padx=14, pady=6, sticky="nsew")
        for column in range(3):
            photo_grid.grid_columnconfigure(column, weight=1)
        image_references: list[ctk.CTkImage] = []
        window._photo_image_references = image_references

        def finish_with_photo(photo_id: str) -> None:
            window.destroy()
            self._edit_person_photo(photo_id, person_id)

        def choose_photo(photo_info: dict[str, Any]) -> None:
            already_marked = any(
                item["personId"] == person_id for item in photo_info["people"]
            )
            if already_marked:
                window.destroy()
                self._show_person_photo(photo_info["id"], person_id)
            else:
                finish_with_photo(photo_info["id"])

        if not photos:
            ctk.CTkLabel(
                photo_grid, text=t("No photos have been imported yet.")
            ).grid(row=0, column=0, padx=12, pady=18, sticky="w")
        for index, photo_info in enumerate(photos):
            row, column = divmod(index, 3)
            card = ctk.CTkFrame(photo_grid)
            card.grid(row=row, column=column, padx=5, pady=5, sticky="nsew")
            card.grid_columnconfigure(0, weight=1)
            photo = self.store.get_photo(photo_info["id"])
            preview: ctk.CTkImage | None = None
            if photo is not None:
                try:
                    with Image.open(BytesIO(photo["imageData"])) as source:
                        thumbnail = source.convert("RGB")
                    thumbnail.thumbnail((150, 100), Image.Resampling.LANCZOS)
                    preview = ctk.CTkImage(
                        light_image=thumbnail,
                        dark_image=thumbnail,
                        size=thumbnail.size,
                    )
                    image_references.append(preview)
                except (OSError, UnidentifiedImageError, ValueError):
                    preview = None
            title = photo_info["title"] or photo_info["filename"]
            if photo_info["year"]:
                title = f"{title}\n{photo_info['year']}"
            already_marked = any(
                item["personId"] == person_id for item in photo_info["people"]
            )
            ctk.CTkButton(
                card,
                text="" if preview is not None else t("Cannot load preview"),
                image=preview,
                compound="top",
                width=174,
                height=110,
                command=lambda item=photo_info: choose_photo(item),
            ).grid(row=0, column=0, padx=8, pady=(8, 2), sticky="ew")
            ctk.CTkLabel(
                card, text=title, wraplength=160, justify="center", height=38
            ).grid(row=1, column=0, padx=6, pady=2, sticky="ew")
            ctk.CTkLabel(
                card,
                text=t("Already assigned — click to enlarge")
                if already_marked
                else t("Click preview to assign"),
                text_color="gray",
                wraplength=160,
                justify="center",
            ).grid(row=2, column=0, padx=6, pady=(0, 7), sticky="ew")

        actions = ctk.CTkFrame(window, fg_color="transparent")
        actions.grid(row=2, column=0, padx=16, pady=(6, 14), sticky="ew")
        actions.grid_columnconfigure(0, weight=1)
        ctk.CTkButton(
            actions,
            text=t("Upload new photo…"),
            command=lambda: upload_for_person(),
        ).grid(row=0, column=0, padx=(0, 8), sticky="ew")
        ctk.CTkButton(
            actions,
            text=t("Close"),
            fg_color="transparent",
            border_width=1,
            text_color=("gray10", "gray90"),
            command=window.destroy,
        ).grid(row=0, column=1)

        def upload_for_person() -> None:
            photo_id = self._import_photo(window)
            if photo_id:
                finish_with_photo(photo_id)

    def _import_photo(self, parent: tk.Misc) -> str | None:
        path = filedialog.askopenfilename(
            title=t("Select photo"),
            parent=parent,
            filetypes=[
                (t("Photos"), "*.png *.jpg *.jpeg *.bmp *.gif *.webp *.tif *.tiff"),
                (t("All files"), "*.*"),
            ],
        )
        if not path:
            return None
        try:
            from PIL import Image, UnidentifiedImageError

            image_data = Path(path).read_bytes()
            with Image.open(BytesIO(image_data)) as image:
                image_format = image.format
                image.verify()
            mime_type = Image.MIME.get(image_format or "")
            if not mime_type:
                raise ValueError(t("This image format is not supported."))
            return self.store.add_photo(
                Path(path).name, image_data, mime_type, title=Path(path).stem
            )
        except (OSError, UnidentifiedImageError, ValueError, sqlite3.Error) as error:
            messagebox.showerror(
                t("Could not add photo"), str(error), parent=parent
            )
            return None

    def _upload_photo(self, photo_list: ctk.CTkScrollableFrame) -> None:
        parent = self.photo_manager_window or self
        photo_id = self._import_photo(parent)
        if not photo_id:
            return
        self._refresh_photo_manager(photo_list)
        self._open_photo_editor(
            photo_id, lambda: self._refresh_photo_manager_if_open(photo_list)
        )

    def _refresh_photo_manager_if_open(
        self, photo_list: ctk.CTkScrollableFrame
    ) -> None:
        if (
            self.photo_manager_window
            and self.photo_manager_window.winfo_exists()
            and photo_list.winfo_exists()
        ):
            self._refresh_photo_manager(photo_list)

    def _delete_photo(self, photo_id: str, photo_list: ctk.CTkScrollableFrame) -> None:
        if not messagebox.askyesno(
            t("Delete photo"),
            t("The photo and all its person tags will be deleted."),
            parent=self.photo_manager_window,
        ):
            return
        self.store.delete_photo(photo_id)
        self._refresh_photo_manager(photo_list)

    def _open_photo_editor(
        self,
        photo_id: str,
        on_change: Callable[[], None] | None = None,
        person_id: str | None = None,
    ) -> None:
        from PIL import Image, ImageTk, UnidentifiedImageError

        photo = self.store.get_photo(photo_id)
        if photo is None:
            return
        try:
            with Image.open(BytesIO(photo["imageData"])) as source:
                original = source.convert("RGB")
        except (OSError, UnidentifiedImageError) as error:
            messagebox.showerror(t("Cannot open photo"), str(error), parent=self)
            return

        window = ctk.CTkToplevel(self)
        window.title(
            t("Tag people — {filename}", filename=photo["title"] or photo["filename"])
        )
        window.geometry("1120x760")
        window.minsize(850, 560)
        _prepare_dialog_window(window, self)
        window.grid_columnconfigure(0, weight=1)
        window.grid_rowconfigure(0, weight=1)
        canvas = tk.Canvas(
            window,
            background="#1c1e22" if ctk.get_appearance_mode() == "Dark" else "#e8e8e8",
            highlightthickness=0,
        )
        canvas.grid(row=0, column=0, padx=(12, 6), pady=12, sticky="nsew")
        controls = ctk.CTkFrame(window, width=300)
        controls.grid(row=0, column=1, padx=(6, 12), pady=12, sticky="nsew")
        controls.grid_columnconfigure(0, weight=1)
        ctk.CTkLabel(
            controls, text=t("Tagging people"), font=ctk.CTkFont(size=18, weight="bold")
        ).grid(row=0, column=0, padx=14, pady=(14, 4), sticky="w")
        ctk.CTkLabel(
            controls,
            text=t(
                "Select a person and drag on the photo to outline their face. "
                "The box is saved automatically."
            ),
            wraplength=260,
            justify="left",
        ).grid(row=1, column=0, padx=14, pady=(0, 12), sticky="w")

        people = self.store.list_people()
        person_picker = PersonPicker(
            controls,
            self,
            people,
            selected_id=(
                person_id
                if person_id in {person["id"] for person in people}
                else (people[0]["id"] if people else None)
            ),
            allow_empty=False,
            title=t("Select person on photo"),
        )
        person_picker.grid(row=2, column=0, padx=14, pady=(0, 12), sticky="ew")
        ctk.CTkLabel(
            controls, text=t("Tagged people"), font=ctk.CTkFont(size=15, weight="bold")
        ).grid(row=3, column=0, padx=14, pady=(8, 4), sticky="w")
        tags_frame = ctk.CTkScrollableFrame(controls, height=300)
        tags_frame.grid(row=4, column=0, padx=8, pady=(0, 12), sticky="nsew")
        controls.grid_rowconfigure(4, weight=1)

        image_bounds: list[tuple[float, float, float, float] | None] = [None]
        image_ref: list[Any] = [None]
        drag_start: list[tuple[float, float] | None] = [None]
        draft_rect: list[int | None] = [None]
        annotations: list[dict[str, Any]] = list(photo["people"])
        people_by_id = {person["id"]: self._list_display_name(person) for person in people}

        def redraw_tags() -> None:
            for item in tags_frame.winfo_children():
                item.destroy()
            if not annotations:
                ctk.CTkLabel(tags_frame, text=t("Nobody is tagged yet.")).grid(
                    row=0, column=0, padx=8, pady=8, sticky="w"
                )
                return
            for index, item in enumerate(annotations):
                color = (
                    "#ff5252",
                    "#42a5f5",
                    "#66bb6a",
                    "#ffca28",
                    "#ab47bc",
                    "#26c6da",
                )[index % 6]
                tag_row = ctk.CTkFrame(tags_frame)
                tag_row.grid(row=index, column=0, padx=4, pady=3, sticky="ew")
                tag_row.grid_columnconfigure(0, weight=1)
                name = people_by_id.get(item["personId"], t("Unknown person"))
                ctk.CTkLabel(tag_row, text=f"■  {name}", text_color=color, anchor="w").grid(
                    row=0, column=0, padx=8, pady=6, sticky="ew"
                )
                ctk.CTkButton(
                    tag_row,
                    text="×",
                    width=30,
                    command=lambda person_id=item["personId"]: remove_annotation(person_id),
                ).grid(row=0, column=1, padx=4, pady=4)

        def redraw_image() -> None:
            canvas.delete("all")
            canvas_width, canvas_height = max(canvas.winfo_width(), 2), max(canvas.winfo_height(), 2)
            scale = min(
                (canvas_width - 24) / original.width,
                (canvas_height - 24) / original.height,
                1.0,
            )
            scale = max(scale, 0.01)
            display_width = max(1, int(original.width * scale))
            display_height = max(1, int(original.height * scale))
            left = (canvas_width - display_width) / 2
            top = (canvas_height - display_height) / 2
            rendered = original.resize(
                (display_width, display_height), Image.Resampling.LANCZOS
            )
            image_ref[0] = ImageTk.PhotoImage(rendered)
            canvas.create_image(left, top, anchor="nw", image=image_ref[0])
            image_bounds[0] = (left, top, display_width, display_height)
            for index, item in enumerate(annotations):
                color = (
                    "#ff5252",
                    "#42a5f5",
                    "#66bb6a",
                    "#ffca28",
                    "#ab47bc",
                    "#26c6da",
                )[index % 6]
                x1 = left + item["x1"] * display_width
                y1 = top + item["y1"] * display_height
                x2 = left + item["x2"] * display_width
                y2 = top + item["y2"] * display_height
                canvas.create_rectangle(x1, y1, x2, y2, outline=color, width=3)
                name = people_by_id.get(item["personId"], t("Unknown person"))
                photo_font_px = _graph_font_sizes(1.0, self._effective_display_scale())["photo_label"]
                canvas.create_text(
                    x1 + 4, y1 + 4, text=name, anchor="nw", fill=color,
                    font=self._canvas_font(photo_font_px, "bold"),
                )

        def point_in_photo(event: tk.Event) -> tuple[float, float] | None:
            bounds = image_bounds[0]
            if bounds is None:
                return None
            left, top, width, height = bounds
            if not (left <= event.x <= left + width and top <= event.y <= top + height):
                return None
            return (event.x - left) / width, (event.y - top) / height

        def start_rectangle(event: tk.Event) -> None:
            point = point_in_photo(event)
            if point is None or not people:
                return
            drag_start[0] = point
            bounds = image_bounds[0]
            assert bounds is not None
            left, top, width, height = bounds
            x, y = left + point[0] * width, top + point[1] * height
            draft_rect[0] = canvas.create_rectangle(
                x, y, x, y, outline="#67b7ff", width=2, dash=(5, 3)
            )

        def drag_rectangle(event: tk.Event) -> None:
            if drag_start[0] is None or draft_rect[0] is None or image_bounds[0] is None:
                return
            left, top, width, height = image_bounds[0]
            x = max(left, min(left + width, event.x))
            y = max(top, min(top + height, event.y))
            start_x = left + drag_start[0][0] * width
            start_y = top + drag_start[0][1] * height
            canvas.coords(draft_rect[0], start_x, start_y, x, y)

        def finish_rectangle(event: tk.Event) -> None:
            if drag_start[0] is None or image_bounds[0] is None:
                return
            bounds = image_bounds[0]
            left, top, width, height = bounds
            end = point_in_photo(event)
            if end is None:
                end = (
                    max(0, min(1, (event.x - left) / width)),
                    max(0, min(1, (event.y - top) / height)),
                )
            x1, x2 = sorted((drag_start[0][0], end[0]))
            y1, y2 = sorted((drag_start[0][1], end[1]))
            person_id = self._choice_id(person_picker.get())
            draft = draft_rect[0]
            if draft is not None:
                canvas.delete(draft)
            drag_start[0] = None
            draft_rect[0] = None
            if person_id is None or (x2 - x1) * width < 8 or (y2 - y1) * height < 8:
                return
            try:
                self.store.set_photo_person(photo_id, person_id, x1, y1, x2, y2)
                updated = self.store.get_photo(photo_id)
                annotations[:] = updated["people"] if updated else []
            except (ValueError, sqlite3.Error) as error:
                messagebox.showerror(t("Could not save tag"), str(error), parent=window)
                return
            redraw_tags()
            redraw_image()
            if on_change:
                on_change()

        def remove_annotation(person_id: str) -> None:
            self.store.remove_photo_person(photo_id, person_id)
            annotations[:] = [
                item for item in annotations if item["personId"] != person_id
            ]
            redraw_tags()
            redraw_image()
            if on_change:
                on_change()

        canvas.bind("<Configure>", lambda _event: redraw_image())
        canvas.bind("<ButtonPress-1>", start_rectangle)
        canvas.bind("<B1-Motion>", drag_rectangle)
        canvas.bind("<ButtonRelease-1>", finish_rectangle)
        redraw_tags()
        window.after_idle(redraw_image)
