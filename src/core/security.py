"""Security module for ClickPlayer Secure Video Player.

Handles Windows Registry integration for the custom URL protocol,
platform validation, administrator privilege checks, and anti-screen-
capture enforcement via SetWindowDisplayAffinity.

All ctypes Windows API calls are wrapped in try-except blocks
per the project Constitution (Rule II: Safe Native API Integration).
Any failure in the security layer causes the application to fail-
closed — video playback must not proceed without active protection.
"""

import ctypes
import logging
import os
import sys
import typing

if typing.TYPE_CHECKING:
    import winreg
    from ctypes import wintypes
else:
    try:
        import winreg
    except ImportError:
        winreg = None

    try:
        from ctypes import wintypes
    except ImportError:
        wintypes = None

logger = logging.getLogger(__name__)

PROTOCOL_NAME = "ClickPlayer"
PROTOCOL_DISPLAY_NAME = "URL:ClickPlayer Secure Video Protocol"
WDA_MONITOR = 1
WDA_EXCLUDEFROMCAPTURE = 17


def is_windows_platform() -> bool:
    """Return True if the application is running on Windows."""
    return sys.platform == "win32"


def is_admin() -> bool:
    """Check whether the current process has administrator privileges.

    Uses the Windows Shell32 API via ctypes. The call is wrapped in
    a try-except block to prevent crashes on failure or non-Windows
    platforms, in accordance with Constitution Rule II.

    Returns:
        True if running as administrator, False otherwise.
    """
    if not is_windows_platform():
        return False
    try:
        return ctypes.windll.shell32.IsUserAnAdmin() != 0
    except Exception:
        logger.warning("Failed to check admin status via Shell32 API.")
        return False


def register_url_scheme(executable_path: str | None = None) -> bool:
    """Register the ClickPlayer:// custom URL protocol in the Windows Registry.

    Creates the required registry entries under HKEY_CLASSES_ROOT\\ClickPlayer
    so that web browsers can launch the player when a ClickPlayer:// link is
    clicked. The protocol is mapped to the application executable with
    the URL passed as the first argument (%1 placeholder).

    Args:
        executable_path: Absolute path to the player executable or script.
            If None, defaults to the current Python executable path.

    Returns:
        True if registration succeeded or was already present, False if
        registration failed due to permission or OS errors.
    """
    if winreg is None:
        logger.error("winreg unavailable — not running on Windows.")
        return False

    if executable_path is None:
        executable_path = os.path.abspath(sys.executable)

    try:
        _write_protocol_keys(executable_path)
        logger.info("URL scheme '%s://' registered successfully.", PROTOCOL_NAME)
        return True
    except PermissionError:
        logger.error(
            "Permission denied writing to HKEY_CLASSES_ROOT. "
            "Run with administrator privileges to register the URL scheme."
        )
        return False
    except OSError as exc:
        logger.error("Registry write failed: %s", exc)
        return False


def _write_protocol_keys(executable_path: str) -> None:
    """Write the ClickPlayer protocol registry keys under current user classes.

    Creates:
        HKCU\\Software\\Classes\\ClickPlayer            — default value: protocol display name
        HKCU\\Software\\Classes\\ClickPlayer            — "URL Protocol" value: empty string
        HKCU\\Software\\Classes\\ClickPlayer\\shell\\open\\command — default value: executable command

    Args:
        executable_path: Absolute path to the application executable.

    Raises:
        PermissionError: If writing is blocked.
        OSError: If any registry operation fails.
    """
    classes_path = f"Software\\Classes\\{PROTOCOL_NAME}"
    main_key = winreg.CreateKey(winreg.HKEY_CURRENT_USER, classes_path)
    winreg.SetValueEx(main_key, "", 0, winreg.REG_SZ, PROTOCOL_DISPLAY_NAME)
    winreg.SetValueEx(main_key, "URL Protocol", 0, winreg.REG_SZ, "")
    winreg.CloseKey(main_key)

    command_path = f"Software\\Classes\\{PROTOCOL_NAME}\\shell\\open\\command"
    cmd_key = winreg.CreateKey(winreg.HKEY_CURRENT_USER, command_path)
    command_value = f'"{executable_path}" "%1"'
    winreg.SetValueEx(cmd_key, "", 0, winreg.REG_SZ, command_value)
    winreg.CloseKey(cmd_key)


def is_url_scheme_registered() -> bool:
    """Check whether the ClickPlayer:// URL protocol is already registered.

    Returns:
        True if the registry key exists in HKCU or HKCR, False otherwise.
    """
    if winreg is None:
        return False

    try:
        # Check current user classes first
        key = winreg.OpenKey(winreg.HKEY_CURRENT_USER, f"Software\\Classes\\{PROTOCOL_NAME}")
        winreg.CloseKey(key)
        return True
    except FileNotFoundError:
        # Fallback to check HKCR
        try:
            key = winreg.OpenKey(winreg.HKEY_CLASSES_ROOT, PROTOCOL_NAME)
            winreg.CloseKey(key)
            return True
        except FileNotFoundError:
            logger.debug("URL scheme '%s://' not registered.", PROTOCOL_NAME)
            return False
    except OSError:
        return False


def apply_anti_capture(hwnd: int) -> bool:
    """Apply anti-screen-capture display affinity to a window handle.

    Calls SetWindowDisplayAffinity(hwnd, WDA_EXCLUDEFROMCAPTURE) via user32.dll
    to prevent screen recording, screenshot utilities, snipping tools, Zoom,
    OBS, and Print Screen from capturing the window. On failure, falls back to
    WDA_MONITOR.

    The ctypes call is wrapped in a try-except block to prevent
    application crashes from native API exceptions. Non-Windows
    platforms are rejected outright since the Windows API is a
    mandatory environment requirement.

    Args:
        hwnd: Windows window handle (HWND) as an integer, obtained
            from a PyQt6 widget's winId() method.

    Returns:
        True if the affinity was set successfully, False if the
        call failed, raised an exception, or the platform is not
        Windows. The caller must abort playback when False is
        returned.
    """
    if not is_windows_platform():
        logger.error(
            "Anti-capture enforcement unavailable on non-Windows "
            "platforms. Application must terminate."
        )
        return False

    if wintypes is None:
        logger.error("ctypes.wintypes unavailable — cannot define HWND.")
        return False

    try:
        set_affinity = ctypes.windll.user32.SetWindowDisplayAffinity
        set_affinity.argtypes = [wintypes.HWND, wintypes.DWORD]
        set_affinity.restype = wintypes.BOOL

        # Attempt EXCLUDEFROMCAPTURE (2) first for complete capture blocking (including Snipping Tool / Print Screen)
        result = set_affinity(hwnd, WDA_EXCLUDEFROMCAPTURE)

        if result:
            logger.info(
                "Anti-screen-capture applied (WDA_EXCLUDEFROMCAPTURE) to HWND %s.",
                hwnd,
            )
            return True
        else:
            logger.warning(
                "SetWindowDisplayAffinity (WDA_EXCLUDEFROMCAPTURE) failed. Trying WDA_MONITOR fallback."
            )
            result = set_affinity(hwnd, WDA_MONITOR)
            if result:
                logger.info(
                    "Anti-screen-capture applied (WDA_MONITOR fallback) to HWND %s.",
                    hwnd,
                )
                return True
            else:
                logger.error(
                    "SetWindowDisplayAffinity fallback returned failure for HWND %s. Playback blocked.",
                    hwnd,
                )
                return False
    except Exception as exc:
        logger.error(
            "SetWindowDisplayAffinity raised exception for HWND %s: %s. Playback blocked.",
            hwnd,
            exc,
        )
        return False