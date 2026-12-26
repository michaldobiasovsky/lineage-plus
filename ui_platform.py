"""OS, DPI scaling, Linux portal dark-mode, and window/dialog icon helpers."""

from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
import os
from pathlib import Path
import re
import subprocess
import sys
import time
from tkinter import font as tkfont
from typing import Any

import customtkinter as ctk

from file_support import default_database_path

_LINUX_PORTAL_DARKDETECT_INSTALLED = False
_APP_WINDOWS_ICO_PATH: str | None = None
_APP_ICON_PHOTOS: tuple[Any, ...] = ()
_WIN32_HICON_CACHE: dict[str, tuple[int, int]] = {}


def _resource_path(relative_path: str) -> Path:
    bundle_root = Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parent))
    return bundle_root / relative_path


def _database_path() -> Path:
    return default_database_path()


def _safe_filename(value: str, fallback: str = "family-tree") -> str:
    cleaned = "".join(
        "_" if character in '<>:"/\\|?*' else character for character in value
    ).strip(" .")
    return cleaned or fallback


def _parse_xft_dpi(xrdb_output: str) -> float | None:
    """Extract numeric ``Xft.dpi`` value from ``xrdb -query`` output."""
    match = re.search(r"^\s*Xft\.dpi\s*:\s*([0-9]+(?:\.[0-9]+)?)", xrdb_output, re.M)
    if not match:
        return None
    try:
        dpi = float(match.group(1))
    except ValueError:
        return None
    return dpi if 48.0 <= dpi <= 600.0 else None


def _query_xft_dpi() -> float | None:
    if not sys.platform.startswith("linux"):
        return None
    try:
        result = subprocess.run(
            ["xrdb", "-query"],
            capture_output=True,
            text=True,
            timeout=1.5,
            check=False,
        )
    except (OSError, subprocess.SubprocessError):
        return None
    if result.returncode != 0:
        return None
    return _parse_xft_dpi(result.stdout or "")


def _snap_ui_scale(raw: float) -> float:
    clamped = max(1.0, min(2.5, float(raw)))
    return round(clamped * 4.0) / 4.0


def _detect_auto_ui_scale(
    *,
    platform: str | None = None,
    env: Mapping[str, str] | None = None,
    xft_dpi: float | None = None,
    tk_dpi: float | None = None,
    screen_width: int = 0,
    screen_height: int = 0,
    screen_mm_width: int = 0,
) -> float:
    """Determine automatic CustomTkinter widget/window scaling for HiDPI / 4K monitors."""
    active_platform = sys.platform if platform is None else platform
    active_env = os.environ if env is None else env

    override = str(active_env.get("LINEAGE_SCALE") or "").strip()
    if override:
        try:
            parsed = float(override)
            if 0.75 <= parsed <= 3.0:
                return round(parsed, 2)
        except ValueError:
            pass

    # Windows and macOS already receive OS-level DPI scaling inside CustomTkinter/Tk.
    if not active_platform.startswith("linux"):
        return 1.0

    for var in ("QT_SCALE_FACTOR", "GDK_SCALE"):
        raw_val = str(active_env.get(var) or "").strip()
        if not raw_val:
            continue
        try:
            factor = float(raw_val)
            if factor > 1.05:
                return _snap_ui_scale(factor)
        except ValueError:
            pass

    qt_screen_scales = str(active_env.get("QT_SCREEN_SCALE_FACTORS") or "").strip()
    if qt_screen_scales:
        match = re.search(r"([0-9]+(?:\.[0-9]+)?)", qt_screen_scales)
        if match:
            try:
                factor = float(match.group(1))
                if factor > 1.05:
                    return _snap_ui_scale(factor)
            except ValueError:
                pass

    if xft_dpi is not None and xft_dpi > 102.0:
        return _snap_ui_scale(xft_dpi / 96.0)

    if tk_dpi is not None and tk_dpi > 106.0:
        return _snap_ui_scale(tk_dpi / 96.0)

    if screen_width >= 2560 and screen_mm_width > 0:
        physical_dpi = screen_width / (screen_mm_width / 25.4)
        if physical_dpi >= 120.0:
            return _snap_ui_scale(physical_dpi / 96.0)

    if screen_width >= 3200 and screen_height >= 1800:
        return 1.5

    return 1.0


def _detect_linux_portal_color_scheme(
    runner: Callable[..., Any] = subprocess.run,
) -> str | None:
    """Query XDG Desktop Portal color-scheme (works inside Flatpak, KDE, and GNOME)."""
    try:
        completed = runner(
            [
                "gdbus",
                "call",
                "--session",
                "--dest",
                "org.freedesktop.portal.Desktop",
                "--object-path",
                "/org/freedesktop/portal/desktop",
                "--method",
                "org.freedesktop.portal.Settings.Read",
                "org.freedesktop.appearance",
                "color-scheme",
            ],
            capture_output=True,
            text=True,
            timeout=0.8,
        )
    except (OSError, subprocess.SubprocessError):
        return None
    if getattr(completed, "returncode", 1) != 0:
        return None
    match = re.search(r"uint32\s+(\d+)", str(getattr(completed, "stdout", "") or ""))
    if not match:
        return None
    value = int(match.group(1))
    if value == 1:
        return "Dark"
    if value == 2:
        return "Light"
    return None


def _install_linux_portal_darkdetect() -> None:
    """Enhance CustomTkinter's darkdetect on Linux with XDG Desktop Portal support."""
    global _LINUX_PORTAL_DARKDETECT_INSTALLED
    if _LINUX_PORTAL_DARKDETECT_INSTALLED or not sys.platform.startswith("linux"):
        return
    try:
        import darkdetect
        from customtkinter.windows.widgets.appearance_mode import (
            appearance_mode_tracker,
        )
    except Exception:
        return

    original_theme = darkdetect.theme
    cache: dict[str, Any] = {"ts": 0.0, "value": None}

    def portal_aware_theme() -> str:
        now = time.monotonic()
        if now - cache["ts"] < 2.0 and cache["value"] is not None:
            return cache["value"]
        detected = _detect_linux_portal_color_scheme()
        if detected is None:
            try:
                detected = original_theme() or "Light"
            except Exception:
                detected = "Light"
        cache["ts"] = now
        cache["value"] = detected
        return detected

    darkdetect.theme = portal_aware_theme
    if hasattr(appearance_mode_tracker, "darkdetect"):
        appearance_mode_tracker.darkdetect.theme = portal_aware_theme
    tracker = appearance_mode_tracker.AppearanceModeTracker
    if getattr(tracker, "appearance_mode_set_by", "system") == "system":
        tracker.appearance_mode = tracker.detect_appearance_mode()
    _LINUX_PORTAL_DARKDETECT_INSTALLED = True


def _calibrate_linux_tk_scaling(
    root: Any,
    *,
    families_fn: Callable[[Any], Sequence[str]] = tkfont.families,
    measure_fn: Callable[[Any, str, int], int] | None = None,
) -> float | None:
    """Align Tk's internal scaling with Xft DPI so CustomTkinter shape fonts match pixel radii.

    Inside Flatpak (or XWayland with HiDPI Xft.dpi), Tk 9 may initialize ``tk scaling``
    at 96 DPI (1.333) while libXft still renders fonts at e.g. 120 DPI (125%), making
    CustomTkinter's pixel-sized ``CustomTkinter_shapes_font`` corner circles 25% too
    large and breaking rounded button borders. Measuring glyph ``'A'`` at ``-100`` px
    directly detects and corrects the exact ratio without needing ``xrdb``.
    """
    try:
        families = families_fn(root)
    except Exception:
        return None
    if "CustomTkinter_shapes_font" not in families:
        return None
    try:
        if measure_fn is not None:
            measured = int(measure_fn(root, "CustomTkinter_shapes_font", -100))
        else:
            probe = tkfont.Font(root=root, family="CustomTkinter_shapes_font", size=-100)
            measured = int(probe.measure("A"))
    except Exception:
        return None
    if measured <= 0 or abs(measured - 100) < 4:
        return None
    ratio = measured / 100.0
    if not (0.5 <= ratio <= 4.0):
        return None
    try:
        current = float(root.tk.call("tk", "scaling"))
        calibrated = current * ratio
        root.tk.call("tk", "scaling", calibrated)
        return calibrated
    except Exception:
        return None


def _resolve_ui_scale(preference: str, auto_scale: float) -> float:
    if preference == "auto":
        return auto_scale
    try:
        parsed = float(preference)
        if 0.75 <= parsed <= 2.5:
            return parsed
    except (TypeError, ValueError):
        pass
    return auto_scale


def _prune_dead_scaling_callbacks() -> None:
    """Drop CustomTkinter scaling callbacks bound to already-destroyed widgets."""
    widgets_dict = getattr(ctk.ScalingTracker, "window_widgets_dict", None)
    dpi_dict = getattr(ctk.ScalingTracker, "window_dpi_scaling_dict", None)
    if not isinstance(widgets_dict, dict):
        return
    for window in list(widgets_dict.keys()):
        try:
            window_alive = bool(window.winfo_exists())
        except Exception:
            window_alive = False
        if not window_alive:
            widgets_dict.pop(window, None)
            if isinstance(dpi_dict, dict):
                dpi_dict.pop(window, None)
            continue
        alive_callbacks = []
        for callback in list(widgets_dict.get(window, ())):
            owner = getattr(callback, "__self__", None)
            if owner is not None and hasattr(owner, "winfo_exists"):
                try:
                    if not owner.winfo_exists():
                        continue
                except Exception:
                    continue
            alive_callbacks.append(callback)
        widgets_dict[window] = alive_callbacks


def _resolve_canvas_font_family(
    tk_default_family: str | None = None,
    theme_family: str | None = None,
) -> str:
    """Return a concrete scalable font family name (never a Tk named-font alias)."""
    for candidate in (tk_default_family, theme_family, "DejaVu Sans", "Helvetica"):
        cleaned = str(candidate or "").strip()
        if cleaned and not cleaned.startswith("Tk"):
            return cleaned
    return "Helvetica"


def _theme_color(component: str, setting: str, dark: bool) -> str:
    color = ctk.ThemeManager.theme[component][setting]
    return color[1 if dark else 0] if isinstance(color, (list, tuple)) else color


def _format_window_title(
    app_name: str,
    tree_title: str | None = None,
    file_name: str | None = None,
    *,
    max_length: int = 56,
) -> str:
    """Return a concise window title without duplicating the filename."""
    label = (tree_title or "").strip()
    if not label and file_name:
        label = Path(file_name).stem.strip()
    if not label:
        return app_name
    prefix = f"{app_name} — "
    full = f"{prefix}{label}"
    if len(full) <= max_length:
        return full
    budget = max(8, max_length - len(prefix) - 1)
    return f"{prefix}{label[:budget].rstrip()}…"


def _load_win32_hicons(ico_str: str) -> tuple[int, int] | None:
    """Load and cache small/big Win32 HICON handles from an .ico file via LoadImageW."""
    if not sys.platform.startswith("win"):
        return None
    cached = _WIN32_HICON_CACHE.get(ico_str)
    if cached is not None:
        return cached
    try:
        import ctypes
        from ctypes import wintypes

        user32 = ctypes.windll.user32
        user32.GetSystemMetrics.argtypes = [ctypes.c_int]
        user32.GetSystemMetrics.restype = ctypes.c_int
        user32.LoadImageW.argtypes = [
            wintypes.HINSTANCE,
            wintypes.LPCWSTR,
            wintypes.UINT,
            ctypes.c_int,
            ctypes.c_int,
            wintypes.UINT,
        ]
        user32.LoadImageW.restype = wintypes.HANDLE

        image_icon = 1
        lr_loadfromfile = 0x0010
        sm_cx = user32.GetSystemMetrics(49) or 16
        sm_cy = user32.GetSystemMetrics(50) or 16
        big_cx = user32.GetSystemMetrics(11) or 32
        big_cy = user32.GetSystemMetrics(12) or 32

        h_small = user32.LoadImageW(
            None, ico_str, image_icon, sm_cx, sm_cy, lr_loadfromfile
        )
        h_big = user32.LoadImageW(
            None, ico_str, image_icon, big_cx, big_cy, lr_loadfromfile
        )
        if h_small or h_big:
            pair = (int(h_small or h_big), int(h_big or h_small))
            _WIN32_HICON_CACHE[ico_str] = pair
            return pair
    except Exception:
        pass
    return None


def _send_win32_window_icon(window: Any, ico_str: str | None) -> None:
    """Push cached Win32 HICONs directly onto a Tk window's native top-level HWND."""
    if not sys.platform.startswith("win") or not ico_str:
        return
    hicons = _load_win32_hicons(ico_str)
    if hicons is None:
        return
    try:
        import ctypes
        from ctypes import wintypes

        if hasattr(window, "winfo_exists") and not window.winfo_exists():
            return
        wid = int(window.winfo_id())
        if not wid:
            return
        user32 = ctypes.windll.user32
        user32.GetParent.argtypes = [wintypes.HWND]
        user32.GetParent.restype = wintypes.HWND
        user32.SendMessageW.argtypes = [
            wintypes.HWND,
            wintypes.UINT,
            ctypes.c_size_t,
            ctypes.c_ssize_t,
        ]
        user32.SendMessageW.restype = ctypes.c_ssize_t

        hwnd = int(user32.GetParent(wid) or wid)
        wm_seticon = 0x0080
        h_small, h_big = hicons
        user32.SendMessageW(hwnd, wm_seticon, 0, h_small)
        user32.SendMessageW(hwnd, wm_seticon, 1, h_big)
    except Exception:
        pass


def _apply_icon_to_toplevel(toplevel: Any) -> None:
    """Apply the Lineage+ window icon to a popup window on Windows and Linux."""
    try:
        if hasattr(toplevel, "winfo_exists") and not toplevel.winfo_exists():
            return
    except Exception:
        return
    ico_str = _APP_WINDOWS_ICO_PATH
    bitmap_ok = False
    if ico_str:
        try:
            toplevel.iconbitmap(ico_str)
            bitmap_ok = True
        except Exception:
            try:
                toplevel._iconbitmap_method_called = True
            except Exception:
                pass
        _send_win32_window_icon(toplevel, ico_str)
    else:
        try:
            toplevel._iconbitmap_method_called = True
        except Exception:
            pass
    if _APP_ICON_PHOTOS and not bitmap_ok:
        try:
            toplevel.iconphoto(False, *_APP_ICON_PHOTOS)
        except Exception:
            pass


def _prepare_dialog_window(
    window: Any,
    owner: Any,
    *,
    modal: bool = False,
    on_close: Callable[[], Any] | None = None,
) -> None:
    """Configure dialog WM hints reliably so KDE Plasma / KWin always shows the close button
    and Windows dialogs consistently display the Lineage+ window icon."""
    try:
        window.resizable(True, True)
    except Exception:
        pass
    try:
        window.protocol("WM_DELETE_WINDOW", on_close or window.destroy)
    except Exception:
        pass
    try:
        window.transient(owner)
    except Exception:
        pass
    if sys.platform.startswith("win"):
        _apply_icon_to_toplevel(window)
        try:
            window.bind("<Map>", lambda _event: _apply_icon_to_toplevel(window), add="+")
        except Exception:
            pass
        try:
            # Re-apply right after CustomTkinter's 5 ms titlebar-color withdraw/deiconify.
            window.after(30, lambda: _apply_icon_to_toplevel(window))
        except Exception:
            pass
    if modal:
        def _safe_grab() -> None:
            try:
                if window.winfo_exists():
                    window.grab_set()
            except Exception:
                pass

        try:
            window.after_idle(_safe_grab)
        except Exception:
            _safe_grab()


def _set_linux_process_name(name: str) -> None:
    """Set Linux /proc/self/comm so taskbars do not display 'python3'."""
    if not sys.platform.startswith("linux"):
        return
    try:
        import ctypes

        libc = ctypes.CDLL("libc.so.6")
        encoded = name.encode("utf-8")[:15]
        libc.prctl(15, ctypes.c_char_p(encoded), 0, 0, 0)
    except Exception:
        pass


def _disable_linux_scaling_minmax_lock() -> None:
    """Prevent CustomTkinter's Windows-only minsize==maxsize lock on Linux/KWin."""
    if sys.platform.startswith("win"):
        return

    def _safe_toplevel_set_scaling(
        self_win: Any, new_widget_scaling: float, new_window_scaling: float
    ) -> None:
        super(ctk.CTkToplevel, self_win)._set_scaling(
            new_widget_scaling, new_window_scaling
        )
        self_win._set_scaled_min_max()

    ctk.CTkToplevel._set_scaling = _safe_toplevel_set_scaling  # type: ignore[method-assign]


def _apply_windows_app_icon(
    window: Any,
    ico_path: Path | None,
    *,
    app_icons: Sequence[Any] = (),
) -> None:
    """Apply the Windows .ico to root and future CTkToplevel windows.

    CustomTkinter schedules a 200 ms callback on Windows that overwrites the
    titlebar icon with its default icon unless ``iconbitmap`` has been called,
    and transient/theme-toggled toplevels can drop Tk's class icon unless the
    icon is re-applied directly onto the Win32 frame HWND.
    """
    global _APP_WINDOWS_ICO_PATH, _APP_ICON_PHOTOS
    _APP_ICON_PHOTOS = tuple(app_icons)

    if ico_path is not None and ico_path.is_file():
        ico_str = str(ico_path)
        _APP_WINDOWS_ICO_PATH = ico_str
        try:
            window.iconbitmap(default=ico_str)
        except Exception:
            pass
        try:
            window.iconbitmap(ico_str)
        except Exception:
            window._iconbitmap_method_called = True
        _send_win32_window_icon(window, ico_str)
        try:
            window.after(30, lambda: _send_win32_window_icon(window, ico_str))
        except Exception:
            pass

        def _set_toplevel_icon(toplevel: Any) -> None:
            _apply_icon_to_toplevel(toplevel)

        def _set_root_icon(root_win: Any) -> None:
            _apply_icon_to_toplevel(root_win)

        ctk.CTk._windows_set_titlebar_icon = _set_root_icon  # type: ignore[method-assign]
        ctk.CTkToplevel._windows_set_titlebar_icon = _set_toplevel_icon  # type: ignore[method-assign]
    else:
        _APP_WINDOWS_ICO_PATH = None
        # Prevent CustomTkinter's 200 ms timer from replacing iconphoto() with its default cube icon.
        window._iconbitmap_method_called = True

        def _keep_photo_icon(toplevel: Any) -> None:
            _apply_icon_to_toplevel(toplevel)

        ctk.CTk._windows_set_titlebar_icon = _keep_photo_icon  # type: ignore[method-assign]
        ctk.CTkToplevel._windows_set_titlebar_icon = _keep_photo_icon  # type: ignore[method-assign]
