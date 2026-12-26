"""Reusable CustomTkinter widgets and localized choice helpers."""

from __future__ import annotations

from collections.abc import Callable
import re
import tkinter as tk
from typing import Any

import customtkinter as ctk

from graph_cards import maiden_name_line
from i18n import LANGUAGE_NATIVE_NAMES, SUPPORTED_LANGUAGES, t, tn
from ui_platform import _prepare_dialog_window


def _no_person_label() -> str:
    return t("— not set —")


def _union_type_labels() -> dict[str, str]:
    return {
        t("Marriage"): "marriage",
        t("Partnership"): "partnership",
        t("Unmarried union"): "unmarried",
        t("Biological pair"): "biological",
        t("Unspecified"): "unknown",
    }


def _union_type_names() -> dict[str, str]:
    return {value: label for label, value in _union_type_labels().items()}


def _parent_role_labels() -> dict[str, str]:
    return {
        t("Father"): "father",
        t("Mother"): "mother",
        t("Parent"): "parent",
    }


def _parent_role_names() -> dict[str, str]:
    return {value: label for label, value in _parent_role_labels().items()}


def _child_relationship_labels() -> dict[str, str]:
    return {
        t("Biological"): "biological",
        t("Adopted"): "adopted",
        t("Foster"): "foster",
        t("Stepchild"): "step",
        t("Unspecified relationship"): "unknown",
    }


def _child_relationship_names() -> dict[str, str]:
    return {value: label for label, value in _child_relationship_labels().items()}


def _gender_value_to_label() -> dict[str, str]:
    return {"": t("Unknown"), "male": t("Male"), "female": t("Female")}


def _gender_label_to_value() -> dict[str, str]:
    return {label: value for value, label in _gender_value_to_label().items()}


def _language_option_labels() -> dict[str, str]:
    options = {t("System"): "auto"}
    for code in SUPPORTED_LANGUAGES:
        options[LANGUAGE_NATIVE_NAMES[code]] = code
    return options


def _language_option_names() -> dict[str, str]:
    return {value: label for label, value in _language_option_labels().items()}


def _people_count_text(count: int) -> str:
    return tn("people_count", count)


def _children_count_text(count: int) -> str:
    return tn("children_count", count)


def _format_person_list_name(display_name: str, person: dict[str, Any]) -> str:
    """Append localized '(née X)' / '(roz. X)' when maiden name differs from surname."""
    maiden = maiden_name_line(person)
    if not maiden:
        return display_name
    return f"{display_name} ({maiden})"


def _person_matches_search(
    person: dict[str, Any], query: str, display_name: str
) -> bool:
    searchable = " ".join(
        [display_name]
        + [
            str(person.get(field) or "")
            for field in ("firstName", "lastName", "maidenName", "birth")
        ]
    ).casefold()
    return query.casefold() in searchable


def _person_context_menu_spec(
    person: dict[str, Any], root_id: str | None
) -> list[tuple[str, str, bool] | None]:
    """Return ordered ``(action, label, enabled)`` entries (``None`` = separator)."""
    return [
        ("add_child", t("+ Child"), True),
        ("add_partner", t("+ Partner"), True),
        ("add_sibling", t("+ Sibling"), True),
        ("add_father", t("+ Father"), not bool(person.get("fatherId"))),
        ("add_mother", t("+ Mother"), not bool(person.get("motherId"))),
        None,
        ("manage_families", t("Manage unions and children"), True),
        ("edit_person", t("Edit selected person"), True),
        ("set_root", t("Set as root"), person.get("id") != root_id),
        None,
        ("delete_person", t("Delete person"), True),
    ]


class PersonPicker(ctk.CTkFrame):
    def __init__(
        self,
        parent: tk.Misc,
        app: Any,
        people: list[dict[str, Any]],
        *,
        selected_id: str | None = None,
        allow_empty: bool = True,
        title: str | None = None,
        on_change: Callable[[str | None], None] | None = None,
    ):
        super().__init__(parent, fg_color="transparent")
        self.app = app
        self.people = people
        self.selected_id = selected_id
        self.allow_empty = allow_empty
        self.title = title or t("Select person")
        self.on_change = on_change
        self.grid_columnconfigure(0, weight=1)
        self.button = ctk.CTkButton(
            self,
            text=self._button_text(),
            width=10,
            anchor="w",
            command=self._open_popup,
        )
        self.button.grid(row=0, column=0, sticky="ew")

    @staticmethod
    def _birth_year(value: Any) -> str:
        match = re.search(r"(?<!\d)\d{3,4}(?!\d)", str(value or ""))
        return match.group(0) if match else ""

    @staticmethod
    def _compact_button_caption(name: str, year: str, max_length: int = 24) -> str:
        caption = f"{name} ({year})" if year else name
        if len(caption) <= max_length:
            return caption
        return caption[: max_length - 1].rstrip() + "…"

    def _person_caption(self, person: dict[str, Any]) -> str:
        name = _format_person_list_name(self.app._display_name(person), person)
        year = self._birth_year(person.get("birth"))
        return f"{name} — {year or t('birth year unknown')}"

    def _button_text(self) -> str:
        person = next(
            (item for item in self.people if item["id"] == self.selected_id), None
        )
        if person is not None:
            return self._compact_button_caption(
                self.app._display_name(person),
                self._birth_year(person.get("birth")),
            )
        return _no_person_label() if self.allow_empty else t("Select person…")

    def get(self) -> str:
        person = next(
            (item for item in self.people if item["id"] == self.selected_id), None
        )
        return (
            f'{person["id"]} | {self.app._display_name(person)}'
            if person is not None
            else _no_person_label()
        )

    def set(self, choice: str | None) -> None:
        if not choice or choice == _no_person_label():
            self.selected_id = None
        else:
            person_id = choice.split(" | ", 1)[0]
            self.selected_id = next(
                (person["id"] for person in self.people if person["id"] == person_id),
                None,
            )
        self.button.configure(text=self._button_text())

    def set_people(self, people: list[dict[str, Any]]) -> None:
        self.people = people
        if self.selected_id not in {person["id"] for person in people}:
            self.selected_id = None
        self.button.configure(text=self._button_text())

    def _open_popup(self) -> None:
        owner = self.winfo_toplevel()
        popup = ctk.CTkToplevel(owner)
        popup.title(self.title)
        popup.geometry("520x540")
        popup.minsize(400, 360)
        _prepare_dialog_window(popup, owner, modal=True)
        popup.grid_columnconfigure(0, weight=1)
        popup.grid_rowconfigure(1, weight=1)

        search_value = ctk.StringVar()
        search = ctk.CTkEntry(
            popup,
            placeholder_text=t("Search by name or birth year…"),
            textvariable=search_value,
        )
        search.grid(row=0, column=0, padx=16, pady=(16, 8), sticky="ew")

        list_panel = ctk.CTkFrame(popup, fg_color="transparent")
        list_panel.grid(row=1, column=0, padx=16, pady=4, sticky="nsew")
        list_panel.grid_columnconfigure(0, weight=1)
        list_panel.grid_rowconfigure(0, weight=1)
        dark = ctk.get_appearance_mode() == "Dark"
        people_list = tk.Listbox(
            list_panel,
            activestyle="none",
            borderwidth=0,
            highlightthickness=0,
            exportselection=False,
            background="#24272b" if dark else "#ffffff",
            foreground="#f2f2f2" if dark else "#20252a",
            selectbackground="#435e76" if dark else "#c9d8e5",
            selectforeground="#ffffff",
            font=self.app._listbox_font(),
        )
        people_list.grid(row=0, column=0, sticky="nsew")
        scrollbar = ctk.CTkScrollbar(
            list_panel, orientation="vertical", command=people_list.yview
        )
        scrollbar.grid(row=0, column=1, sticky="ns")
        people_list.configure(yscrollcommand=scrollbar.set)

        filtered_people: list[dict[str, Any] | None] = []
        actions = ctk.CTkFrame(popup, fg_color="transparent")
        actions.grid(row=2, column=0, padx=16, pady=(8, 16), sticky="e")
        choose_button = ctk.CTkButton(actions, text=t("Select"), state="disabled")
        choose_button.grid(row=0, column=0, padx=(0, 8))
        cancel_button = ctk.CTkButton(
            actions,
            text=t("Cancel"),
            fg_color="transparent",
            border_width=1,
            text_color=("gray10", "gray90"),
            command=popup.destroy,
        )
        cancel_button.grid(row=0, column=1)

        def refresh_results(_event: tk.Event | None = None) -> None:
            query = search.get().strip().casefold()
            filtered_people.clear()
            people_list.delete(0, tk.END)
            empty_label = _no_person_label()
            if self.allow_empty and (not query or query in empty_label.casefold()):
                filtered_people.append(None)
                people_list.insert(tk.END, empty_label)
            for person in self.people:
                if query and not _person_matches_search(
                    person, query, self.app._display_name(person)
                ):
                    continue
                filtered_people.append(person)
                people_list.insert(tk.END, self._person_caption(person))
            if not filtered_people:
                people_list.insert(tk.END, t("No results found"))
                choose_button.configure(state="disabled")
                return
            selected_index = next(
                (
                    index
                    for index, person in enumerate(filtered_people)
                    if person is not None and person["id"] == self.selected_id
                ),
                0,
            )
            people_list.selection_set(selected_index)
            people_list.activate(selected_index)
            choose_button.configure(state="normal")

        def choose_selected(_event: tk.Event | None = None) -> None:
            selection = people_list.curselection()
            if not selection or selection[0] >= len(filtered_people):
                return
            person = filtered_people[selection[0]]
            if person is None and not self.allow_empty:
                return
            new_selected_id = person["id"] if person else None
            changed = new_selected_id != self.selected_id
            self.selected_id = new_selected_id
            self.button.configure(text=self._button_text())
            popup.destroy()
            if changed and self.on_change is not None:
                self.on_change(self.selected_id)

        search_value.trace_add("write", lambda *_args: refresh_results())
        people_list.bind(
            "<<ListboxSelect>>", lambda _event: choose_button.configure(state="normal")
        )
        people_list.bind("<Double-Button-1>", choose_selected)
        popup.bind("<Return>", choose_selected)
        popup.bind("<Escape>", lambda _event: popup.destroy())
        choose_button.configure(command=choose_selected)
        refresh_results()
        search.focus_set()
