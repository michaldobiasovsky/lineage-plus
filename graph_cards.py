"""Helpers for the person cards drawn in the family graph."""

from __future__ import annotations

from io import BytesIO
from typing import Any

from PIL import Image, ImageDraw, UnidentifiedImageError


AVATAR_SOURCE_SIZE = 160
_LETTERS = set("ABCDEFGHIJKLMNOPQRSTUVWXYZÁČĎÉĚÍŇÓŘŠŤÚŮÝŽ")


def person_initials(person: dict[str, Any]) -> str:
    def first_letter(value: Any) -> str:
        return next((c for c in str(value or "") if c.upper() in _LETTERS), "")

    initials = first_letter(person.get("firstName")) + first_letter(
        person.get("lastName")
    )
    return initials.upper() or "?"


def maiden_name_line(person: dict[str, Any]) -> str:
    """Return 'roz. X' only when the birth surname differs from the current one."""
    maiden = str(person.get("maidenName") or "").strip()
    current = str(person.get("lastName") or "").strip()
    if not maiden or maiden.casefold() == current.casefold():
        return ""
    return f"roz. {maiden}"


class AvatarCache:
    """Builds round photo crops for people and remembers them between redraws."""

    def __init__(self, store: Any):
        self.store = store
        self._images: dict[tuple[Any, ...], Image.Image | None] = {}

    def get(self, person_id: str) -> Image.Image | None:
        photos = self.store.list_person_photos(person_id)
        if not photos:
            return None
        info = photos[0]
        key = (info["id"], info["x1"], info["y1"], info["x2"], info["y2"])
        if key not in self._images:
            self._images[key] = self._build(info)
        return self._images[key]

    def _build(self, info: dict[str, Any]) -> Image.Image | None:
        photo = self.store.get_photo(info["id"])
        if photo is None:
            return None
        try:
            with Image.open(BytesIO(photo["imageData"])) as source:
                original = source.convert("RGB")
        except (OSError, UnidentifiedImageError, ValueError):
            return None
        width, height = original.size
        center_x = (info["x1"] + info["x2"]) / 2 * width
        center_y = (info["y1"] + info["y2"]) / 2 * height
        side = max((info["x2"] - info["x1"]) * width, (info["y2"] - info["y1"]) * height, 1)
        side = min(side, width, height)
        left = min(max(center_x - side / 2, 0), width - side)
        top = min(max(center_y - side / 2, 0), height - side)
        crop = original.crop(
            (round(left), round(top), round(left + side), round(top + side))
        ).resize((AVATAR_SOURCE_SIZE, AVATAR_SOURCE_SIZE), Image.Resampling.LANCZOS)
        mask = Image.new("L", crop.size, 0)
        ImageDraw.Draw(mask).ellipse((0, 0, crop.size[0] - 1, crop.size[1] - 1), fill=255)
        crop = crop.convert("RGBA")
        crop.putalpha(mask)
        return crop
