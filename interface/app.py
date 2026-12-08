import ctypes
import re
import sqlite3
import sys
import queue
import threading
import time
import tkinter as tk
from pathlib import Path
from tkinter import filedialog, messagebox, ttk
from typing import Any

import cv2
import numpy as np
from PIL import Image, ImageDraw, ImageOps, ImageTk

from interface.theme import ACCENT, BG, BORDER, HERO, MUTED, NAVY, PANEL, SURFACE, TEXT, configure_theme

from modules.authentication_pipeline import (
    AuthenticationPipeline,
    AuthenticationResult,
    gesture_matches_authenticated_presenter,
    is_authenticated_user,
)
from modules.face_authentication import FaceAuthenticator
from modules.permission_manager import PermissionManager
from modules.presentation_control import PresentationController
from modules.storage import (
    DuplicateEnrollmentError,
    ensure_directories,
    create_user,
    delete_user,
    get_user,
    list_users,
    load_settings,
    refresh_login_lock,
    record_login_outcome,
    recover_enrollment_drafts,
    purge_disabled_presenters,
    lock_presenter_workspace,
    save_settings,
    update_user,
    user_face_path,
    user_voice_path,
)
from modules.voice_commands import (
    VoiceCommandRecognizer,
)
from modules.voice_identification import (
    MIN_COMMAND_SPEECH_SECONDS,
    TARGET_SAMPLE_RATE,
    VOICE_TEMPLATE_VERSION,
    SpeakerVerifier,
    has_current_voice_template,
    has_voiced_content,
    record_audio,
    trim_recording_silence,
)
from modules.hand_gesture import HAND_CONNECTIONS, HandGestureRecognizer


WELCOME_ARTWORK = Path(__file__).with_name("assets") / "presentation-hero.jpg"
MIN_PRESENTER_SPEECH_SECONDS = 1.5
VOICE_SAMPLE_SENTENCE = "I am ready to start my presentation."


class CameraService:
    FRAME_MAX_AGE_SECONDS = 1.0

    def __init__(self, camera_index: int, preview_detector: Any = None) -> None:
        self.camera_index = camera_index
        self._preview_detector = preview_detector
        self._face_sample = (None, (), 0)
        self._face_sequence = 0
        self._lock = threading.Lock()
        self._latest: np.ndarray | None = None
        self._sequence = 0
        self._frame_captured_at = 0.0
        self._face_captured_at = 0.0
        self.error: str | None = None
        self._stop = threading.Event()
        self._thread = threading.Thread(target=self._run, daemon=True)
        self._thread.start()

    def _run(self) -> None:
        camera = None
        try:
            camera = cv2.VideoCapture(self.camera_index, cv2.CAP_DSHOW)
            if not camera.isOpened():
                self.error = f"Could not open webcam {self.camera_index}."
                return
            last_detection = float("-inf")
            while not self._stop.is_set():
                cycle_start = time.monotonic()
                ok, frame = camera.read()
                if (not ok or not isinstance(frame, np.ndarray) or frame.dtype != np.uint8
                        or frame.ndim != 3 or frame.shape[2] != 3 or not frame.size):
                    self.error = "Webcam stopped returning valid color frames."
                    self._invalidate_frames()
                    self._stop.wait(0.1)
                    continue
                self.error = None
                with self._lock:
                    self._latest = frame
                    self._sequence += 1
                    self._frame_captured_at = time.monotonic()
                now = time.monotonic()
                if self._preview_detector is not None and now - last_detection >= 0.18:
                    last_detection = now
                    try:
                        boxes = tuple(self._preview_detector(frame))
                    except (cv2.error, ValueError):
                        boxes = ()
                    with self._lock:
                        self._face_sequence += 1
                        self._face_sample = frame, boxes, self._face_sequence
                        self._face_captured_at = now
                if self._preview_detector is not None:
                    self._stop.wait(max(0.0, 0.08 - (time.monotonic() - cycle_start)))
        except Exception as error:
            self.error = f"Webcam error: {error}"
        finally:
            self._invalidate_frames()
            if camera is not None:
                camera.release()

    def _invalidate_frames(self) -> None:
        with self._lock:
            self._latest = None
            self._face_sample = (None, (), self._face_sequence)

    def latest(self) -> tuple[np.ndarray | None, int]:
        with self._lock:
            if time.monotonic() - self._frame_captured_at > self.FRAME_MAX_AGE_SECONDS:
                return None, self._sequence
            return (None if self._latest is None else self._latest.copy(), self._sequence)

    def face_sample(self) -> tuple[np.ndarray | None, tuple[tuple[int, int, int, int], ...], int]:
        # Published frames are immutable. Copy only when drawing the preview.
        with self._lock:
            if time.monotonic() - self._face_captured_at > self.FRAME_MAX_AGE_SECONDS:
                return None, (), self._face_sequence
            return self._face_sample

    def close(self) -> None:
        self._stop.set()

    def stopping(self) -> bool:
        return self._stop.is_set()

    def stopped(self) -> bool:
        return not self._thread.is_alive()


class TriSenseApp(tk.Tk):
    def __init__(self, settings: dict[str, Any] | None = None) -> None:
        super().__init__()
        ensure_directories()
        self.title("TriSense AI | Presentation Studio")
        self.geometry("1220x780")
        self.minsize(940, 680)
        self.configure(background=BG)
        self.settings = load_settings() if settings is None else settings
        self._camera_lock = threading.Lock()
        self.events: queue.Queue[tuple[str, Any]] = queue.Queue()
        self.camera: CameraService | None = None
        self.permissions = PermissionManager()
        self.controller = PresentationController()
        self.presentation_file_var = tk.StringVar(value="No PowerPoint selected")
        voice_model = self.settings.get("voice_command_model_path")
        self.voice_commands = VoiceCommandRecognizer(Path(voice_model).expanduser() if voice_model else None)
        self.speaker_verifier: SpeakerVerifier | None = None
        self.face_authenticator: FaceAuthenticator | None = None
        self.face_error: str | None = None
        try:
            self.face_authenticator = FaceAuthenticator(
                float(self.settings["face_distance_threshold"])
            )
        except Exception as error:
            self.face_error = str(error)
        self.pipeline = AuthenticationPipeline(
            self.face_authenticator, self._get_speaker_verifier
        )
        self.auth_result = AuthenticationResult()
        self.authenticated_user: dict[str, Any] | None = None
        self._session_voice_embedding: np.ndarray | None = None
        self.enrollment_user: dict[str, Any] | None = None
        self._created_profile_ids: set[str] = set()
        self.domain_var = tk.StringVar()
        self.role_var = tk.StringVar()
        self._control_stop = threading.Event()
        self._mode_request = 0
        self._mode_dialog = None
        self._slideshow_keys = (False, False)
        self._auth_stop = threading.Event()
        self._enrollment_stop = threading.Event()
        self._control_threads: list[threading.Thread] = []
        self._speaker_verifier_lock = threading.Lock()
        self.auth_button: ttk.Button | None = None
        self._auth_in_progress = False
        self._auth_worker: threading.Thread | None = None
        self._enrollment_worker: threading.Thread | None = None
        self._camera_photo: ImageTk.PhotoImage | None = None
        self._preview_label: ttk.Label | None = None
        self._camera_status_label: ttk.Label | None = None
        self._preview_surface: ttk.Frame | None = None
        self._preview_render_key: tuple[int, int, int] | None = None
        self._gesture_overlay: tuple[float, tuple[tuple[float, float], ...]] | None = None
        self.registration_status_label: ttk.Label | None = None
        self.face_enrollment_status: tk.StringVar | None = None
        self.voice_enrollment_status: tk.StringVar | None = None
        self.microphone_meter: ttk.Progressbar | None = None
        self.microphone_button: ttk.Button | None = None
        self.camera_preview_button: ttk.Button | None = None
        self.voice_wake_word_var: tk.StringVar | None = None
        self.voice_confidence_var: tk.StringVar | None = None
        self.push_to_talk_var: tk.BooleanVar | None = None
        self.control_mode: str | None = None
        self.control_mode_var: tk.StringVar | None = None
        self.app_status_var: tk.StringVar | None = None
        self._mic_enabled = False
        self._ptt_pressed = threading.Event()
        self._voice_listening = threading.Event()
        self._preview_visible = bool(
            self.settings.get("camera_preview_enabled", True)
        )
        self._last_voice_action = float("-inf")
        self.face_enrollment_button: ttk.Button | None = None
        self.voice_enrollment_button: ttk.Button | None = None
        self.existing_profile_var = tk.StringVar()
        self.existing_profile_lookup: dict[str, dict[str, Any]] = {}
        self.auth_profile_var = tk.StringVar()
        self.auth_profile_lookup: dict[str, dict[str, Any]] = {}
        self._camera_error_reported = False
        self._page = ""

        self._theme_images = configure_theme(self)
        self.protocol("WM_DELETE_WINDOW", self._close)
        self.bind("<FocusOut>", self._release_ptt_on_focus_loss)
        self.show_welcome()
        self.after(100, self._pump_events)
        self.after(80, self._refresh_camera)
        self.after(40, self._poll_powerpoint_keys)

    def _get_speaker_verifier(self) -> SpeakerVerifier:
        with self._speaker_verifier_lock:
            if self.speaker_verifier is None:
                self.speaker_verifier = SpeakerVerifier(
                    float(self.settings["voice_similarity_threshold"])
                )
            return self.speaker_verifier

    def _ensure_camera(self) -> CameraService:
        with self._camera_lock:
            if self.camera is None:
                detector = None
                if self.face_authenticator is not None and self._page in {
                    "New presenter registration", "Two-stage authentication",
                }:
                    detector = self.face_authenticator.detect_face_boxes
                self.camera = CameraService(int(self.settings["camera_index"]), preview_detector=detector)
            return self.camera

    def _latest_camera_frame(self) -> tuple[np.ndarray | None, int]:
        camera = self.camera
        return (None, 0) if camera is None else camera.latest()

    def _clear(
        self, title: str, subtitle: str = "", back_command: Any = None
    ) -> ttk.Frame:
        previous_page = self._page
        self.unbind_all("<MouseWheel>")
        for sequence in (
            "<m>",
            "<M>",
            "<Left>", "<Right>", "<Escape>",
            "<KeyPress-Control_L>",
            "<KeyRelease-Control_L>",
            "<KeyPress-Control_R>",
            "<KeyRelease-Control_R>",
        ):
            self.unbind(sequence)
        self._page = title
        self._auth_stop.set()
        self._enrollment_stop.set()
        if previous_page == "New presenter registration" and title != previous_page:
            self._cancel_enrollment_draft()
        self._auth_in_progress = False
        self.auth_button = None
        self.face_enrollment_status = None
        self.voice_enrollment_status = None
        self.face_enrollment_button = None
        self.voice_enrollment_button = None
        self.existing_profile_lookup = {}
        self.auth_profile_lookup = {}
        self._preview_label = None
        self._preview_surface = None
        self._preview_render_key = None
        self._camera_photo = None
        self._camera_status_label = None
        self.microphone_meter = None
        self.microphone_button = None
        self.camera_preview_button = None
        self.control_mode_var = None
        self.voice_wake_word_var = None
        self.voice_confidence_var = None
        self.push_to_talk_var = None
        self._stop_control_threads()
        self._voice_listening.clear()
        self._ptt_pressed.clear()
        if previous_page == "Presentation control":
            self.control_mode = None
        if title in {"New presenter registration", "Two-stage authentication"}:
            self._camera_error_reported = False
            self._prepare_auth_camera()
        for widget in self.winfo_children():
            widget.destroy()
        shell = ttk.Frame(self)
        shell.pack(fill="both", expand=True)
        sidebar = ttk.Frame(
            shell,
            style="Sidebar.TFrame",
            width=205,
            padding=(16, 24),
        )
        sidebar.pack(side="left", fill="y")
        sidebar.pack_propagate(False)

        brand = ttk.Frame(sidebar, style="Sidebar.TFrame")
        brand.pack(fill="x", pady=(0, 34))
        mark = tk.Canvas(brand, width=35, height=35, bg=NAVY, highlightthickness=0)
        mark.pack(side="left", padx=(0, 10))
        mark.create_oval(1, 1, 34, 34, fill="#203D35", outline="")
        mark.create_line(9, 22, 17, 10, 26, 22, 9, 22, fill=ACCENT, width=2, joinstyle="round")
        mark.create_oval(15, 19, 20, 24, fill=ACCENT, outline="")
        tk.Label(brand, text="TriSense AI", bg=NAVY, fg=TEXT,
                 font=("Segoe UI", 14, "bold")).pack(side="left")

        footer = ttk.Frame(sidebar, style="Sidebar.TFrame")
        footer.pack(side="bottom", fill="x")
        ttk.Separator(footer).pack(fill="x", pady=(0, 12))
        tk.Label(footer, text="Biometrics stored locally", bg=NAVY,
                 fg=MUTED, font=("Segoe UI", 9)).pack(anchor="w")

        control_available = (
            self.authenticated_user is not None
            and self.auth_result.overall_status == "Authorized"
        )
        navigation = (
            ("Overview", self.show_welcome, title == "Welcome to TriSense AI", True),
            (
                "Presenter setup",
                self.show_registration,
                title == "New presenter registration",
                True,
            ),
            (
                "Authentication",
                self.show_authentication,
                title in {"Two-stage authentication", "Choose domain and role"},
                True,
            ),
            (
                "Control room",
                self.show_control_dashboard,
                title == "Presentation control",
                control_available,
            ),
        )
        for label, command, active, enabled in navigation:
            background = "#243D36" if active else NAVY
            foreground = ACCENT if active else MUTED
            button = tk.Button(
                sidebar,
                text=label,
                command=command,
                state="normal" if enabled else "disabled",
                background=background,
                foreground=foreground,
                activebackground="#2F4B41" if active else SURFACE,
                activeforeground=TEXT,
                disabledforeground="#607077",
                relief="flat",
                borderwidth=0,
                highlightthickness=0,
                anchor="w",
                padx=12,
                pady=11,
                font=("Segoe UI", 9, "bold"),
                cursor="hand2" if enabled else "arrow",
            )
            button.pack(fill="x", pady=2)
            if enabled and not active:
                button.bind(
                    "<Enter>",
                    lambda _event, item=button: item.configure(background=SURFACE),
                )
                button.bind(
                    "<Leave>",
                    lambda _event, item=button: item.configure(background=NAVY),
                )

        divider = tk.Frame(shell, width=1, bg=BORDER)
        divider.pack(side="left", fill="y")
        main = ttk.Frame(shell, padding=(28, 22))
        main.pack(side="left", fill="both", expand=True)
        if back_command is not None:
            ttk.Button(main, text="Back to overview", command=back_command).pack(anchor="w", pady=(0, 9))
        if title == "Welcome to TriSense AI":
            ttk.Label(main, text="Overview", font=("Segoe UI", 15, "bold")).pack(anchor="w", pady=(0, 12))
        else:
            ttk.Label(main, text=title, style="Title.TLabel").pack(anchor="w", pady=(0, 4))
        if subtitle:
            ttk.Label(main, text=subtitle, style="Subtitle.TLabel", wraplength=850).pack(
                anchor="w", pady=(0, 18)
            )
        self.app_status_var = tk.StringVar(value="Ready")
        status_bar = ttk.Frame(main)
        status_bar.pack(side="bottom", fill="x", pady=(10, 0))
        ttk.Separator(status_bar).pack(fill="x")
        ttk.Label(
            status_bar,
            textvariable=self.app_status_var,
            style="Footer.TLabel",
        ).pack(fill="x")
        body = ttk.Frame(main)
        body.pack(fill="both", expand=True)
        return body

    def _card(self, parent: ttk.Frame, title: str) -> ttk.Frame:
        card = ttk.Frame(
            parent,
            style="Card.TFrame",
            padding=20,
        )
        ttk.Label(card, text=title, style="CardTitle.TLabel").pack(anchor="w", pady=(0, 10))
        return card

    def _camera_preview(self, parent: ttk.Frame, width: int = 480) -> ttk.Label:
        surface = ttk.Frame(parent, style="Panel.TFrame", width=min(width, 320),
                            height=245 if self._page == "Presentation control" else 200)
        surface.pack(fill="both", expand=True)
        surface.pack_propagate(False)
        label = ttk.Label(surface, text="Waiting for webcam", style="Preview.TLabel", anchor="center")
        label.place(x=0, y=0, relwidth=1, relheight=1)
        self._preview_surface = surface
        self._preview_label = label
        initial_status = (
            "Four gestures: palm=start, fist=pause, V sign=next, index point=previous."
            if self._page == "Presentation control"
            else "Face detector ready — align your face inside the guide."
        )
        self._camera_status_label = ttk.Label(
            parent,
            text=initial_status,
            style="PanelMuted.TLabel",
            wraplength=480,
        )
        self._camera_status_label.pack(anchor="w", pady=(8, 0))
        return label

    def show_welcome(self) -> None:
        body = self._clear("Welcome to TriSense AI")
        hero = tk.Canvas(body, bg=BG, height=290, highlightthickness=0)
        hero.pack(fill="both", expand=True, pady=(0, 16))

        try:
            with Image.open(WELCOME_ARTWORK) as source:
                artwork = source.convert("RGB")
        except OSError:
            artwork = None

        heading = hero.create_text(0, 0, text="Presentation\nStudio", anchor="nw",
                                   fill=TEXT, font=("Segoe UI", 36, "bold"))
        description = hero.create_text(
            0, 0, text="Control PowerPoint by gesture, voice, or keyboard and mouse.",
            anchor="nw", fill=MUTED, font=("Segoe UI", 11), width=310,
        )
        entry = ttk.Button(hero, text="Authenticate presenter", style="Accent.TButton",
                           command=self.show_authentication)
        entry_window = hero.create_window(0, 0, window=entry, anchor="nw")
        backdrop = hero.create_image(0, 0, anchor="nw")
        hero.tag_lower(backdrop)

        def draw(event: tk.Event) -> None:
            width, height = event.width, event.height
            if width < 2 or height < 2:
                return
            background = Image.new("RGB", (width, height), HERO)
            if artwork is not None:
                art_width = round(width * 0.76)
                visual = ImageOps.fit(artwork, (art_width, height), centering=(0.8, 0.5))
                fade = Image.linear_gradient("L").rotate(90).resize((round(art_width * 0.4), height))
                opacity = Image.new("L", visual.size, 255)
                opacity.paste(fade, (0, 0))
                background.paste(visual, (width - art_width, 0), opacity)
            mask = Image.new("L", (width, height))
            ImageDraw.Draw(mask).rounded_rectangle((0, 0, width - 1, height - 1), radius=18, fill=255)
            background.putalpha(mask)
            self._welcome_photo = ImageTk.PhotoImage(background, master=hero)
            hero.itemconfigure(backdrop, image=self._welcome_photo)
            top = max(22, (height - 244) // 2)
            hero.coords(heading, 27, top)
            hint_top = hero.bbox(heading)[3] + 10
            hero.coords(description, 29, hint_top)
            hero.coords(entry_window, 29, hero.bbox(description)[3] + 18)

        hero.bind("<Configure>", draw)
        cards = ttk.Frame(body)
        cards.pack(fill="x")
        for column in range(2):
            cards.columnconfigure(column, weight=1, uniform="welcome")

        presentation = self._welcome_card(cards, "PowerPoint file", "file", column=0)
        ttk.Label(presentation, textvariable=self.presentation_file_var, style="File.TLabel",
                  wraplength=270).pack(fill="x", pady=(0, 12))
        ttk.Button(presentation, text="Select PowerPoint file",
                   command=self.select_presentation_file).pack(anchor="w")

        profile = self._welcome_card(cards, "Presenter setup", "profile", column=1)
        ttk.Label(profile, text="Enroll your face and voice to create a local profile.",
                  style="PanelMuted.TLabel", wraplength=270).pack(anchor="w", pady=(2, 18))
        ttk.Button(profile, text="Register presenter", command=self.show_registration).pack(anchor="w")

    def _welcome_card(self, parent: ttk.Frame, title: str, icon: str, column: int) -> ttk.Frame:
        card = ttk.Frame(parent, style="Card.TFrame", padding=17)
        card.grid(row=0, column=column, sticky="nsew", padx=(0, 7) if column == 0 else (7, 0))
        header = ttk.Frame(card, style="Panel.TFrame")
        header.pack(fill="x", pady=(0, 12))
        glyph = tk.Canvas(header, width=34, height=34, bg=PANEL, highlightthickness=0)
        glyph.pack(side="left", padx=(0, 10))
        glyph.create_oval(1, 1, 33, 33, fill="#243832", outline="")
        if icon == "file":
            glyph.create_rectangle(9, 10, 25, 21, outline=ACCENT, width=2)
            glyph.create_line(17, 21, 17, 26, fill=ACCENT, width=2)
            glyph.create_line(12, 26, 22, 26, fill=ACCENT, width=2)
        else:
            glyph.create_oval(13, 8, 21, 16, outline=ACCENT, width=2)
            glyph.create_arc(9, 17, 25, 32, start=0, extent=180, style="arc", outline=ACCENT, width=2)
        ttk.Label(header, text=title, style="CardTitle.TLabel").pack(side="left")
        return card

    def select_presentation_file(self) -> None:
        selected = filedialog.askopenfilename(
            parent=self,
            title="Select a PowerPoint presentation",
            filetypes=(
                ("PowerPoint presentations", "*.pptx *.ppt"),
                ("All files", "*.*"),
            ),
        )
        if not selected:
            return
        try:
            path = self.controller.select_presentation(Path(selected))
        except (OSError, ValueError) as error:
            messagebox.showerror("Could not select presentation", str(error))
            return
        self.presentation_file_var.set(f"Selected: {path.name}")

    def show_registration(self) -> None:
        body = self._clear(
            "New presenter registration",
            "Create a local profile, then enroll face and speaker templates. No raw audio samples are saved.",
            back_command=self.show_welcome,
        )
        body.columnconfigure(0, weight=3, uniform="registration")
        body.columnconfigure(1, weight=2, uniform="registration")
        body.rowconfigure(0, weight=1)
        left = ttk.Frame(body)
        left.grid(row=0, column=0, sticky="nsew", padx=(0, 16))
        left.pack_propagate(False)
        right = self._card(body, "Webcam preview")
        right.grid(row=0, column=1, sticky="nsew")
        right.pack_propagate(False)
        self.registration_notice = ttk.Label(
            left,
            text="Select your existing profile if you already registered. "
                 "New registration requires both a new face and a new voice.",
            style="Muted.TLabel",
            wraplength=440,
        )
        self.registration_notice.pack(anchor="w", pady=(0, 8))
        self.registration_tabs = ttk.Notebook(left)
        self.registration_tabs.enable_traversal()
        self.registration_tabs.pack(fill="both", expand=True)
        form = ttk.Frame(self.registration_tabs, style="Panel.TFrame", padding=14)
        enrollment = ttk.Frame(self.registration_tabs, style="Panel.TFrame", padding=14)
        self.registration_tabs.add(form, text="1. Presenter profile")
        self.registration_tabs.add(enrollment, text="2. Face + Voice")
        self.enrollment_tab = enrollment
        ttk.Label(form, text="Presenter name", style="PanelMuted.TLabel").pack(anchor="w")
        name_entry = ttk.Entry(form, width=48)
        name_entry.pack(fill="x", pady=(5, 14))
        consent = tk.BooleanVar(value=False)
        ttk.Checkbutton(
            form,
            text="I consent to local storage of my face and voice biometric templates.",
            variable=consent,
        ).pack(anchor="w", pady=(0, 12))
        ttk.Button(
            form, text="Create local profile", style="Accent.TButton",
            command=lambda: self._create_profile(name_entry.get(), consent.get(), profile_status),
        ).pack(anchor="w")
        profile_status = ttk.Label(
            form, text="Create a profile or select an existing one below.",
            style="PanelMuted.TLabel", wraplength=420,
        )
        profile_status.pack(anchor="w", pady=(10, 0))
        self.registration_status_label = profile_status

        ttk.Separator(form).pack(fill="x", pady=12)
        ttk.Label(form, text="Continue an existing profile", style="PanelMuted.TLabel").pack(anchor="w")
        existing_row = ttk.Frame(form, style="Panel.TFrame")
        existing_row.pack(fill="x", pady=(5, 0))
        existing_users = list_users()
        self.existing_profile_lookup = {
            f"{user['name']} ({user['id'][:6]})": user for user in existing_users
        }
        existing_values = list(self.existing_profile_lookup)
        if existing_values:
            self.existing_profile_var.set(existing_values[-1])
        existing_box = ttk.Combobox(
            existing_row,
            textvariable=self.existing_profile_var,
            values=existing_values,
            state="readonly" if existing_values else "disabled",
        )
        existing_box.pack(side="left", fill="x", expand=True, padx=(0, 8))
        ttk.Button(
            existing_row,
            text="Use profile",
            command=self._use_existing_profile,
            state="normal" if existing_values else "disabled",
        ).pack(side="left")
        ttk.Label(
            enrollment,
            text="Enroll both biometrics for the selected profile. Raw voice recordings are discarded.",
            style="PanelMuted.TLabel",
            wraplength=430,
        ).pack(anchor="w", pady=(4, 14))
        self.face_enrollment_status = tk.StringVar(value="Face: not enrolled")
        self.voice_enrollment_status = tk.StringVar(value="Voice: not enrolled")
        self.voice_enrollment_phrase = tk.StringVar()
        ttk.Label(enrollment, textvariable=self.face_enrollment_status,
                  style="PanelMuted.TLabel", wraplength=400).pack(
            anchor="w", pady=(0, 7)
        )
        self.face_enrollment_button = ttk.Button(
            enrollment, text="Capture face samples",
            command=self._enroll_face,
        )
        self.face_enrollment_button.pack(fill="x", pady=(0, 8))
        ttk.Label(enrollment, textvariable=self.voice_enrollment_status,
                  style="PanelMuted.TLabel", wraplength=420).pack(
            anchor="w", pady=(2, 7)
        )
        ttk.Label(
            enrollment, textvariable=self.voice_enrollment_phrase,
            style="Panel.TLabel", font=("Segoe UI", 13, "bold"), wraplength=420,
        ).pack(anchor="w", pady=(0, 5))
        self.voice_enrollment_button = ttk.Button(
            enrollment, text="Enroll / re-enroll voice (3 samples)",
            command=self._enroll_voice,
        )
        self.voice_enrollment_button.pack(fill="x")
        ttk.Label(
            enrollment,
            text=f"Face: fit your face inside the camera guide; {self.settings['face_samples_required']} samples are collected.\n"
                 "Voice: read the displayed sentence during each recording.",
            style="PanelMuted.TLabel",
            wraplength=420,
        ).pack(anchor="w", pady=(16, 0))
        self._refresh_enrollment_status()
        if self.enrollment_user is not None:
            self.registration_tabs.select(enrollment)
        self._camera_preview(right)

    def _discard_draft(self, user_id: str) -> bool:
        user = get_user(user_id)
        if user is None or not user.get("enrollment_draft"):
            return False
        if not delete_user(user_id, draft_only=True):
            return False
        self._created_profile_ids.discard(user_id)
        return True

    def _cancel_enrollment_draft(self) -> None:
        profile = self.enrollment_user
        if profile is None or profile["id"] not in self._created_profile_ids:
            return
        user_id = profile["id"]
        self.enrollment_user = None
        worker = self._enrollment_worker
        if worker is not None and worker.is_alive():
            def clean_after_capture() -> None:
                worker.join()
                self._discard_draft(user_id)
            threading.Thread(target=clean_after_capture, daemon=True).start()
        else:
            self._discard_draft(user_id)

    def _remove_rejected_new_profile(self, user_id: str, message: str) -> str | None:
        if user_id not in self._created_profile_ids:
            return None
        try:
            if not delete_user(user_id, draft_only=True):
                return None
        except Exception as error:
            return f" Profile cleanup failed: {error}"
        self._created_profile_ids.discard(user_id)
        self.events.put(("duplicate_profile_removed", (user_id, message)))
        return None

    def _use_existing_profile(self) -> None:
        profile = self.existing_profile_lookup.get(self.existing_profile_var.get())
        if profile is None:
            messagebox.showwarning("Select a profile", "Choose a saved presenter profile first.")
            return
        if not self._may_manage_profile(profile):
            messagebox.showerror("Access denied", "Authenticate as this presenter before changing the profile.")
            return
        if self._enrollment_worker is not None and self._enrollment_worker.is_alive():
            messagebox.showinfo("Enrollment in progress", "Wait for the current capture to finish.", parent=self)
            return
        if self.enrollment_user is not None and self.enrollment_user["id"] != profile["id"]:
            self._discard_draft(self.enrollment_user["id"])
        self.enrollment_user = profile
        if self.registration_status_label is not None:
            self.registration_status_label.configure(
                text=f"Selected saved profile: {profile['name']} ({profile['id'][:6]})."
            )
        self._refresh_enrollment_status()
        if hasattr(self, "enrollment_tab"):
            self.registration_tabs.select(self.enrollment_tab)

    def _may_manage_profile(self, profile: dict[str, Any]) -> bool:
        if profile.get("enrollment_draft"):
            return (profile["id"] in self._created_profile_ids
                    and time.time() < profile.get("recovery_expires", float("inf")))
        return (
            is_authenticated_user(self.auth_result, self.authenticated_user)
            and self.authenticated_user["id"] == profile["id"]
        )

    def _finish_enrollment_if_ready(self, user: dict[str, Any]) -> None:
        if not user.get("face_enrolled") or not user.get("voice_enrolled"):
            return
        self._created_profile_ids.discard(user["id"])

    def _refresh_enrollment_status(self) -> None:
        user = self.enrollment_user
        if user is None:
            return
        user = get_user(user["id"])
        if user is None:
            if self.face_enrollment_status is not None:
                self.face_enrollment_status.set("Face: profile not found")
            if self.voice_enrollment_status is not None:
                self.voice_enrollment_status.set("Voice: profile not found")
            return
        self.enrollment_user = user
        template_id = user.get("template_id", user["id"])
        face_complete = user.get("face_enrolled", False) and user_face_path(template_id).is_file()
        voice_complete = user.get("voice_enrolled", False) and user_voice_path(template_id).is_file()
        if self.face_enrollment_status is not None:
            self.face_enrollment_status.set(
                "Face: ENROLLED ✓" if face_complete else "Face: NOT ENROLLED"
            )
        if self.voice_enrollment_status is not None:
            if not voice_complete:
                voice_message = "Voice: NOT ENROLLED"
            elif not has_current_voice_template(user):
                voice_message = "Voice: ENROLLED — re-enroll after voice update"
            else:
                voice_message = "Voice: ENROLLED ✓"
            self.voice_enrollment_status.set(voice_message)

    def _create_profile(self, name: str, consent: bool, label: ttk.Label) -> None:
        if not consent:
            messagebox.showwarning("Consent required", "Consent is required before biometric enrollment.")
            return
        try:
            if self._enrollment_worker is not None and self._enrollment_worker.is_alive():
                raise ValueError("Wait for enrollment to finish before starting another profile.")
            if self.enrollment_user is not None:
                self._discard_draft(self.enrollment_user["id"])
            self.enrollment_user = create_user(name, consent_given=consent, enrollment_draft=True)
            self._created_profile_ids.add(self.enrollment_user["id"])
            self.registration_notice.configure(
                text="New registration requires both a new face and a new voice.",
                foreground=MUTED,
            )
            if self.face_enrollment_button is not None:
                self.face_enrollment_button.configure(state="normal")
            if self.voice_enrollment_button is not None:
                self.voice_enrollment_button.configure(state="normal")
            label.configure(text=f"Enrollment started for {name}. The profile is saved after both checks.")
            choices = list_users()
            self.existing_profile_lookup = {
                f"{user['name']} ({user['id'][:6]})": user for user in choices
            }
            if self.existing_profile_lookup:
                self.existing_profile_var.set(list(self.existing_profile_lookup)[-1])
            self._refresh_enrollment_status()
            if hasattr(self, "enrollment_tab"):
                self.registration_tabs.select(self.enrollment_tab)
        except Exception as error:
            messagebox.showerror("Could not create profile", str(error))

    def _capture_login_voice(self, stop: threading.Event) -> np.ndarray | None:
        self.events.put(("auth_message", f"Get ready. You can say: {VOICE_SAMPLE_SENTENCE}"))
        if stop.wait(1.0):
            return None
        self.events.put(("auth_message", f"Recording now. Example: {VOICE_SAMPLE_SENTENCE}"))
        audio = record_audio(4.0)
        if stop.is_set():
            return None
        speech = trim_recording_silence(audio)
        if speech.size < TARGET_SAMPLE_RATE * MIN_PRESENTER_SPEECH_SECONDS or not has_voiced_content(speech):
            raise TimeoutError("Recording too short or unclear. Speak for about three seconds after Recording now.")
        return speech

    def _capture_voice_sample(self, label: str) -> np.ndarray | None:
        self.events.put(("voice_enrollment_progress", f"{label} Get ready to speak."))
        if self._enrollment_stop.wait(0.8):
            return None
        self.events.put(("voice_enrollment_progress", f"{label} Recording now. Read the sentence below."))
        audio = record_audio(3.5)
        if self._enrollment_stop.is_set():
            return None
        speech = trim_recording_silence(audio)
        if speech.size < TARGET_SAMPLE_RATE * MIN_PRESENTER_SPEECH_SECONDS or not has_voiced_content(speech):
            raise TimeoutError("Recording too short or unclear. Say the full sentence after Recording now.")
        return audio

    def _enroll_face(self) -> None:
        if self.enrollment_user is None:
            messagebox.showwarning("Select a profile", "Create or select a presenter profile first.")
            return
        if self.face_authenticator is None:
            messagebox.showerror("Face recognition unavailable", self.face_error or "OpenCV face module unavailable.")
            return
        user = self.enrollment_user
        if not self._may_manage_profile(user):
            messagebox.showerror("Access denied", "Authenticate as this presenter before changing the profile.")
            return
        if self._enrollment_worker is not None and self._enrollment_worker.is_alive():
            messagebox.showinfo("Enrollment in progress", "Wait for the current capture to finish.", parent=self)
            return
        if self._auth_worker is not None and self._auth_worker.is_alive():
            messagebox.showinfo("Login in progress", "Wait for the previous capture to finish.", parent=self)
            return
        self._enrollment_stop.clear()
        if self.face_enrollment_button is not None:
            self.face_enrollment_button.configure(state="disabled")
        if self.face_enrollment_status is not None:
            self.face_enrollment_status.set(
                f"Face: detecting samples (0/{self.settings['face_samples_required']}) — look at camera, move slowly."
            )

        def work() -> None:
            try:
                frames: list[np.ndarray] = []
                required = int(self.settings["face_samples_required"])
                frame = self._wait_for_single_face(self._enrollment_stop)
                if self._enrollment_stop.is_set():
                    return
                if frame is None:
                    raise TimeoutError("No single face was detected within 5 seconds. Look at the camera and retry.")
                self.events.put(("face_enrollment_instruction", "Checking face against saved profiles..."))
                if self.face_authenticator.find_duplicate([frame], exclude_user_id=user["id"]):
                    raise DuplicateEnrollmentError()
                frames.append(frame)
                deadline = time.monotonic() + max(5, required * 0.6)
                last_frame = frame
                while (
                    time.monotonic() < deadline
                    and len(frames) < required
                    and not self._enrollment_stop.is_set()
                ):
                    camera = self.camera
                    if camera is not None:
                        frame, boxes, _ = camera.face_sample()
                        if frame is not None and frame is not last_frame and len(boxes) == 1:
                            frames.append(frame)
                            last_frame = frame
                            self.events.put(("face_enrollment_progress", len(frames)))
                    self._enrollment_stop.wait(0.18)
                if self._enrollment_stop.is_set():
                    return
                self.events.put(("face_enrollment_instruction", "Checking face against saved profiles..."))
                count = self.face_authenticator.enroll(
                    user.get("template_id", user["id"]),
                    frames,
                    required,
                    previous_template=user.get("recovery_previous_template"),
                )
                if self._enrollment_stop.is_set():
                    return
                updated_user = update_user(user["id"], face_enrolled=True)
                self._finish_enrollment_if_ready(updated_user)
                self.events.put(("face_enrollment_complete", f"Face: ENROLLED ✓ ({count} samples saved)"))
            except DuplicateEnrollmentError:
                message = "Face already registered. Use your existing profile. A second ID cannot be created for the same face."
                cleanup_error = self._remove_rejected_new_profile(user["id"], message)
                if cleanup_error:
                    message = f"{message} —{cleanup_error}"
                self.events.put(("face_enrollment_failed", message))
            except Exception as error:
                self.events.put(("face_enrollment_failed", f"Face: NOT ENROLLED — {error}"))

        self._enrollment_worker = threading.Thread(target=work, daemon=True)
        self._enrollment_worker.start()

    def _enroll_voice(self) -> None:
        if self.enrollment_user is None:
            messagebox.showwarning("Select a profile", "Create or select a presenter profile first.")
            return
        user = self.enrollment_user
        if not self._may_manage_profile(user):
            messagebox.showerror("Access denied", "Authenticate as this presenter before changing the profile.")
            return
        if self._enrollment_worker is not None and self._enrollment_worker.is_alive():
            messagebox.showinfo("Enrollment in progress", "Wait for the current capture to finish.", parent=self)
            return
        if self._auth_worker is not None and self._auth_worker.is_alive():
            messagebox.showinfo("Login in progress", "Wait for the previous capture to finish.", parent=self)
            return
        self._enrollment_stop.clear()
        if self.voice_enrollment_button is not None:
            self.voice_enrollment_button.configure(state="disabled")
        if self.voice_enrollment_status is not None:
            self.voice_enrollment_status.set("Voice: getting ready to record...")

        def work() -> None:
            recordings = []
            try:
                self.events.put(("voice_enrollment_phrase", VOICE_SAMPLE_SENTENCE))
                for sample in range(1, 4):
                    for attempt in range(2):
                        if self._enrollment_stop.is_set():
                            return
                        label = f"Sample {sample}/3." if attempt == 0 else f"Retry sample {sample}/3."
                        try:
                            audio = self._capture_voice_sample(label)
                        except TimeoutError:
                            if attempt == 1:
                                raise
                            continue
                        if audio is None:
                            return
                        recordings.append(audio)
                        break
                if self._enrollment_stop.is_set():
                    return
                self.events.put(("voice_enrollment_phrase", ""))
                self.events.put(("voice_enrollment_progress", "Loading speaker model for the duplicate check..."))
                verifier = self._get_speaker_verifier()
                verifier.prepare()
                if self._enrollment_stop.is_set():
                    return
                self.events.put(("voice_enrollment_progress", "Checking voice against saved profiles..."))
                verifier.enroll(
                    user.get("template_id", user["id"]), recordings,
                    minimum_duration_seconds=MIN_PRESENTER_SPEECH_SECONDS,
                    previous_template=user.get("recovery_previous_template"),
                )
                if self._enrollment_stop.is_set():
                    return
                updated_user = update_user(
                    user["id"],
                    voice_enrolled=True,
                    voice_template_version=VOICE_TEMPLATE_VERSION,
                )
                self._finish_enrollment_if_ready(updated_user)
                self.events.put((
                    "voice_enrollment_complete",
                    "Voice: ENROLLED ✓ (speaker profile saved; recordings discarded)",
                ))
            except DuplicateEnrollmentError:
                message = "Voice already registered. Use your existing profile. A second ID cannot be created for the same voice."
                cleanup_error = self._remove_rejected_new_profile(user["id"], message)
                if cleanup_error:
                    message = f"{message} —{cleanup_error}"
                self.events.put(("voice_enrollment_failed", message))
            except Exception as error:
                self.events.put(("voice_enrollment_failed", f"Voice: NOT ENROLLED — {error}"))

        self._enrollment_worker = threading.Thread(target=work, daemon=True)
        self._enrollment_worker.start()

    def show_authentication(self) -> None:
        self.auth_result = AuthenticationResult()
        body = self._clear(
            "Two-stage authentication",
            "Face is checked first. Only a verified face proceeds to speaker verification.",
            back_command=self.show_welcome,
        )
        body.columnconfigure(0, weight=1)
        body.columnconfigure(1, minsize=326)
        body.rowconfigure(0, weight=1)
        left = self._card(body, "Live webcam")
        left.grid(row=0, column=0, sticky="nsew", padx=(0, 16))
        right = self._card(body, "Authenticate presenter")
        right.grid(row=0, column=1, sticky="nsew")
        right.pack_propagate(False)
        self.auth_preview_hint = tk.StringVar(value="Select your saved profile and begin authentication.")
        ttk.Label(left, textvariable=self.auth_preview_hint, style="Status.TLabel",
                  wraplength=350, justify="left").pack(fill="x", pady=(0, 8))
        self._camera_preview(left)
        self.face_status = tk.StringVar(value="Pending")
        self.voice_status = tk.StringVar(value="Pending")
        self.overall_status = tk.StringVar(value="Access Denied")
        self.presenter_status = tk.StringVar(value="No presenter verified")
        enrolled_users = [
            user for user in list_users()
            if user.get("face_enrolled")
            and user.get("voice_enrolled")
            and not user.get("enrollment_draft")
            and user_face_path(user.get("template_id", user["id"])).is_file()
            and user_voice_path(user.get("template_id", user["id"])).is_file()
        ]
        self.auth_profile_lookup = {
            f"{user['name']} ({user['id'][:6]})": user for user in enrolled_users
        }
        ttk.Label(right, text="Presenter profile", style="PanelMuted.TLabel").pack(
            anchor="w", pady=(8, 2)
        )
        if self.auth_profile_var.get() not in self.auth_profile_lookup:
            self.auth_profile_var.set(next(iter(self.auth_profile_lookup), ""))
        self.auth_profile_box = ttk.Combobox(
            right,
            textvariable=self.auth_profile_var,
            values=list(self.auth_profile_lookup),
            state="readonly" if enrolled_users else "disabled",
        )
        self.auth_profile_box.pack(fill="x", pady=(0, 8))
        self.auth_profile_box.bind(
            "<<ComboboxSelected>>", self._refresh_auth_profile_readiness
        )
        self.auth_message = ttk.Label(
            right,
            text="Choose your enrolled profile. Look at the camera, then speak in your normal voice.",
            style="PanelMuted.TLabel",
            wraplength=300,
        )
        self.auth_button = ttk.Button(
            right, text="Begin authentication", style="Accent.TButton",
            command=self._begin_authentication,
            state="normal" if enrolled_users else "disabled",
        )
        self.auth_button.pack(fill="x", pady=(0, 10))
        self.auth_message.pack(fill="x", pady=(0, 12))
        ttk.Separator(right).pack(fill="x", pady=(0, 8))
        statuses = ttk.Frame(right, style="Panel.TFrame")
        statuses.pack(fill="x")
        for row, (title, variable) in enumerate((
            ("Face", self.face_status),
            ("Voice", self.voice_status),
            ("Access", self.overall_status),
            ("Presenter", self.presenter_status),
        )):
            ttk.Label(statuses, text=title, style="PanelMuted.TLabel").grid(
                row=row, column=0, sticky="nw", padx=(0, 12), pady=3,
            )
            ttk.Label(statuses, textvariable=variable, style="Panel.TLabel", wraplength=185).grid(
                row=row, column=1, sticky="nw", pady=3,
            )
        if not enrolled_users:
            self.auth_message.configure(
                text="No complete face + voice profile found. Enroll both biometrics first."
            )
        else:
            self._refresh_auth_profile_readiness()

    def _refresh_auth_profile_readiness(self, _event: Any = None) -> None:
        if self._auth_in_progress:
            return
        user = self.auth_profile_lookup.get(self.auth_profile_var.get())
        if user is None:
            self.auth_button.configure(state="disabled")
            return
        if not has_current_voice_template(user):
            self.auth_message.configure(
                text=(
                    "MIC NOT STARTED — this profile's voice sample needs re-enrollment. "
                    "This account cannot sign in with its saved voice template."
                )
            )
            self.auth_button.configure(
                text="Authentication unavailable",
                state="disabled",
            )
            return
        self.auth_message.configure(
            text=(
                "Keep one face visible and look straight at the camera. "
                "The microphone starts after your face is verified."
            )
        )
        self.auth_button.configure(
            text="Begin authentication",
            command=self._begin_authentication,
            state="normal",
        )

    def _begin_authentication(self) -> None:
        if self._auth_in_progress:
            return
        if self.face_authenticator is None:
            self.face_status.set("Failed")
            self.auth_message.configure(text=self.face_error or "Face recognition is not available.")
            return
        selected_user = self.auth_profile_lookup.get(self.auth_profile_var.get())
        if selected_user is None:
            self.auth_message.configure(
                text="No complete face + voice profile selected. Enroll both samples first."
            )
            return
        if not has_current_voice_template(selected_user):
            self._refresh_auth_profile_readiness()
            return
        if any(worker is not None and worker.is_alive() for worker in (
            self._auth_worker, self._enrollment_worker,
        )):
            self.auth_message.configure(text="The previous capture is ending. Please retry in a moment.")
            return
        self.auth_result = AuthenticationResult()
        self.authenticated_user = None
        self._session_voice_embedding = None
        self.face_status.set("Pending")
        self.voice_status.set("Pending")
        self.overall_status.set("Access Denied")
        self.presenter_status.set("No presenter verified")
        self.auth_message.configure(text="Waiting for a fresh camera frame...")
        self.auth_preview_hint.set("Look straight at the camera and keep one face in view.")
        self._auth_stop.clear()
        self._auth_in_progress = True
        if self.auth_button is not None:
            self.auth_button.configure(text="Verifying...", state="disabled")
        self._auth_worker = threading.Thread(
            target=self._authenticate, args=(selected_user["id"],), daemon=True
        )
        self._auth_worker.start()

    def _wait_for_single_face(self, stop: threading.Event) -> np.ndarray | None:
        deadline = time.monotonic() + 5
        last_camera = self.camera
        last_sequence = last_camera.face_sample()[2] if last_camera is not None else 0
        while not stop.is_set() and time.monotonic() < deadline:
            camera = self.camera
            if camera is not None and not camera.stopping():
                if camera.error:
                    raise RuntimeError(f"{camera.error} Check your camera connection and permissions.")
                frame, boxes, sequence = camera.face_sample()
                if frame is not None and len(boxes) == 1 and (
                    camera is not last_camera or sequence != last_sequence
                ):
                    return frame
            stop.wait(0.05)
        return None

    def _authenticate(self, selected_user_id: str) -> None:
        result = AuthenticationResult()
        stop = self._auth_stop
        should_count_failure = False
        try:
            user = get_user(selected_user_id)
            if not user or user.get("enrollment_draft") or not user.get("face_enrolled") or not user.get("voice_enrolled"):
                raise ValueError("No complete presenter profile is registered for this account.")
            if "disabled_at" in user:
                raise PermissionError("This presenter account is disabled.")
            remaining = refresh_login_lock(selected_user_id)
            if remaining:
                raise ValueError(f"Account locked. Try again in {remaining} seconds.")
            if not has_current_voice_template(user):
                raise ValueError("Re-enroll this profile's voice sample before authenticating.")

            frame = self._wait_for_single_face(stop)
            if stop.is_set():
                return
            if frame is None:
                raise TimeoutError("No single face was detected within 5 seconds. Face the camera and try again.")
            self.events.put(("auth_message", "Matching the camera frame to the saved face profile..."))
            face = self.pipeline.verify_face(frame, user_id=selected_user_id)
            if face.get("status") != "verified" or face.get("user_id") != selected_user_id:
                should_count_failure = face.get("status") == "failed"
                raise ValueError("Face did not match the selected presenter. Voice verification was skipped.")

            result.face_status = "Verified"
            result.presenter_name = face["name"]
            result.user_id = selected_user_id
            self.events.put(("face_verified", AuthenticationResult(
                face_status="Verified", presenter_name=result.presenter_name, user_id=selected_user_id,
            )))
            self.events.put(("auth_message", "Face verified. Loading speaker model..."))
            verifier = self._get_speaker_verifier()
            verifier.prepare()
            if stop.is_set():
                return
            audio = self._capture_login_voice(stop)
            if audio is None:
                return
            self.events.put(("auth_message", "Checking voice against the selected profile..."))
            voice = verifier.verify(
                user.get("template_id", selected_user_id), audio,
                minimum_duration_seconds=MIN_PRESENTER_SPEECH_SECONDS,
            )
            if stop.is_set():
                return
            if voice["status"] != "verified":
                should_count_failure = True
                raise ValueError(
                    "The recording did not match the saved voice. If this keeps happening, "
                    "re-enroll voice on this existing profile using full sentences."
                )

            remaining = record_login_outcome(selected_user_id, verified=True)
            if remaining:
                raise ValueError(f"Account locked. Try again in {remaining} seconds.")
            self._session_voice_embedding = voice.get("embedding")
            result.voice_status = "Verified"
            result.overall_status = "Authorized"
        except Exception as error:
            if stop.is_set():
                return
            if result.face_status == "Verified":
                result.voice_status = "Failed"
            else:
                result.face_status = "Timed out" if isinstance(error, TimeoutError) else "Failed"
            result.reason = str(error)
            if should_count_failure:
                try:
                    remaining = record_login_outcome(selected_user_id, verified=False)
                    if remaining:
                        result.reason += f" Account locked for {remaining} seconds."
                except (KeyError, OSError, sqlite3.Error) as storage_error:
                    result.reason += f" Could not save the login attempt. {storage_error}"
        if not stop.is_set():
            self.events.put(("authentication", result))

    def show_domain_selection(self) -> None:
        body = self._clear(
            "Choose domain and role",
            "Your selection loads the matching command permissions from database/permissions.json.",
        )
        card = self._card(body, "Presenter permission profile")
        card.pack(anchor="nw", fill="x", pady=(12, 14))
        ttk.Label(card, text="Domain", style="PanelMuted.TLabel").pack(anchor="w")
        domain_box = ttk.Combobox(card, textvariable=self.domain_var, values=self.permissions.domains(), state="readonly")
        domain_box.pack(fill="x", pady=(5, 14))
        ttk.Label(card, text="Role", style="PanelMuted.TLabel").pack(anchor="w")
        role_box = ttk.Combobox(card, textvariable=self.role_var, state="readonly")
        role_box.pack(fill="x", pady=(5, 14))

        def update_roles(_event: Any = None) -> None:
            roles = self.permissions.roles(self.domain_var.get())
            role_box.configure(values=roles)
            self.role_var.set(roles[0] if roles else "")

        domain_box.bind("<<ComboboxSelected>>", update_roles)
        if self.permissions.domains():
            self.domain_var.set(self.permissions.domains()[0])
            update_roles()
        ttk.Button(
            card, text="Apply permission profile", style="Accent.TButton",
            command=self._apply_domain_role,
        ).pack(anchor="w")
        self.permission_summary = ttk.Label(card, text="", style="PanelMuted.TLabel", wraplength=850)
        self.permission_summary.pack(anchor="w", pady=(12, 0))

    def _apply_domain_role(self) -> None:
        if self.authenticated_user is None:
            messagebox.showerror("Access denied", "Authenticate both biometrics before selecting a control profile.")
            self.show_welcome()
            return
        domain, role = self.domain_var.get(), self.role_var.get()
        try:
            profile = self.permissions.profile(domain, role)
            updated = update_user(self.authenticated_user["id"], domain=domain, role=role)
            self.authenticated_user = updated
            self.permission_summary.configure(
                text=f"Enabled gestures: {', '.join(profile['gestures'])}. "
                     f"Enabled voice commands: {', '.join(profile['voice_commands'])}."
            )
            self.after(600, self.show_control_dashboard)
        except Exception as error:
            messagebox.showerror("Permission profile error", str(error))

    def show_control_dashboard(self) -> None:
        user = self.authenticated_user
        if user is None or self.auth_result.overall_status != "Authorized":
            self.show_welcome()
            return
        body = self._clear(
            "Presentation control",
            "Start a slideshow, then manage your input mode and device settings.",
        )
        scroll_area = ttk.Frame(body)
        scroll_area.pack(fill="both", expand=True)
        dashboard_canvas = tk.Canvas(
            scroll_area,
            background=BG,
            highlightthickness=0,
            borderwidth=0,
        )
        dashboard_scrollbar = ttk.Scrollbar(
            scroll_area,
            orient="vertical",
            command=dashboard_canvas.yview,
        )
        dashboard_canvas.configure(yscrollcommand=dashboard_scrollbar.set)
        dashboard_scrollbar.pack(side="right", fill="y")
        dashboard_canvas.pack(side="left", fill="both", expand=True)
        body = ttk.Frame(dashboard_canvas)
        dashboard_window = dashboard_canvas.create_window(
            (0, 0), window=body, anchor="nw"
        )
        body.bind(
            "<Configure>",
            lambda _event: dashboard_canvas.configure(
                scrollregion=dashboard_canvas.bbox("all")
            ),
        )
        dashboard_canvas.bind(
            "<Configure>",
            lambda event: dashboard_canvas.itemconfigure(
                dashboard_window, width=event.width
            ),
        )
        dashboard_canvas.bind_all(
            "<MouseWheel>",
            lambda event: dashboard_canvas.yview_scroll(
                -1 if event.delta > 0 else 1, "units"
            ),
        )
        left = ttk.Frame(body)
        right = ttk.Frame(body)
        body.columnconfigure(0, weight=3, uniform="dashboard")
        body.columnconfigure(1, weight=2, uniform="dashboard")
        left.grid(row=0, column=0, sticky="new", padx=(0, 12))
        right.grid(row=0, column=1, sticky="new")
        camera_card = self._card(left, "Gesture control")
        camera_card.pack(fill="both", expand=True)
        self.camera_preview_button = ttk.Button(
            camera_card,
            text="Hide camera preview" if self._preview_visible else "Show camera preview",
            command=self._toggle_camera_preview,
        )
        self.camera_preview_button.pack(anchor="e", pady=(0, 8))
        self._camera_preview(camera_card)
        if not self._preview_visible:
            self._preview_surface.pack_forget()
        self.gesture_var = tk.StringVar(value="Waiting for gesture")
        ttk.Label(camera_card, textvariable=self.gesture_var, style="Status.TLabel",
                  wraplength=345).pack(fill="x", pady=(8, 6))
        self.gesture_meter = ttk.Progressbar(camera_card, maximum=100, mode="determinate")
        self.gesture_meter.pack(fill="x", pady=(0, 12))
        guide = ttk.Frame(camera_card, style="Panel.TFrame")
        guide.pack(fill="x")
        for index, (pose, action) in enumerate((
            ("Open palm / thumbs up", "Start"), ("Closed fist", "Pause"),
            ("V sign", "Next slide"), ("Index point", "Previous slide"),
        )):
            column = index % 2
            guide.columnconfigure(column, weight=1, uniform="gesture-guide")
            ttk.Label(guide, text=f"{pose}  /  {action}", style="File.TLabel",
                      wraplength=145).grid(row=index // 2, column=column, sticky="nsew",
                                           padx=(0, 4) if column == 0 else (4, 0), pady=(0, 5))

        details = self._card(left, "Presenter")
        details.pack(fill="x", pady=(12, 0))
        ttk.Label(details, text=user["name"], style="Panel.TLabel", font=("Segoe UI", 16, "bold")).pack(anchor="w")
        ttk.Label(details, text=f"Profile ID: {user['id'][:6]}", style="PanelMuted.TLabel").pack(anchor="w", pady=(2, 0))
        ttk.Label(details, text=f"{user.get('domain')} • {user.get('role')}", style="PanelMuted.TLabel").pack(anchor="w", pady=(4, 0))
        ttk.Label(details, text="Face and voice verified", style="Verified.TLabel").pack(anchor="w", pady=(10, 0))
        ttk.Button(details, text="Manage presenter profile", command=self.show_registration).pack(anchor="w")

        controls = self._card(right, "Presentation")
        controls.pack(fill="x", pady=(0, 12))
        self.presentation_var = tk.StringVar(value=self.controller.status)
        self.presentation_mode_var = tk.StringVar(value=self.controller.mode)
        self.control_mode_var = tk.StringVar(value="Mode: Not selected")
        ttk.Label(
            controls,
            textvariable=self.control_mode_var,
            style="Status.TLabel",
        ).pack(anchor="w", pady=(0, 8))
        ttk.Button(
            controls,
            text="Change mode  (M)",
            command=self._change_control_mode,
        ).pack(fill="x", pady=(0, 8))
        ttk.Label(
            controls,
            textvariable=self.presentation_file_var,
            style="PanelMuted.TLabel",
            wraplength=340,
        ).pack(anchor="w", pady=(0, 8))
        ttk.Label(controls, textvariable=self.presentation_var, style="Panel.TLabel").pack(anchor="w")
        ttk.Label(controls, textvariable=self.presentation_mode_var, style="PanelMuted.TLabel", wraplength=340).pack(anchor="w", pady=(2, 10))
        ttk.Button(controls, text="Start presentation", style="Accent.TButton", command=lambda: self._change_control_mode(start=True)).pack(fill="x", pady=(0, 6))
        command_row = ttk.Frame(controls, style="Panel.TFrame")
        command_row.pack(fill="x")
        for column, (label, action) in enumerate(
            (("Previous", "previous"), ("Pause", "pause"), ("Next", "next"))
        ):
            command_row.columnconfigure(column, weight=1, uniform="slide-controls")
            ttk.Button(
                command_row,
                text=label,
                command=lambda selected_action=action: self._manual_command(selected_action),
            ).grid(row=0, column=column, sticky="ew", padx=(0, 5) if column < 2 else 0)

        voice = self._card(right, "Voice commands")
        voice.pack(fill="x")
        self.microphone_var = tk.StringVar(
            value="Microphone is off until Voice mode starts."
        )
        ttk.Label(voice, textvariable=self.microphone_var, style="Panel.TLabel").pack(anchor="w", pady=(0, 5))
        self.microphone_meter = ttk.Progressbar(
            voice, orient="horizontal", mode="determinate", maximum=100
        )
        self.microphone_meter.pack(fill="x", pady=(0, 6))
        self.microphone_button = ttk.Button(
            voice,
            text="Enable microphone",
            command=self._toggle_microphone,
            state="disabled",
        )
        self.microphone_button.pack(fill="x", pady=(0, 8))
        self.push_to_talk_var = tk.BooleanVar(
            value=bool(self.settings.get("push_to_talk", False))
        )
        ttk.Checkbutton(
            voice,
            text="Hold Ctrl for one-word commands",
            variable=self.push_to_talk_var,
            command=self._save_voice_settings,
        ).pack(anchor="w", pady=(0, 8))
        self.voice_wake_word_var = tk.StringVar(
            value=str(self.settings.get("voice_wake_word", "slide"))
        )
        self.voice_confidence_var = tk.StringVar(
            value=str(self.settings.get("voice_confidence_threshold", 0.65))
        )
        ttk.Label(voice, text="Wake word", style="PanelMuted.TLabel").pack(anchor="w")
        ttk.Entry(voice, textvariable=self.voice_wake_word_var).pack(
            fill="x", pady=(2, 6)
        )
        ttk.Label(voice, text="Recognition confidence (0 to 1)", style="PanelMuted.TLabel").pack(anchor="w")
        ttk.Entry(voice, textvariable=self.voice_confidence_var).pack(
            fill="x", pady=(2, 6)
        )
        ttk.Button(
            voice,
            text="Save voice settings",
            command=self._save_voice_settings,
        ).pack(fill="x", pady=(0, 8))
        self.voice_command_var = tk.StringVar(value="Last recognized command: none")
        ttk.Label(voice, textvariable=self.voice_command_var, style="PanelMuted.TLabel", wraplength=340).pack(anchor="w")
        self.voice_command_hint = ttk.Label(
            voice, style="PanelMuted.TLabel", wraplength=300, justify="left",
        )
        self._update_voice_command_hint()
        self.voice_command_hint.pack(anchor="w", pady=(6, 0))
        ttk.Button(right, text="Sign out", command=self._sign_out).pack(anchor="w", pady=(12, 0))
        if self.app_status_var is not None:
            self.app_status_var.set("Choose a control mode when you start the presentation.")
        self._update_mode_display()
        self.bind("<m>", self._change_control_mode_key)
        self.bind("<M>", self._change_control_mode_key)
        for key, action in (("<Left>", "previous"), ("<Right>", "next"), ("<Escape>", "pause")):
            self.bind(key, lambda event, action=action: self._manual_key(event, action))
        self.bind("<KeyPress-Control_L>", self._push_to_talk_press)
        self.bind("<KeyRelease-Control_L>", self._push_to_talk_release)
        self.bind("<KeyPress-Control_R>", self._push_to_talk_press)
        self.bind("<KeyRelease-Control_R>", self._push_to_talk_release)

    def _manual_command(self, action: str) -> None:
        if self.control_mode == "Manual":
            self._execute_action(action, "manual")
        else:
            self.app_status_var.set("Choose Manual mode to use the dashboard navigation controls.")

    def _manual_key(self, event: Any, action: str) -> str | None:
        if self.control_mode == "Manual" and not isinstance(event.widget, (tk.Entry, ttk.Entry)):
            self._manual_command(action)
            return "break"
        return None

    def _execute_action(self, action: str, channel: str) -> None:
        user = self.authenticated_user
        if not is_authenticated_user(self.auth_result, user):
            self.events.put(("control_error", "Access denied: authentication is required."))
            return
        if action not in {"start", "pause", "next", "previous"}:
            self.events.put(("control_error", f"Unsupported presentation action: {action}."))
            return
        permission_channel = {"gesture": "gestures", "voice": "voice_commands", "manual": "manual"}.get(channel)
        if permission_channel is None:
            self.events.put(("control_error", f"Unsupported control channel: {channel}."))
            return
        if not self.permissions.allows(user["domain"], user["role"], permission_channel, action):
            message = f"Permission denied for {action} via {channel}."
            self.events.put((
                "gesture_action" if channel == "gesture" else "control_error",
                message,
            ))
            return
        try:
            status = {
                "start": self.controller.start,
                "pause": self.controller.pause,
                "next": self.controller.next_slide,
                "previous": self.controller.previous_slide,
            }[action]()
            self.events.put(("presentation", status))
            if channel == "gesture":
                self.events.put(("gesture_action", f"Gesture command sent: {status}."))
        except Exception as error:
            self.events.put(("presentation", self.controller.status))
            self.events.put((
                "gesture_action" if channel == "gesture" else "control_error",
                str(error),
            ))

    # Mode selection and device lifecycle. Tk polls for shutdown without blocking.
    def _prepare_auth_camera(self) -> None:
        if self._page not in {"New presenter registration", "Two-stage authentication"}:
            return
        if self.camera is not None and not self.camera.stopped():
            if self.camera.stopping():
                self.after(50, self._prepare_auth_camera)
            return
        self.camera = None
        self._ensure_camera()

    def _change_control_mode_key(self, event: Any) -> str | None:
        if event.widget.winfo_class() not in {"Entry", "TEntry", "Text"}:
            self._change_control_mode()
            return "break"
        return None

    def _change_control_mode(self, start: bool = False) -> None:
        if self._mode_dialog is not None:
            self._mode_dialog.lift()
            return
        dialog = tk.Toplevel(self)
        self._mode_dialog = dialog
        dialog.title("Presentation control mode")
        dialog.transient(self)
        panel = ttk.Frame(dialog, padding=22)
        panel.pack(fill="both", expand=True)
        ttk.Label(panel, text="How do you want to control the presentation?").pack(pady=(0, 12))

        def close() -> None:
            self._mode_dialog = None
            dialog.destroy()

        def choose(mode: str) -> None:
            close()
            self._save_preferences({"last_control_mode": mode})
            self._activate_mode(mode, start)

        row = ttk.Frame(panel)
        row.pack()
        for mode in ("Gesture", "Voice", "Manual"):
            label = "Manual (keyboard/mouse only)" if mode == "Manual" else mode
            ttk.Button(row, text=label, command=lambda mode=mode: choose(mode)).pack(side="left", padx=4)
        last = str(self.settings.get("last_control_mode", "")).title()
        if last in {"Gesture", "Voice", "Manual"}:
            ttk.Button(panel, text=f"Use last choice ({last})", command=lambda: choose(last)).pack(pady=(12, 0))
        dialog.protocol("WM_DELETE_WINDOW", close)
        dialog.bind("<Escape>", lambda _event: close())
        dialog.grab_set()

    def _save_preferences(self, changes: dict[str, Any]) -> None:
        self.settings.update(changes)
        try:
            save_settings(changes)
        except (OSError, ValueError) as error:
            messagebox.showerror("Settings", f"Could not save settings: {error}", parent=self)

    def _activate_mode(
        self, mode: str, start: bool = False, error: str = "", *, mic_enabled: bool = True,
    ) -> None:
        self._stop_control_threads()
        request = self._mode_request
        self.control_mode = None
        self._update_mode_display()
        self.app_status_var.set(f"Switching to {mode}...")

        def finish() -> None:
            if request != self._mode_request or self._page != "Presentation control":
                return
            if any(thread.is_alive() for thread in self._control_threads) or (
                self.camera is not None and not self.camera.stopped()
            ):
                self.after(50, finish)
                return
            self.camera = None
            self._control_threads.clear()
            self.control_mode = mode
            self._mic_enabled = mode == "Voice" and mic_enabled
            self._last_voice_action = float("-inf")
            self._update_mode_display()
            self.app_status_var.set(f"Mode: {mode}" + (f" | {error}" if error else ""))
            if mode != "Manual":
                stop_event = threading.Event()
                self._control_stop = stop_event
                if mode == "Gesture":
                    self._camera_error_reported = False
                    self._ensure_camera()
                    target = self._gesture_loop
                else:
                    self._sync_listening()
                    target = self._voice_command_loop
                worker = threading.Thread(
                    target=self._control_worker, args=(mode, target, stop_event),
                    daemon=True, name=f"trisense-{mode.lower()}",
                )
                self._control_threads.append(worker)
                worker.start()
            if start:
                self._execute_action("start", mode.lower())

        finish()

    def _update_mode_display(self) -> None:
        mode = self.control_mode
        self.control_mode_var.set(f"Mode: {mode or 'Not selected'}")
        self.camera_preview_button.configure(state="normal" if mode == "Gesture" else "disabled")
        self.microphone_button.configure(
            state="normal" if mode == "Voice" else "disabled",
            text="Mute microphone" if self._mic_enabled and mode == "Voice" else "Enable microphone",
        )
        if mode != "Voice":
            self.microphone_var.set("Microphone off")
            self.microphone_meter.configure(value=0)
        self.gesture_meter.configure(value=0)
        self._gesture_overlay = None
        self._preview_render_key = None
        self._camera_photo = None
        if mode != "Gesture":
            self.gesture_var.set("Camera off")
            self._preview_label.configure(image="", text="Camera off")
        else:
            self.gesture_var.set("Waiting for gesture")
            self._preview_label.configure(image="", text="Starting camera...")

    def _toggle_camera_preview(self) -> None:
        self._preview_visible = not self._preview_visible
        if self._preview_visible:
            self._preview_surface.pack(fill="both", expand=True, after=self.camera_preview_button)
        else:
            self._preview_surface.pack_forget()
        self.camera_preview_button.configure(
            text="Hide camera preview" if self._preview_visible else "Show camera preview"
        )
        self._save_preferences({"camera_preview_enabled": self._preview_visible})

    def _update_voice_command_hint(self) -> None:
        wake = self.settings.get("voice_wake_word", "slide")
        if self.settings.get("push_to_talk", False):
            text = "Hold Ctrl and say: start, pause, next, or previous."
        else:
            text = f"Say: {wake} start, {wake} pause, {wake} next, or {wake} previous."
        self.voice_command_hint.configure(text=text)

    def _save_voice_settings(self) -> None:
        wake_word = self.voice_wake_word_var.get().strip().lower()
        try:
            threshold = float(self.voice_confidence_var.get())
            if not re.fullmatch(r"[a-z]+", wake_word) or not 0 < threshold <= 1:
                raise ValueError
        except ValueError:
            messagebox.showerror("Voice settings", "Enter one wake word and a confidence above 0 and at most 1.", parent=self)
            return
        previous = self.settings.copy()
        self._save_preferences({
            "voice_wake_word": wake_word, "voice_confidence_threshold": threshold,
            "push_to_talk": self.push_to_talk_var.get(),
        })
        self._update_voice_command_hint()
        if self.control_mode == "Voice" and (
            previous.get("voice_wake_word", "slide") != wake_word
            or previous.get("voice_confidence_threshold", 0.65) != threshold
            or bool(previous.get("push_to_talk")) != self.push_to_talk_var.get()
        ):
            self._activate_mode("Voice", mic_enabled=self._mic_enabled)
        else:
            self._sync_listening()

    def _sync_listening(self) -> None:
        if self.control_mode == "Voice" and self._mic_enabled and (
            not self.settings.get("push_to_talk", False) or self._ptt_pressed.is_set()
        ):
            self._voice_listening.set()
        else:
            self._voice_listening.clear()
            if self.control_mode == "Voice":
                self.microphone_var.set("Hold Ctrl to speak" if self._mic_enabled else "Microphone muted")
                self.microphone_meter.configure(value=0)

    def _toggle_microphone(self) -> None:
        if self.control_mode == "Voice":
            self._mic_enabled = not self._mic_enabled
            self._update_mode_display()
            self._sync_listening()

    def _poll_powerpoint_keys(self) -> None:
        # PowerPoint takes focus in full-screen mode, so Tk bindings alone miss these keys.
        if sys.platform == "win32" and self._page == "Presentation control":
            from ctypes import wintypes

            user32 = ctypes.windll.user32
            user32.GetForegroundWindow.restype = wintypes.HWND
            user32.GetClassNameW.argtypes = (wintypes.HWND, wintypes.LPWSTR, ctypes.c_int)
            class_name = ctypes.create_unicode_buffer(128)
            user32.GetClassNameW(user32.GetForegroundWindow(), class_name, len(class_name))
            old_m, old_ctrl = self._slideshow_keys
            slideshow = class_name.value.lower() == "screenclass"
            m = slideshow and bool(user32.GetAsyncKeyState(0x4D) & 0x8000)
            ctrl = slideshow and bool(user32.GetAsyncKeyState(0x11) & 0x8000)
            self._slideshow_keys = m, ctrl
            if m and not old_m:
                self._change_control_mode()
                if self._mode_dialog is not None:
                    self._mode_dialog.focus_force()
            if ctrl and not old_ctrl:
                self._push_to_talk_press(None)
            elif old_ctrl and not ctrl:
                self._push_to_talk_release(None)
        else:
            self._slideshow_keys = (False, False)
        self.after(40, self._poll_powerpoint_keys)

    def _release_ptt_on_focus_loss(self, _event: Any) -> None:
        if self._ptt_pressed.is_set():
            self.after_idle(self._check_ptt_focus)

    def _check_ptt_focus(self) -> None:
        if self.focus_displayof() is None and self._page == "Presentation control":
            self._push_to_talk_release(None)

    def _push_to_talk_press(self, _event: Any) -> None:
        self._ptt_pressed.set()
        self._sync_listening()

    def _push_to_talk_release(self, _event: Any) -> None:
        self._ptt_pressed.clear()
        self._sync_listening()

    def _control_worker(self, label: str, target: Any, stop_event: threading.Event) -> None:
        try:
            target(stop_event)
        except Exception as error:
            if not stop_event.is_set():
                self.events.put(("device_failure", (stop_event, f"{label} unavailable. {error}")))

    def _gesture_loop(self, stop_event: threading.Event) -> None:
        require_identity = bool(
            self.settings.get("require_face_identity_for_gestures", True)
        )
        require_hand_near_face = bool(
            self.settings.get("gesture_requires_hand_near_face", True)
        )
        recognizer = HandGestureRecognizer(
            int(self.settings["gesture_stable_frames"]),
            float(self.settings["gesture_cooldown_seconds"]), hold_seconds=0.5,
        )
        self.events.put((
            "gesture_status",
            "Hand detector ready. Hold a gesture steady for 0.5 seconds.",
        ))
        last_sequence = -1
        last_feedback = 0.0
        try:
            while not stop_event.is_set():
                if self.camera.error:
                    raise RuntimeError(f"{self.camera.error} Check camera connection and permissions.")
                frame, sequence = self.camera.latest()
                if frame is None or sequence == last_sequence:
                    time.sleep(0.04)
                    continue
                frame_started = time.monotonic()
                last_sequence = sequence
                result = recognizer.process(frame)
                now = time.monotonic()
                if result["action"] or now - last_feedback >= 0.1:
                    last_feedback = now
                    self.events.put(("gesture_feedback", (stop_event, now, result)))
                if not result["action"]:
                    continue
                user = self.authenticated_user
                if user is None or self.face_authenticator is None:
                    continue
                face_boxes = self.face_authenticator.detect_face_boxes(frame)
                face_match = (
                    self.pipeline.verify_face(frame, user_id=user["id"])
                    if require_identity
                    else {"status": "present", "user_id": user["id"]}
                )
                presenter_gesture = gesture_matches_authenticated_presenter(
                    self.auth_result,
                    user,
                    face_match,
                    len(face_boxes),
                    result["hand_count"],
                    face_boxes[0] if len(face_boxes) == 1 else None,
                    result["hand_center"],
                    (frame.shape[1], frame.shape[0]),
                    require_identity=require_identity,
                    require_hand_near_face=require_hand_near_face,
                )
                if not presenter_gesture:
                    # Never drop back to authentication from a control action.
                    # A missed/extra face or hand simply ignores this gesture.
                    self.events.put((
                        "gesture_action",
                        "Gesture ignored: show exactly one hand and keep one face "
                        "visible in the camera.",
                    ))
                    continue
                action_name = {
                    "start": "Start",
                    "pause": "Pause",
                    "next": "Next slide",
                    "previous": "Previous slide",
                }[result["action"]]
                self.events.put((
                    "gesture_action",
                    f"{result['gesture']} stable — sending {action_name}.",
                ))
                if (not stop_event.is_set() and not self.camera.error
                        and time.monotonic() - frame_started <= CameraService.FRAME_MAX_AGE_SECONDS):
                    self._execute_action(result["action"], "gesture")
        finally:
            recognizer.close()

    # Verify the speaker only after the microphone transcript passes phrase and confidence checks.
    def _voice_command_loop(self, stop_event: threading.Event) -> None:
        user = self.authenticated_user
        if not is_authenticated_user(self.auth_result, user):
            return
        if not has_current_voice_template(user):
            raise RuntimeError("Re-enroll the selected presenter's voice profile.")
        threshold = float(self.settings.get("voice_command_similarity_threshold", 0.45))
        with_voice = self.voice_commands.listen(
            stop_event,
            wake_word=str(self.settings.get("voice_wake_word", "slide")),
            confidence_threshold=float(self.settings.get("voice_confidence_threshold", 0.65)),
            listening_event=self._voice_listening,
            push_to_talk=bool(self.settings.get("push_to_talk", False)),
        )
        try:
            for command in with_voice:
                if stop_event.is_set():
                    return
                kind = command["kind"]
                if kind == "listening_started":
                    self.events.put(("microphone", "Listening..."))
                elif kind == "listening_paused":
                    self.events.put(("microphone_level", 0))
                    self.events.put(("listening_paused", None))
                elif kind == "microphone_level":
                    self.events.put(("microphone_level", command["level"]))
                elif kind == "command" and command["action"]:
                    if not self._mic_enabled or time.monotonic() - self._last_voice_action < 1.5:
                        continue
                    self.events.put(("recognized_command", command["text"]))
                    try:
                        result = self.pipeline.verify_voice(
                            user.get("template_id", user["id"]), command["audio"],
                            minimum_duration_seconds=MIN_COMMAND_SPEECH_SECONDS,
                            threshold=threshold, reference_embedding=self._session_voice_embedding,
                        )
                    except (ValueError, FileNotFoundError) as error:
                        self.events.put(("voice_command", f"{command['text']}. Speaker check failed. {error}"))
                        continue
                    if result["status"] != "verified":
                        self.events.put(("voice_command", f"{command['text']}. Speaker did not match the selected profile."))
                        continue
                    if stop_event.is_set():
                        return
                    if not self._mic_enabled:
                        continue
                    self._execute_action(command["action"], "voice")
                    self._last_voice_action = time.monotonic()
        finally:
            with_voice.close()

    def _sign_out(self) -> None:
        self.authenticated_user = None
        self.auth_result = AuthenticationResult()
        self._session_voice_embedding = None
        self.show_welcome()

    def _pump_events(self) -> None:
        try:
            self._drain_events()
        finally:
            self.after(100, self._pump_events)

    def _drain_events(self) -> None:
        while True:
            try:
                kind, value = self.events.get_nowait()
            except queue.Empty:
                break
            if kind == "registration":
                if self._page == "New presenter registration":
                    if self.registration_status_label is not None:
                        self.registration_status_label.configure(text=value)
            elif kind == "duplicate_profile_removed" and self._page == "New presenter registration":
                user_id, message = value
                if self.enrollment_user and self.enrollment_user.get("id") == user_id:
                    self.enrollment_user = None
                    self.registration_notice.configure(text=message, foreground="#ff9e9e")
                    self.registration_tabs.select(0)
            elif kind == "face_enrollment_instruction" and self._page == "New presenter registration":
                if self.face_enrollment_status is not None:
                    self.face_enrollment_status.set(value)
            elif kind == "face_enrollment_progress" and self._page == "New presenter registration":
                if self.face_enrollment_status is not None:
                    self.face_enrollment_status.set(
                        f"Face: detecting samples ({value}/{self.settings['face_samples_required']}) — keep facing camera."
                    )
            elif kind == "face_enrollment_complete" and self._page == "New presenter registration":
                if self.face_enrollment_status is not None:
                    self.face_enrollment_status.set(value)
                if self.face_enrollment_button is not None:
                    self.face_enrollment_button.configure(state="normal")
                self._refresh_enrollment_status()
            elif kind == "face_enrollment_failed" and self._page == "New presenter registration":
                if self.face_enrollment_status is not None:
                    self.face_enrollment_status.set(value)
                if self.face_enrollment_button is not None:
                    self.face_enrollment_button.configure(state="normal")
            elif kind == "voice_enrollment_phrase" and self._page == "New presenter registration":
                self.voice_enrollment_phrase.set(value)
            elif kind == "voice_enrollment_progress" and self._page == "New presenter registration":
                if self.voice_enrollment_status is not None:
                    self.voice_enrollment_status.set(value)
            elif kind == "voice_enrollment_complete" and self._page == "New presenter registration":
                if self.voice_enrollment_status is not None:
                    self.voice_enrollment_status.set(value)
                if self.voice_enrollment_button is not None:
                    self.voice_enrollment_button.configure(state="normal")
                self._refresh_enrollment_status()
            elif kind == "voice_enrollment_failed" and self._page == "New presenter registration":
                self.voice_enrollment_phrase.set("")
                if self.voice_enrollment_status is not None:
                    self.voice_enrollment_status.set(value)
                if self.voice_enrollment_button is not None:
                    self.voice_enrollment_button.configure(state="normal")
            elif kind == "face_verified" and self._page == "Two-stage authentication":
                self.face_status.set("Verified")
                self.presenter_status.set(value.presenter_name or "Verified")
            elif kind == "auth_message" and self._page == "Two-stage authentication" and self._auth_in_progress:
                self.auth_preview_hint.set(value)
                if self.face_status.get() == "Verified":
                    self.auth_message.configure(text="Face verified. Voice check in progress.")
                else:
                    self.auth_message.configure(text=value)
            elif kind == "authentication" and self._page == "Two-stage authentication":
                self._auth_in_progress = False
                if self.auth_button is not None:
                    self.auth_button.configure(text="Begin authentication", state="normal")
                if value.overall_status == "Authorized":
                    try:
                        self.authenticated_user = get_user(value.user_id)
                    except (OSError, sqlite3.Error, ValueError) as error:
                        self.authenticated_user = None
                        value.overall_status = "Access Denied"
                        value.reason = f"Could not reopen the verified presenter profile: {error}"
                    if self.authenticated_user is None and value.overall_status == "Authorized":
                        value.overall_status = "Access Denied"
                        value.reason = "The verified presenter profile is no longer available."
                if value.overall_status != "Authorized":
                    self.authenticated_user = None
                    self._session_voice_embedding = None
                self.auth_result = value
                self.face_status.set(value.face_status)
                self.voice_status.set(value.voice_status)
                self.overall_status.set(value.overall_status)
                if value.overall_status == "Authorized" and value.presenter_name:
                    self.presenter_status.set(f"VERIFIED ({value.presenter_name})")
                elif value.reason == "NOT REGISTERED":
                    self.presenter_status.set("NOT REGISTERED")
                else:
                    self.presenter_status.set("VERIFICATION FAILED (retry)")
                self.auth_message.configure(text=value.reason or value.overall_status)
                self.auth_preview_hint.set(
                    "Face and voice verified." if value.overall_status == "Authorized"
                    else "Check the message on the right, then retry with the same profile."
                )
                if value.overall_status == "Authorized":
                    self.after(700, lambda: self.show_domain_selection()
                               if self._page == "Two-stage authentication" else None)
            elif kind == "device_failure" and self._page == "Presentation control":
                stop_event, error = value
                if stop_event is self._control_stop and not stop_event.is_set():
                    self._activate_mode("Manual", error=error)
            elif kind == "listening_paused" and self._page == "Presentation control":
                self._sync_listening()
            elif kind == "gesture_feedback" and self._page == "Presentation control":
                stop_event, seen_at, result = value
                if self.control_mode == "Gesture" and stop_event is self._control_stop and not stop_event.is_set():
                    phase = result["phase"]
                    pose = result["gesture"]
                    label = {
                        "idle": "Show one hand and make a pose",
                        "hold": f"{pose}. Hold steady",
                        "cooldown": f"{pose}. Wait for cooldown",
                        "release": f"{pose}. Release to re-arm",
                    }[phase]
                    self.gesture_var.set(label)
                    self.gesture_meter.configure(value=result["progress"] * 100)
                    self._gesture_overlay = (seen_at, result["points"])
            elif kind in {"gesture_status", "gesture_action"} and self._page == "Presentation control":
                if self._camera_status_label is not None:
                    self._camera_status_label.configure(text=value)
            elif kind == "voice_command" and self._page == "Presentation control":
                if self.control_mode == "Voice":
                    self.voice_command_var.set(value)
            elif kind == "microphone" and self._page == "Presentation control":
                if self.control_mode == "Voice" and self._voice_listening.is_set():
                    self.microphone_var.set(value)
            elif kind == "microphone_level" and self._page == "Presentation control":
                if self.microphone_meter is not None and self._voice_listening.is_set():
                    self.microphone_meter.configure(value=value)
            elif kind == "recognized_command" and self._page == "Presentation control":
                if self.control_mode == "Voice":
                    self.voice_command_var.set(f"Last recognized command: {value}")
            elif kind == "presentation" and self._page == "Presentation control":
                self.presentation_var.set(value)
                self.presentation_mode_var.set(self.controller.mode)
            elif kind == "control_error" and self._page == "Presentation control":
                self.app_status_var.set(f"{self.control_mode or 'Control'} | {value}")
    def _refresh_camera(self) -> None:
        if self._page == "Presentation control" and (
            self.control_mode != "Gesture" or not self._preview_visible
        ):
            self.after(80, self._refresh_camera)
            return
        face_guidance_page = self._page in {
            "New presenter registration", "Two-stage authentication"
        }
        delay = 180 if face_guidance_page else 80
        if face_guidance_page:
            frame, boxes, sequence = self.camera.face_sample() if self.camera is not None else (None, (), 0)
        else:
            frame, sequence = self._latest_camera_frame()
        label = self._preview_label
        if frame is not None and label is not None and label.winfo_exists():
            render_key = sequence, label.winfo_width(), label.winfo_height()
            if render_key == self._preview_render_key or min(render_key[1:]) <= 2:
                self.after(delay, self._refresh_camera)
                return
            self._preview_render_key = render_key
            try:
                preview = frame.copy()
                if face_guidance_page:
                    if len(boxes) == 1:
                        x, y, width, height = boxes[0]
                        cv2.rectangle(
                            preview, (x, y), (x + width, y + height),
                            (50, 220, 90), 3,
                        )
                        cv2.putText(
                            preview, "FACE DETECTED", (x, max(y - 10, 22)),
                            cv2.FONT_HERSHEY_SIMPLEX, 0.7,
                            (50, 220, 90), 2, cv2.LINE_AA,
                        )
                        camera_message = "One face detected."
                    else:
                        height, width = preview.shape[:2]
                        x1, x2 = int(width * 0.30), int(width * 0.70)
                        y1, y2 = int(height * 0.10), int(height * 0.88)
                        cv2.rectangle(preview, (x1, y1), (x2, y2), (0, 190, 255), 2)
                        cv2.putText(
                            preview, "Align face inside guide", (x1, max(y1 - 10, 22)),
                            cv2.FONT_HERSHEY_SIMPLEX, 0.58,
                            (0, 190, 255), 2, cv2.LINE_AA,
                        )
                        camera_message = (
                            ("Keep only one face in view." if boxes else "Align your face inside the guide.")
                            if self.face_authenticator is not None
                            else "Face recognition is unavailable; see the error/status above."
                        )
                    if (self._camera_status_label is not None
                            and self._camera_status_label.cget("text") != camera_message):
                        self._camera_status_label.configure(text=camera_message)
                elif self._page == "Presentation control" and self._gesture_overlay:
                    seen_at, landmarks = self._gesture_overlay
                    if landmarks and time.monotonic() - seen_at < 0.35:
                        height, width = preview.shape[:2]
                        points = [(round(x * width), round(y * height)) for x, y in landmarks]
                        color = (193, 241, 135)
                        for start, end in HAND_CONNECTIONS:
                            cv2.line(preview, points[start], points[end], color, 2, cv2.LINE_AA)
                        for point in points:
                            cv2.circle(preview, point, 3, color, -1, cv2.LINE_AA)
                rgb = cv2.cvtColor(preview, cv2.COLOR_BGR2RGB)
                image = Image.fromarray(rgb)
                width = min(560, max(1, render_key[1] - 12))
                height = min(350, max(1, render_key[2] - 12))
                image.thumbnail((width, height))
                photo = ImageTk.PhotoImage(image)
                label.configure(image=photo, text="")
                self._camera_photo = photo
            except tk.TclError:
                self._preview_label = None
                self._camera_status_label = None
        elif self.camera is not None and self.camera.error and not self._camera_error_reported and self._page in {
            "New presenter registration", "Two-stage authentication", "Presentation control"
        }:
            if self._camera_status_label is not None:
                self._camera_status_label.configure(text=f"Webcam error: {self.camera.error}")
            self.events.put(("auth_message", self.camera.error))
            self._camera_error_reported = True
        self.after(delay, self._refresh_camera)

    def _stop_control_threads(self) -> None:
        self._mode_request += 1
        self._control_stop.set()
        self._control_threads[:] = [thread for thread in self._control_threads if thread.is_alive()]
        self._voice_listening.clear()
        self._ptt_pressed.clear()
        if self.camera is not None:
            self.camera.close()

    def _close(self) -> None:
        self._stop_control_threads()
        self._auth_stop.set()
        self._enrollment_stop.set()
        try:
            self._cancel_enrollment_draft()
        finally:
            self.destroy()


def run() -> None:
    from modules.biometric_storage import migrate_biometrics

    try:
        settings = load_settings()
        lease = lock_presenter_workspace()
        try:
            migrate_biometrics()
            recover_enrollment_drafts()
            purge_disabled_presenters()
            app = TriSenseApp(settings)
        except BaseException:
            lease.close()
            raise
    except (ValueError, OSError, sqlite3.Error) as error:
        messagebox.showerror(
            "TriSense AI could not start",
            f"{error}\n\nCorrect the reported file or data issue, then restart TriSense AI.",
        )
        raise SystemExit(1) from error
    # Enrollment and cleanup workers retain the app until their final write.
    app._presenter_workspace_lease = lease
    app.mainloop()
