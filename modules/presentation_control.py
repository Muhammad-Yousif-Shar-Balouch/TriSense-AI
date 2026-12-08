import threading
import time
import os
from pathlib import Path
from typing import Any


POWERPOINT_RUNNING = 1
POWERPOINT_PAUSED = 2
POWERPOINT_RETRY_ATTEMPTS = 3
COM_SERVER_EXECUTION_FAILED = 0x80080005


class PowerPointUnavailableError(RuntimeError):
    pass


def _is_retryable_com_error(error: BaseException) -> bool:
    """PowerPoint rejects COM calls while it is busy; those are safe to retry."""
    message = str(error).lower()
    return any(
        marker in message
        for marker in (
            "call was rejected by callee",
            "rejected by callee",
            "0x80010001",
            "0x8001010a",
            "server is busy",
        )
    )


class PresentationController:
    """Controls slideshows in desktop PowerPoint."""

    def __init__(self, *, strict_pause: bool = False) -> None:
        self.mode = "PowerPoint not connected"
        self.status = "Ready"
        self.presentation_path: Path | None = None
        self._active_slideshow: str | None = None
        self._lock = threading.Lock()
        self._strict_pause = strict_pause

    def select_presentation(self, path: Path) -> Path:
        selected = Path(path).expanduser().resolve()
        if selected.suffix.lower() not in {".ppt", ".pptx"}:
            raise ValueError("Choose a PowerPoint file (.ppt or .pptx).")
        if not selected.is_file():
            raise FileNotFoundError(f"PowerPoint file not found: {selected}")
        with self._lock:
            self.presentation_path = selected
            self._active_slideshow = None
            self.status = f"Selected: {selected.name}"
        return selected

    def _run_powerpoint_action(self, action: str) -> str:
        if self.presentation_path is None:
            return self._powerpoint_action(action)
        return self._powerpoint_action(action, self.presentation_path)

    def start(self) -> str:
        return self._execute("start")

    def pause(self) -> str:
        return self._execute("pause")

    def next_slide(self) -> str:
        return self._execute("strict_next" if self._strict_pause else "next")

    def previous_slide(self) -> str:
        return self._execute("strict_previous" if self._strict_pause else "previous")

    def resume(self) -> str:
        return self._execute("resume")

    def end(self) -> str:
        return self._execute("end")

    def slide_position(self) -> str:
        return self._execute("position")

    def go_to_slide(self, number: int) -> str:
        return self._execute(f"goto:{number}")

    def _execute(self, action: str) -> str:
        with self._lock:
            try:
                self.status = self._run_powerpoint_action(action)
            except PowerPointUnavailableError as error:
                self.mode = "PowerPoint unavailable"
                self.status = (
                    f"Could not open selected presentation: {error}"
                    if self.presentation_path is not None
                    else f"PowerPoint unavailable: {error}"
                )
                raise RuntimeError(self.status) from error
            except RuntimeError as error:
                self.status = str(error)
                raise
            self.mode = "PowerPoint connected"
            return self.status

    def _powerpoint_action(self, action: str, presentation_path: Path | None = None) -> str:
        try:
            import pythoncom
            import win32com.client
        except ImportError as error:
            raise PowerPointUnavailableError("pywin32 is not installed") from error

        pythoncom.CoInitialize()
        try:
            for attempt in range(POWERPOINT_RETRY_ATTEMPTS):
                try:
                    status, slideshow = self._perform_powerpoint_action(
                        action, win32com.client, presentation_path, self._active_slideshow
                    )
                    self._active_slideshow = slideshow
                    return status
                except Exception as error:
                    if (
                        not _is_retryable_com_error(error)
                        or attempt == POWERPOINT_RETRY_ATTEMPTS - 1
                    ):
                        raise
                    time.sleep(0.15 * (attempt + 1))
            raise RuntimeError(f"PowerPoint is busy; retry the {action} command.")
        finally:
            pythoncom.CoUninitialize()

    @staticmethod
    def _perform_powerpoint_action(
        action: str,
        client: Any,
        presentation_path: Path | None = None,
        active_slideshow: str | None = None,
    ) -> tuple[str, str]:
        try:
            app: Any = client.GetActiveObject("PowerPoint.Application")
        except Exception as error:
            if _is_retryable_com_error(error):
                raise
            if presentation_path is None or action != "start":
                raise PowerPointUnavailableError(
                    "open a presentation in desktop PowerPoint"
                ) from error
            try:
                app = client.DispatchEx("PowerPoint.Application")
            except Exception as launch_error:
                hresult = getattr(launch_error, "hresult", None)
                if isinstance(hresult, int) and hresult & 0xFFFFFFFF == COM_SERVER_EXECUTION_FAILED:
                    raise PowerPointUnavailableError(
                        "Windows could not start desktop PowerPoint (0x80080005). "
                        "Open PowerPoint from the Start menu in this Windows session, "
                        "dismiss any startup dialogs, and retry."
                    ) from launch_error
                raise PowerPointUnavailableError(
                    f"could not open {presentation_path.name} in PowerPoint: {launch_error}"
                ) from launch_error

        presentation = None
        if presentation_path is None and active_slideshow is None:
            try:
                presentation = app.ActivePresentation
            except Exception as error:
                if _is_retryable_com_error(error):
                    raise
                raise PowerPointUnavailableError(
                    "open a presentation in desktop PowerPoint"
                ) from error
        elif presentation_path is not None:
            app.Visible = True
            presentation = PresentationController._find_or_open_presentation(
                app, presentation_path, action
            )

        slideshow_path = str(presentation_path or active_slideshow or presentation.FullName)

        if action == "start":
            try:
                view = PresentationController._find_slideshow_view(
                    app, slideshow_path
                )
                if view is not None:
                    view.State = POWERPOINT_RUNNING
                else:
                    if presentation is None:
                        presentation = app.ActivePresentation
                        if _presentation_key(presentation.FullName) != _presentation_key(slideshow_path):
                            raise RuntimeError("Switch to the original deck or select a PowerPoint file.")
                    presentation.SlideShowSettings.Run()
            except Exception as error:
                if _is_retryable_com_error(error):
                    raise
                raise RuntimeError(
                    f"PowerPoint could not start or resume the slideshow: {error}"
                ) from error
            return "PowerPoint presentation running", slideshow_path

        try:
            view = PresentationController._find_slideshow_view(app, slideshow_path)
            if view is None:
                raise RuntimeError(
                    "PowerPoint is connected, but no slideshow is running. "
                    "Use Start presentation first."
                )
            if action == "pause":
                if getattr(view, "State", POWERPOINT_RUNNING) != POWERPOINT_PAUSED:
                    view.State = POWERPOINT_PAUSED
                return "PowerPoint presentation paused", slideshow_path
            if action == "resume":
                view.State = POWERPOINT_RUNNING
                return "PowerPoint presentation resumed", slideshow_path
            if action == "end":
                view.Exit()
                return "PowerPoint presentation ended", slideshow_path
            if action == "position":
                return str(view.Slide.SlideIndex), slideshow_path
            if action.startswith("goto:"):
                number = int(action.removeprefix("goto:"))
                count = presentation.Slides.Count
                if view.State != POWERPOINT_RUNNING:
                    raise ValueError("Resume before issuing slide commands.")
                if not 1 <= number <= count:
                    raise ValueError(f"Choose a slide from 1 to {count}.")
                view.GotoSlide(number)
                return f"PowerPoint: slide {number}", slideshow_path
            if action in {"next", "previous", "strict_next", "strict_previous"}:
                # A paused or blacked-out slideshow ignores slide navigation, so
                # resume it first. This keeps voice/gesture "next" working after
                # a pause instead of silently doing nothing.
                if getattr(view, "State", POWERPOINT_RUNNING) != POWERPOINT_RUNNING:
                    if action.startswith("strict_"):
                        raise ValueError("Resume before issuing slide commands.")
                    view.State = POWERPOINT_RUNNING
                if action in {"next", "strict_next"}:
                    view.Next()
                    return "PowerPoint: next slide", slideshow_path
                view.Previous()
                return "PowerPoint: previous slide", slideshow_path
            raise ValueError(f"Unsupported presentation action: {action}")
        except (RuntimeError, ValueError):
            raise
        except Exception as error:
            if _is_retryable_com_error(error):
                raise
            raise RuntimeError(
                f"PowerPoint could not {action} the slideshow: {error}"
            ) from error

    @staticmethod
    def _find_or_open_presentation(app: Any, path: Path, action: str) -> Any:
        expected = _presentation_key(path)
        presentations = app.Presentations
        for index in range(1, presentations.Count + 1):
            candidate = presentations(index)
            actual = _presentation_key(candidate.FullName)
            if actual == expected:
                return candidate

        if action != "start":
            raise RuntimeError("The selected presentation is not open; start it first.")
        try:
            return presentations.Open(str(path), False, False, True)
        except Exception as error:
            if _is_retryable_com_error(error):
                raise
            raise RuntimeError(f"PowerPoint could not open {path.name}: {error}") from error

    @staticmethod
    def _find_slideshow_view(app: Any, path: str | Path) -> Any | None:
        windows = app.SlideShowWindows
        expected = _presentation_key(path)
        for index in range(1, windows.Count + 1):
            window = windows(index)
            actual = _presentation_key(window.Presentation.FullName)
            if actual == expected:
                return window.View
        return None


def _presentation_key(path: str | Path) -> str:
    return os.path.normcase(os.path.abspath(path))
