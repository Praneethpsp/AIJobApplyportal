from __future__ import annotations

import logging
import os
import subprocess
from pathlib import Path
from typing import Any

logger = logging.getLogger(__name__)

CHROME_PATHS = [
    "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome",
    "/Applications/Chromium.app/Contents/MacOS/Chromium",
    "/Applications/Brave Browser.app/Contents/MacOS/Brave Browser",
]


def get_browser_profile_dir() -> Path:
    env_dir = os.getenv("BROWSER_PROFILE_DIR")
    if env_dir:
        profile_dir = Path(env_dir)
    else:
        profile_dir = Path.home() / ".ai_job_agent" / "browser_profile"
    profile_dir.mkdir(parents=True, exist_ok=True)
    return profile_dir


def get_chrome_executable() -> str | None:
    for path in CHROME_PATHS:
        if os.path.exists(path) and os.access(path, os.X_OK):
            return path
    return None


def launch_browser_session(target_url: str = "https://www.naukri.com") -> dict[str, Any]:
    """
    Launches installed Google Chrome with a persistent user profile directory.
    This allows the user to manually log in, solve CAPTCHA/MFA, and maintain an authentic session.
    Never bypasses CAPTCHA, Cloudflare, or anti-bot protections.
    """
    chrome_bin = get_chrome_executable()
    profile_dir = get_browser_profile_dir()

    if not chrome_bin:
        # Fallback to macOS open command
        try:
            subprocess.Popen(["open", "-a", "Google Chrome", target_url])
            return {
                "status": "launched",
                "method": "open_command",
                "profile_dir": str(profile_dir),
                "url": target_url,
                "note": "Launched standard Chrome instance. For isolated profile, verify /Applications/Google Chrome.app path.",
            }
        except Exception as exc:
            return {
                "status": "failed",
                "error": f"Could not launch browser: {exc}",
                "profile_dir": str(profile_dir),
                "url": target_url,
            }

    try:
        # Launch Chrome directly with user-data-dir
        cmd = [
            chrome_bin,
            f"--user-data-dir={str(profile_dir)}",
            "--no-first-run",
            "--no-default-browser-check",
            target_url,
        ]
        proc = subprocess.Popen(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        logger.info(f"Launched persistent Chrome browser (PID: {proc.pid}) at {target_url}")
        return {
            "status": "launched",
            "pid": proc.pid,
            "chrome_binary": chrome_bin,
            "profile_dir": str(profile_dir),
            "url": target_url,
            "message": "Chrome launched with persistent profile. Please complete login or CAPTCHA manually in the browser window.",
        }
    except Exception as exc:
        logger.warning(f"Failed to launch Chrome with persistent profile: {exc}")
        return {
            "status": "error",
            "error": str(exc),
            "profile_dir": str(profile_dir),
            "url": target_url,
        }


def check_browser_status() -> dict[str, Any]:
    chrome_bin = get_chrome_executable()
    profile_dir = get_browser_profile_dir()
    has_profile = profile_dir.exists() and any(profile_dir.iterdir())
    
    playwright_ready = False
    try:
        import playwright
        playwright_ready = True
    except ImportError:
        playwright_ready = False

    return {
        "chrome_available": chrome_bin is not None,
        "chrome_path": chrome_bin,
        "playwright_available": playwright_ready,
        "profile_dir": str(profile_dir),
        "profile_initialized": has_profile,
    }
