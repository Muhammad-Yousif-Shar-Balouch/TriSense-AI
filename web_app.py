"""Loopback-only browser entry point for TriSense AI."""

import hmac
import math
import secrets
import shutil
import sqlite3
import threading
import time
from datetime import datetime, timezone

import cv2
from flask import Flask, Response, abort, g, redirect, render_template, request, send_file, session, url_for
from waitress import serve

from modules import browser_biometrics, role_tools, storage
from modules.biometric_storage import migrate_biometrics
from modules.browser_presentation import BrowserPresentation
from modules.authentication_pipeline import FaceMovementChallenge, new_voice_challenge
from modules.face_authentication import FaceAuthenticator
from modules.voice_identification import SpeakerVerifier, VOICE_TEMPLATE_VERSION
from modules.voice_identification import (
    MicrophoneCaptureError, MicrophoneInitializationError, has_current_voice_template,
    VoiceEnrollmentQualityError, has_voiced_content, record_audio,
)

REPLACEMENT_PHASE_SECONDS = 75
BIOMETRIC_STEP_SECONDS = 15
SIGNUP_IDLE_SECONDS = 300


def create_app(*, evaluation_observer=None) -> Flask:
    app = Flask(__name__, static_folder=None)
    app.logger.setLevel("INFO")
    app.config.update(
        SECRET_KEY=secrets.token_bytes(32),
        TRUSTED_HOSTS=["127.0.0.1"],
        SESSION_COOKIE_HTTPONLY=True,
        SESSION_COOKIE_SAMESITE="Strict",
        SESSION_COOKIE_NAME="trisense_browser",
        MAX_CONTENT_LENGTH=16 * 1024,
    )
    hardware = threading.Lock()
    generation = threading.Lock()
    flow = {}
    face_preview = None
    active = {}
    show = None
    next_purge = time.monotonic() + 60

    def bind_observation():
        try:
            sink = evaluation_observer.bind() if hasattr(evaluation_observer, "bind") else evaluation_observer
        except Exception:
            app.logger.warning("Evaluation trial could not be bound.")
            return lambda *_args, **_fields: None

        def submit(*sample, **fields):
            try:
                sink(*sample, **fields)
            except Exception:
                app.logger.warning("Evaluation observation could not be recorded.")
        return submit

    def observe_capture(operation, category, *args, **kwargs):
        if evaluation_observer is None:
            return operation(*args, **kwargs)
        submit_observation = bind_observation()
        started = time.perf_counter_ns()
        try:
            result = operation(*args, **kwargs)
        except (TimeoutError, RuntimeError, OSError, ValueError) as error:
            if isinstance(error, (MicrophoneInitializationError, MicrophoneCaptureError,
                                  browser_biometrics.CameraCaptureError)):
                outcome = "device_failure"
            else:
                outcome = "timeout" if isinstance(error, TimeoutError) else "application_failure"
            submit_observation(category, outcome, (time.perf_counter_ns() - started) / 1_000_000)
            raise
        submit_observation(category, "reject" if result is None or result is False else "accept",
                           (time.perf_counter_ns() - started) / 1_000_000)
        return result

    def check_capture_deadline(deadline):
        if time.monotonic() >= deadline:
            raise TimeoutError("The biometric step exceeded 15 seconds. Try a new capture.")

    @app.before_request
    def enforce_loopback():
        nonlocal next_purge
        if request.remote_addr != "127.0.0.1":
            abort(403)
        if request.endpoint in {"presentations", "tool"}:
            request.max_content_length = storage.MAX_PRESENTATION_BYTES + 128 * 1024
        if request.method == "POST":
            token = session.get("csrf")
            supplied = request.form.get("csrf", "")
            if not token or not supplied.isascii() or not hmac.compare_digest(token, supplied):
                abort(403)
        if request.endpoint not in {"appearance", "controls", "capture_preview"}:
            if not hardware.acquire(blocking=False):
                return "A TriSense AI operation is in progress. Wait for it to finish.", 409
            g.workspace_lock = True
            now = time.monotonic()
            if now >= next_purge:
                next_purge = now + 60
                try:
                    storage.purge_disabled_presenters()
                except (OSError, sqlite3.Error, ValueError, KeyError):
                    app.logger.exception("Account purge could not finish and will be retried.")
            if flow and flow["expires"] <= now:
                app.logger.info("Pending flow expired mode=%s stage=%s", flow["mode"], flow["stage"])
                flow.clear()
            if active and active["expires"] <= now and (show is None or show.stop.is_set()):
                user_id = active["user_id"]
                active.clear()
                storage.record_session_end(user_id, expired=True)

    @app.teardown_request
    def unlock(_error):
        if g.pop("workspace_lock", False):
            hardware.release()

    @app.after_request
    def protect_response(response):
        response.headers["Cache-Control"] = "no-store"
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["Content-Security-Policy"] = (
            "default-src 'none'; style-src 'self'; script-src 'self'; connect-src 'self'; img-src 'self' blob:; form-action 'self'; "
            "frame-ancestors 'none'; base-uri 'none'"
        )
        return response

    @app.get("/")
    def landing():
        return render_template("landing.html", show_entry_choice=not active)

    @app.get("/start")
    def start():
        if active:
            if session.get("identity") == active["token"]:
                return redirect(url_for("workspace"))
            return page("Start Presentation", "A presenter is already signed in.", status=409)
        return render_template("start.html", resume=flow.get("stage") if flow.get("mode") == "signup"
                               and flow.get("token") == session.get("flow") and flow else None)

    @app.get("/appearance.css")
    def appearance():
        return render_template("appearance.css"), 200, {"Content-Type": "text/css; charset=utf-8"}

    def page(title, message="", fields=(), button=None, status=200, preview=False, continue_login=False,
             lock_seconds=None):
        token = session.get("csrf") or secrets.token_urlsafe(32)
        session["csrf"] = token
        return render_template("form.html", title=title, message=message, fields=fields,
                               button=button, csrf=token, preview=preview, continue_login=continue_login,
                               lock_seconds=lock_seconds), status

    def locked_page(remaining):
        return page("Account locked", status=429, continue_login=True, lock_seconds=remaining)

    @app.errorhandler(403)
    def forbidden(_error):
        return page("Request denied", "This step is unavailable or expired. Return to Start Presentation and try again.",
                    status=403)

    @app.route("/capture-preview", methods=["GET", "POST"])
    def capture_preview():
        current = face_preview
        if (current is None or current["token"] != session.get("flow")
                or current["attempt"] != request.args.get("attempt")):
            abort(404)
        if request.method == "POST":
            current["stop"].set()
            return "", 204
        if time.monotonic() >= current["deadline"]:
            return "", 410
        if "voice" in current:
            phase, level, seconds = current["voice"]
            return {"phase": phase, "level": level, "seconds": math.ceil(seconds)}
        image = current.get("image")
        if image is None:
            return "", 204
        jpeg, faces, samples, required, phase = image
        return Response(jpeg, mimetype="image/jpeg", headers={
            "X-Faces-Detected": str(faces), "X-Samples-Captured": str(samples),
            "X-Samples-Required": str(required), "X-Capture-Phase": phase,
            "X-Capture-Seconds": str(max(0, math.ceil(current["deadline"] - time.monotonic()))),
        })

    @app.route("/microphone-test", methods=["GET", "POST"])
    def microphone_test():
        message = "Speak after pressing Record. The app listens for three seconds using the Windows default microphone."
        status = 200
        if request.method == "POST":
            started = time.monotonic()
            try:
                audio = record_audio(3)
                message = ("Recording received with usable speech." if has_voiced_content(audio)
                           else "Recording received, but no usable speech was detected.")
            except (MicrophoneInitializationError, MicrophoneCaptureError) as error:
                status = 503
                message = str(error)
                app.logger.warning("Microphone test failed: %s", type(error).__name__)
            app.logger.info("Microphone test ended status=%s elapsed_ms=%d",
                            status, (time.monotonic() - started) * 1000)
        return page("Test Windows microphone", message, button="Record for 3 seconds", status=status)

    @app.route("/entry/<mode>", methods=["GET", "POST"])
    def entry(mode):
        if mode not in {"login", "signup"}:
            abort(404)
        if active:
            return redirect(url_for("start"), code=303)
        title = "Login" if mode == "login" else "Sign up"
        fields = [("name", "Display name", "text")]
        if mode == "signup":
            fields.append(("consent", "I consent to local biometric enrollment", "checkbox"))
        else:
            fields.append(("default_devices", "Use default devices for this sign-in", "checkbox"))
        if request.method == "GET":
            return page(title, fields=fields, button="Continue")
        name = request.form.get("name", "").strip()
        if not name or len(name) > 80 or not name.isprintable():
            return page(title, "Enter a display name of 1–80 printable characters.",
                        fields, "Continue", 400)
        if flow and flow["token"] != session.get("flow"):
            return page(title, "Another capture is in progress.", status=409)
        matching_presenters = [user for user in storage.list_users()
                               if user["name"].strip().casefold() == name.casefold()]
        if len(matching_presenters) > 1:
            app.logger.warning("Presenter lookup found a duplicate normalized name.")
            return page(title, "This account name needs workstation maintenance.", status=503)
        presenter = matching_presenters[0] if matching_presenters else None
        if mode == "signup" and presenter:
            return page(title, "That display name is already registered. Use Login or choose an unused name.",
                        fields, "Continue", 400, continue_login=True)
        if mode == "signup" and request.form.get("consent") != "on":
            return page(title, "Consent is required for local biometric enrollment.", fields, "Continue", 400)
        if mode == "login":
            if not presenter:
                storage.record_unknown_login()
                return page(title, "No account matches that display name.", fields, "Continue", 400)
            if not all(presenter.get(key) for key in ("face_enrolled", "voice_enrolled")):
                return page(title, "No complete presenter profile was found.", fields, "Continue", 400)
            if "disabled_at" in presenter:
                return page(title, "This account is disabled.", status=403)
            if not has_current_voice_template(presenter):
                return page(title, "This profile needs a voice template update through the desktop application.",
                            status=403)
            remaining = storage.refresh_login_lock(presenter["id"])
            if remaining:
                return locked_page(remaining)
        token = secrets.token_urlsafe(32)
        session.clear()
        session["flow"] = token
        flow.clear()
        flow.update(token=token, mode=mode, name=name, presenter=presenter, stage="face",
                    direction=secrets.choice((-1, 1)),
                    expires=time.monotonic() + (SIGNUP_IDLE_SECONDS if mode == "signup" else 120),
                    default_devices=request.form.get("default_devices") == "on")
        return redirect(url_for("capture", stage="face"), code=303)

    @app.route("/capture/<stage>", methods=["GET", "POST"])
    def capture(stage):
        nonlocal face_preview
        if not flow or flow["token"] != session.get("flow") or flow["stage"] != stage:
            reason = "no_pending_flow" if not flow else (
                "different_session" if flow["token"] != session.get("flow") else "stage_mismatch")
            app.logger.info("Capture unavailable stage=%s reason=%s", stage, reason)
            return page("Capture step unavailable", "This capture step expired or was already completed. Return to Start Presentation and begin again.", status=403)
        presenter = flow["presenter"]
        is_signup = flow["mode"] == "signup"
        is_delete = flow["mode"] == "delete"
        replacing = flow["mode"] == "replace"
        if is_delete or replacing:
            owner = current_user(require_role=True)
            if (owner["id"] != presenter["id"] or
                    replacing and (owner.get("template_id", owner["id"]) != flow["previous"]
                                   or active["token"] != flow["identity"])):
                abort(403)
        if replacing and show is not None and (not show.stop.is_set() or show.worker and show.worker.is_alive()):
            flow.clear()
            abort(409)
        def capture_page(message="", status=200, recognition=None):
            is_face = stage.endswith("face")
            direction = "left" if flow["direction"] == 1 else "right"
            modality = "Face" if is_face else "Voice"
            if is_signup:
                title = f"{modality} enrollment"
            elif flow["mode"] == "login":
                title = f"{modality} verification"
            else:
                title = f"{modality} check"
            if is_face:
                instruction = (f"Start centered. When prompted, lean your upper body to your {direction} "
                               "while keeping your face toward the camera, then return to your starting position.")
            else:
                instruction = f"When recording starts, say: {flow['phrase']}"
                if is_signup:
                    instruction = f"Voice sample {len(flow['recordings']) + 1} of 3. " + instruction
            if stage.startswith("replacement-"):
                instruction = "Replacement enrollment. " + instruction
            if flow["mode"] == "login":
                instruction = f"Signing in as {presenter['name']}. {instruction}"
            settings = capture_settings()
            camera_index = settings["camera_index"] if is_face and stage == "face" and is_signup else None
            if is_face:
                device = f"Camera index {settings['camera_index']}" if camera_index is None else None
            else:
                device = ("Windows default microphone" if settings.get("microphone_index") is None else
                          f"Microphone index {settings['microphone_index']}")
            microphones = []
            if stage == "voice" and flow["mode"] in {"signup", "login"}:
                try:
                    microphones = browser_biometrics.microphone_inputs()
                except (OSError, ValueError, RuntimeError):
                    app.logger.warning("Microphone device enumeration failed.")
            if stage in {"face", "voice"}:
                flow.setdefault("capture_attempt", secrets.token_urlsafe(24))
            token = session.get("csrf") or secrets.token_urlsafe(32)
            session["csrf"] = token
            return render_template("form.html", title=title, message=message, instruction=instruction,
                                   phrase=flow.get("phrase") if stage == "voice" else None,
                                   attempt=flow.get("capture_attempt"), recognition=recognition,
                                   microphones=microphones, selected=settings.get("microphone_index"),
                                   device=device, camera_index=camera_index,
                                   direction=direction, mode=flow["mode"], csrf=token,
                                   button="Start capture", retry=status != 200,
                                   preview=stage == "face", voice_progress=stage == "voice"), status

        def capture_settings():
            settings = storage.load_settings()
            if presenter and not flow.get("default_devices"):
                for device in ("camera", "microphone"):
                    key = f"browser_{device}_index"
                    if key in presenter:
                        settings[f"{device}_index"] = presenter[key]
            if "microphone_index" in flow:
                settings["microphone_index"] = flow["microphone_index"]
            if "camera_index" in flow:
                settings["camera_index"] = flow["camera_index"]
            return settings

        if request.method == "GET":
            if stage == "confirm":
                return page("Confirm registration",
                            f"Face capture and three spoken phrases completed for {flow['name']}. Confirm to create the profile.",
                            button="Confirm registration")
            return capture_page(flow.get("enrollment_feedback", ""))
        try:
            started = time.monotonic()
            capture_deadline = started + BIOMETRIC_STEP_SECONDS
            if stage == "confirm":
                try:
                    enroll(capture_settings(), flow)
                except VoiceEnrollmentQualityError as error:
                    app.logger.warning("Registration rejected during voice template generation: %s", error)
                    flow.update(stage="voice", recordings=[], phrase=new_voice_challenge(),
                                expires=time.monotonic() + SIGNUP_IDLE_SECONDS)
                    flow["enrollment_feedback"] = str(error)
                    return redirect(url_for("capture", stage="voice"), code=303)
                except storage.DuplicateEnrollmentError:
                    flow.clear()
                    return page("Profile already exists",
                                "A biometric sample matched an existing profile. Use Login with your registered account.",
                                status=409, continue_login=True)
                except storage.BiometricTemplateError:
                    flow.clear()
                    app.logger.warning("Registration blocked by an existing biometric template.")
                    return page("Registration unavailable",
                                "An existing biometric template needs workstation maintenance before registration can continue.",
                                status=503)
                flow.clear()
                session.pop("flow", None)
                return render_template("form.html", title="Profile created", message="Your presenter profile is ready.",
                                       continue_login=True, csrf=session.get("csrf"))
            if not is_signup:
                presenter = storage.get_user(presenter["id"])
                if (presenter is None or "disabled_at" in presenter
                        or storage.login_lock_remaining(presenter)):
                    flow.clear()
                    return page("Login unavailable", "The profile was removed or locked.", status=403)
            settings = capture_settings()
            if replacing or is_delete:
                capture_deadline = min(flow["expires"], capture_deadline)
            if stage.startswith("replacement-"):
                return capture_replacement(settings, presenter, stage, capture_deadline)
            attempt = flow.get("capture_attempt")
            supplied_attempt = request.form.get("attempt")
            if not attempt or attempt != supplied_attempt:
                last_timeout = flow.get("last_face_timeout")
                if stage == "face" and last_timeout and last_timeout[0] == supplied_attempt:
                    return capture_page(last_timeout[1], 408)
                app.logger.info("Capture request rejected stage=%s reason=%s", stage,
                                "stale_attempt" if request.form.get("attempt") else "missing_attempt")
                return capture_page("This page used an older capture request. The current step is ready. "
                                    "Press Retry to start a fresh attempt.", 409)
            flow.pop("capture_attempt")
            flow.pop("last_face_timeout", None)
            if stage == "face":
                if is_signup and (camera := request.form.get("camera")) is not None:
                    if not (camera.isascii() and camera.isdecimal() and len(camera) <= 10
                            and int(camera) <= 2_147_483_647):
                        return capture_page("Enter a valid nonnegative camera index.", 400)
                    settings["camera_index"] = flow["camera_index"] = int(camera)
                current = {"token": flow["token"], "attempt": attempt, "stop": threading.Event(),
                           "deadline": capture_deadline}
                last_detection = None
                face_preview = current
                next_frame = 0.0

                def preview(frame, boxes, captured, required, reference, phase):
                    nonlocal next_frame, last_detection
                    detection = phase, len(boxes)
                    if detection != last_detection:
                        app.logger.info("Face capture phase=%s faces=%d elapsed_ms=%d",
                                        phase, len(boxes), (time.monotonic() - started) * 1000)
                        last_detection = detection
                    if current["stop"].is_set():
                        raise InterruptedError("Capture cancelled.")
                    now = time.perf_counter()
                    if now >= next_frame or phase == "process":
                        next_frame = now + 0.18
                        frame = frame.copy()
                        if len(boxes) == 1:
                            x, y, w, h = boxes[0]
                            cv2.rectangle(frame, (x, y), (x + w, y + h), (100, 230, 100), 2)
                            if reference is not None and phase in {"move", "return"}:
                                anchor, face_width = reference
                                if phase == "move":
                                    anchor += flow["direction"] * face_width * FaceMovementChallenge.MOVEMENT_FRACTION
                                anchor = round(anchor)
                                center = (x + w // 2, y + h // 2)
                                cv2.circle(frame, center, 11, (10, 16, 26), -1)
                                cv2.circle(frame, center, 7, (100, 255, 120), -1)
                                target = ((anchor, center[1] + 20), (anchor, center[1] + 60))
                                cv2.line(frame, *target, (10, 16, 26), 9)
                                cv2.line(frame, *target, (255, 230, 80), 5)
                        frame = cv2.flip(frame, 1)
                        height, width = frame.shape[:2]
                        if width > 640:
                            frame = cv2.resize(frame, (640, max(1, height * 640 // width)))
                        ok, image = cv2.imencode(".jpg", frame)
                        if ok:
                            current["image"] = (image.tobytes(), len(boxes), captured, required, phase)

                try:
                    frames = observe_capture(
                        browser_biometrics.capture_face, "face_enrollment" if is_signup else "face",
                        settings, flow["direction"], int(settings["face_samples_required"]) if is_signup else 1,
                        None if is_signup else presenter["id"], preview, capture_deadline,
                    )
                    if current["stop"].is_set():
                        raise InterruptedError("Capture cancelled.")
                finally:
                    face_preview = None
                    app.logger.info("Face capture ended elapsed_ms=%d",
                                    (time.monotonic() - started) * 1000)
                check_capture_deadline(capture_deadline)
                if frames is not None:
                    if is_signup:
                        flow["frames"] = frames
                        flow["recordings"] = []
                    flow.update(stage="voice", phrase=new_voice_challenge())
                    if is_signup or flow["mode"] == "login":
                        flow["expires"] = time.monotonic() + (SIGNUP_IDLE_SECONDS if is_signup else 120)
                    return redirect(url_for("capture", stage="voice"), code=303)
            else:
                can_select_microphone = flow["mode"] in {"signup", "login"}
                testing = can_select_microphone and request.form.get("action") == "test"
                if can_select_microphone and "microphone" in request.form:
                    selection = request.form["microphone"]
                    if selection != "":
                        available = {str(index) for index, _ in browser_biometrics.microphone_inputs()}
                        if selection not in available:
                            return capture_page("That microphone is unavailable. Select another device.", 400)
                    flow["microphone_index"] = settings["microphone_index"] = int(selection) if selection else None
                current = {"token": flow["token"], "attempt": attempt, "stop": threading.Event(),
                           "deadline": capture_deadline, "voice": ("prepare", 0, 0)}
                expected = flow["phrase"]
                recognition = None
                face_preview = current

                def voice_progress(phase, level, seconds):
                    if current["stop"].is_set():
                        raise InterruptedError("Capture cancelled.")
                    check_capture_deadline(capture_deadline)
                    if phase != current["voice"][0]:
                        app.logger.info("Voice capture phase=%s elapsed_ms=%d",
                                        phase, (time.monotonic() - started) * 1000)
                    current["voice"] = phase, level, seconds

                def report_phrase(heard, matched):
                    nonlocal recognition
                    recognition = (expected, heard)
                    app.logger.info("Voice transcription complete words=%d match=%s",
                                    len(heard.split()), matched)

                try:
                    if testing:
                        try:
                            audio = record_audio(4, device=settings.get("microphone_index"),
                                                 progress=lambda level, seconds: voice_progress("test", level, seconds))
                            voice_progress("speech", 0, 0)
                        except InterruptedError:
                            return capture_page("Microphone test stopped.")
                        message = ("Microphone test passed. Usable speech was detected."
                                   if has_voiced_content(audio) else
                                   "Microphone opened, but no usable speech was detected. Try another device or speak closer.")
                        return capture_page(message)
                    audio = observe_capture(
                        browser_biometrics.capture_phrase, "spoken_phrase",
                        settings, expected, voice_progress, report_phrase, enrollment=is_signup,
                    )
                    voice_progress("speech", 0, 0)
                    if audio is not None and not is_signup:
                        voice_progress("speaker", 0, 0)
                        verified = observe_capture(
                            browser_biometrics.verify_speaker, "speaker", settings, presenter, audio)
                        voice_progress("speaker", 0, 0)
                    else:
                        verified = False
                finally:
                    face_preview = None
                    app.logger.info("Voice capture ended elapsed_ms=%d",
                                    (time.monotonic() - started) * 1000)
                if audio is None:
                    app.logger.info("Voice challenge outcome=phrase_mismatch")
                    if is_signup:
                        flow.update(expires=time.monotonic() + (SIGNUP_IDLE_SECONDS if is_signup else 120), phrase=new_voice_challenge())
                        return capture_page(
                            "The microphone heard speech, but the four words did not match. "
                            "Wait for Recording, then say the new phrase once, in order.", 422, recognition)
                    if flow["mode"] == "login":
                        remaining = storage.record_login_outcome(presenter["id"], False)
                        flow.clear()
                        if remaining:
                            return locked_page(remaining)
                        return page("Spoken phrase did not match",
                                    "Start a new login and read the four words after Recording appears.",
                                    status=403)
                if audio is not None and is_signup:
                    flow["recordings"].append(audio)
                    if len(flow["recordings"]) < 3:
                        flow["phrase"] = new_voice_challenge()
                        flow["expires"] = time.monotonic() + (SIGNUP_IDLE_SECONDS if is_signup else 120)
                        return redirect(url_for("capture", stage="voice"), code=303)
                    flow.update(stage="confirm", expires=time.monotonic() + (SIGNUP_IDLE_SECONDS if is_signup else 120))
                    return redirect(url_for("capture", stage="confirm"), code=303)
                if verified:
                    if replacing:
                        modality = flow["modality"]
                        flow.update(stage=f"replacement-{modality}", phrase=new_voice_challenge(),
                                    direction=secrets.choice((-1, 1)), recordings=[],
                                    expires=time.monotonic() + REPLACEMENT_PHASE_SECONDS)
                        return redirect(url_for("capture", stage=flow["stage"]), code=303)
                    if is_delete:
                        storage.disable_presenter(presenter["id"])
                        flow.clear()
                        active.clear()
                        session.clear()
                        return page("Account disabled", "You are signed out. Your account data is scheduled for removal after 30 days.")
                    remaining = storage.record_login_outcome(presenter["id"], True)
                    flow.clear()
                    if remaining:
                        return locked_page(remaining)
                    token = secrets.token_urlsafe(32)
                    session.clear()
                    session["identity"] = token
                    active.update(token=token, user_id=presenter["id"],
                                  expires=time.monotonic() + presenter.get("browser_timeout_minutes", 15) * 60)
                    return redirect(url_for("workspace"), code=303)
            remaining = storage.record_login_outcome(presenter["id"], False) if flow["mode"] == "login" else 0
            if flow["mode"] == "login" and stage == "face" and not remaining:
                flow.update(direction=secrets.choice((-1, 1)), expires=time.monotonic() + 120)
                return capture_page(
                    "The captured face did not match the enrolled face. You can retry or cancel.",
                    status=403,
                )
            flow.clear()
            if remaining:
                return locked_page(remaining)
            return page("Verification failed",
                        ("The captured face did not match the enrolled face." if stage == "face"
                         else "The recorded speaker did not match the enrolled voice."),
                        status=403)
        except InterruptedError:
            flow.clear()
            return page("Capture cancelled", "Start again whenever you are ready.", status=409)
        except browser_biometrics.CameraCaptureError as error:
            if stage == "face" and not (replacing or is_delete):
                flow["expires"] = time.monotonic() + (SIGNUP_IDLE_SECONDS if is_signup else 120)
                flow["direction"] = secrets.choice((-1, 1))
                return capture_page(str(error), 503)
            flow.clear()
            return page("Camera unavailable", str(error), status=503)
        except TimeoutError as error:
            if stage in {"face", "voice"} and not (replacing or is_delete):
                flow["expires"] = time.monotonic() + (SIGNUP_IDLE_SECONDS if is_signup else 120)
                if stage == "face":
                    flow["direction"] = secrets.choice((-1, 1))
                    flow["last_face_timeout"] = attempt, str(error)
                else:
                    flow["phrase"] = new_voice_challenge()
                return capture_page(str(error), 408)
            flow.clear()
            return page("Capture timed out", str(error), status=408)
        except (MicrophoneInitializationError, MicrophoneCaptureError) as error:
            app.logger.warning("Browser microphone capture failed: %s elapsed_ms=%d",
                               type(error).__name__, (time.monotonic() - started) * 1000)
            if stage == "voice" and not (replacing or is_delete):
                flow.update(expires=time.monotonic() + (SIGNUP_IDLE_SECONDS if is_signup else 120), phrase=new_voice_challenge())
                return capture_page(f"{error} Check the device and Windows microphone permissions.", 503)
            flow.clear()
            return page("Microphone unavailable", f"{error} Check the device and Windows permissions, then retry.",
                        status=503)
        except storage.BiometricTemplateError:
            flow.clear()
            app.logger.warning("Biometric template failed verification.")
            return page("Biometric profile unavailable",
                        "An enrolled biometric template needs workstation maintenance.", status=503)
        except (RuntimeError, ValueError, OSError, KeyError, cv2.error, sqlite3.Error) as error:
            flow.clear()
            app.logger.warning("Browser capture or enrollment failed: %s", type(error).__name__)
            return page("Capture unavailable", "Check the camera and microphone connection and Windows permissions, then restart sign-in.", status=503)

    def capture_replacement(settings, presenter, stage, capture_deadline):
        modality = flow["modality"]
        if stage == "replacement-face":
            frames = browser_biometrics.capture_face(
                settings, flow["direction"], int(settings["face_samples_required"]))
            check_capture_deadline(capture_deadline)
            if not frames:
                raise ValueError("No usable replacement frames.")
        else:
            audio = browser_biometrics.capture_phrase(settings, flow["phrase"])
            check_capture_deadline(capture_deadline)
            if audio is None:
                flow.clear()
                return page("Replacement phrase did not match", "Restart verification from Profile.", status=403)
            flow["recordings"].append(audio)
            if len(flow["recordings"]) < 3:
                flow["phrase"] = new_voice_challenge()
                return redirect(url_for("capture", stage=stage), code=303)
        previous, deadline, recordings = flow["previous"], flow["expires"], flow["recordings"]
        flow.clear()
        if time.monotonic() >= deadline:
            raise TimeoutError("Restart verification from Profile.")
        with storage.BIOMETRIC_ENROLLMENT_LOCK:
            draft_id = storage.create_user(secrets.token_hex(16), True, enrollment_draft=True)["id"]
            try:
                if modality == "face":
                    FaceAuthenticator(float(settings["face_distance_threshold"])).enroll(
                        draft_id, frames, int(settings["face_samples_required"]), previous_template=previous)
                    shutil.copyfile(storage.user_voice_path(previous), storage.user_voice_path(draft_id))
                    version = presenter.get("voice_template_version", 0)
                else:
                    SpeakerVerifier(float(settings["voice_similarity_threshold"])).enroll(
                        draft_id, recordings, previous_template=previous)
                    shutil.copyfile(storage.user_face_path(previous), storage.user_face_path(draft_id))
                    version = VOICE_TEMPLATE_VERSION
                if time.monotonic() >= deadline:
                    raise TimeoutError("Restart verification from Profile.")
                storage.publish_replacement(presenter["id"], previous, draft_id, modality, version)
            finally:
                storage.delete_user(draft_id, draft_only=True)
        return redirect(url_for("profile"), code=303)

    def enroll(settings, current):
        with storage.BIOMETRIC_ENROLLMENT_LOCK:
            draft = storage.create_user(current["name"], consent_given=True, enrollment_draft=True)
            user_id = draft["id"]
            try:
                FaceAuthenticator(float(settings["face_distance_threshold"])).enroll(
                    user_id, current["frames"], int(settings["face_samples_required"]))
                SpeakerVerifier(float(settings["voice_similarity_threshold"])).enroll(
                    user_id, current["recordings"])
                device_preferences = {
                    f"browser_{key}": current[key]
                    for key in ("camera_index", "microphone_index") if key in current
                }
                storage.update_user(user_id, face_enrolled=True, voice_enrolled=True,
                                    voice_template_version=VOICE_TEMPLATE_VERSION, **device_preferences)
            finally:
                storage.delete_user(user_id, draft_only=True)

    def current_user(*, require_role=False):
        if not active or active["token"] != session.get("identity"):
            abort(403)
        user = storage.get_user(active["user_id"])
        if user is None or user.get("enrollment_draft") or "disabled_at" in user:
            active.clear()
            session.clear()
            abort(403)
        if require_role and active.get("role") not in storage.BROWSER_ROLES:
            abort(403)
        active["expires"] = time.monotonic() + user.get("browser_timeout_minutes", 15) * 60
        return user

    @app.route("/workspace", methods=["GET", "POST"])
    def workspace():
        user = current_user()
        if request.method == "POST":
            if show is not None and not show.stop.is_set():
                abort(409)
            role = request.form.get("role", "")
            if role not in storage.BROWSER_ROLES:
                abort(400)
            remaining = storage.select_browser_role(user["id"], role)
            if remaining:
                return page("Role change on cooldown", f"Try again in {remaining} seconds.", status=409)
            active["role"] = role
            return redirect(url_for("workspace"), code=303)
        token = session.get("csrf") or secrets.token_urlsafe(32)
        session["csrf"] = token
        cooldown = storage.login_lock_remaining({"login_locked_until": user.get("browser_role_locked_until", 0)})
        role = active.get("role")
        return render_template("workspace.html", person=user["name"], role=role,
                               roles=storage.BROWSER_ROLES, csrf=token, cooldown=cooldown,
                               tools=[(slug, tool.name) for slug, tool in role_tools.TOOLS.items()
                                      if tool.role == role])

    @app.get("/controls.js")
    def controls():
        return render_template("controls.js"), 200, {"Content-Type": "text/javascript; charset=utf-8"}

    @app.route("/tools/<slug>", methods=["GET", "POST"])
    def tool(slug):
        user = current_user(require_role=True)
        spec = role_tools.TOOLS.get(slug)
        if spec is None or spec.role != active.get("role"):
            abort(404)
        result = active.get("tool_result")
        if not result or result["slug"] != slug:
            result = None
        error, status = None, 200
        library = storage.list_presentations(user["id"]) if spec.source != "text" else []
        if request.method == "POST":
            action = request.form.get("action", "")
            if action == "save" and result:
                storage.save_tool_result(user["id"], slug, result["content"])
                return redirect(url_for("history"), code=303)
            if action not in {"generate", "regenerate"}:
                abort(400)
            nonce = active.pop("tool_nonce", None)
            if not nonce or nonce != (slug, request.form.get("nonce")):
                abort(409)
            try:
                if action == "regenerate":
                    if not result:
                        abort(409)
                    prompt = result["prompt"]
                else:
                    selected = request.form.get("document", "")
                    library_file = None
                    if selected:
                        names = dict(library)
                        if selected not in names:
                            abort(404)
                        library_file = (names[selected], storage.DATABASE_DIR / "presentations" / f"{selected}.pptx")
                    prompt = role_tools.build_prompt(spec, request.form, request.files.get("file"), library_file)
                if not generation.acquire(blocking=False):
                    abort(409)
                identity = active["token"]
                g.workspace_lock = False
                hardware.release()
                try:
                    generated = role_tools.generate(prompt, spec)
                finally:
                    hardware.acquire()
                    g.workspace_lock = True
                    generation.release()
                if (active.get("token") != identity or active.get("role") != spec.role
                        or active["expires"] <= time.monotonic()):
                    abort(403)
            except ValueError as exc:
                error, status = str(exc), 400
            except OSError:
                error, status = "The document could not be read. Upload it again.", 400
            except role_tools.ProviderUnavailable as exc:
                error, status = str(exc), 503
            else:
                storage.record_tool_generation(user["id"])
                active["tool_result"] = {"slug": slug, "prompt": prompt, "content": generated}
                return redirect(url_for("tool", slug=slug), code=303)
        nonce = secrets.token_urlsafe(32)
        active["tool_nonce"] = (slug, nonce)
        return render_template("tool.html", slug=slug, tool=spec, error=error,
                               result=result["content"] if result else None, nonce=nonce,
                               library=library, csrf=session["csrf"], notice=role_tools.NOTICE), status

    @app.get("/history")
    def history():
        user = current_user(require_role=True)
        entries = [
            (identifier, role_tools.TOOLS[name].name if kind == "tool" else name,
             datetime.fromtimestamp(stamp, timezone.utc), kind)
            for identifier, name, stamp, kind in storage.history_entries(user["id"])
            if kind == "presentation" or name in role_tools.TOOLS
        ]
        return render_template("history.html", entries=entries)

    @app.route("/history/presentation/<identifier>", methods=["GET", "POST"])
    def presentation_history(identifier):
        user = current_user(require_role=True)
        row = storage.show_details(user["id"], identifier, delete=request.method == "POST")
        if not row:
            abort(404)
        if request.method == "POST":
            return redirect(url_for("history"), code=303)
        return render_template("presentation_history.html", show=row, csrf=session["csrf"],
                               started=datetime.fromtimestamp(row["started"], timezone.utc),
                               ended=datetime.fromtimestamp(row["ended"], timezone.utc),
                               commands=[(datetime.fromtimestamp(stamp, timezone.utc), command, outcome, latency)
                                         for stamp, command, outcome, latency in storage.show_commands(user["id"], identifier)])

    @app.route("/history/<result_id>", methods=["GET", "POST"])
    def history_result(result_id):
        user = current_user(require_role=True)
        saved = storage.get_tool_result(user["id"], result_id)
        if not saved:
            abort(404)
        slug, result = saved
        if slug not in role_tools.TOOLS:
            abort(404)
        if request.method == "POST":
            storage.delete_tool_result(user["id"], result_id)
            return redirect(url_for("history"), code=303)
        return render_template("history_result.html", name=role_tools.TOOLS[slug].name,
                               result=role_tools.plain_result(result), result_id=result_id,
                               notice=role_tools.NOTICE, csrf=session["csrf"])

    @app.get("/export/<kind>/<identifier>/<extension>")
    def export(kind, identifier, extension):
        user = current_user(require_role=True)
        if extension not in {"pdf", "docx", "txt"}:
            abort(404)
        if kind == "saved":
            data = storage.get_tool_result(user["id"], identifier)
        elif kind == "current":
            current = active.get("tool_result")
            data = (identifier, current["content"]) if (
                current and current["slug"] == identifier
                and role_tools.TOOLS[identifier].role == active["role"]) else None
        else:
            abort(404)
        if not data or data[0] not in role_tools.TOOLS:
            abort(404)
        slug, result = data
        output, media = role_tools.export_result(role_tools.TOOLS[slug].name, result, extension)
        return send_file(output, mimetype=media, as_attachment=True, download_name=f"{slug}.{extension}")

    @app.route("/settings", methods=["GET", "POST"])
    def settings():
        user = current_user(require_role=True)
        choices = (5, 10, 15, 30)
        if request.method == "POST":
            action = request.form.get("action")
            if action == "discover":
                try:
                    active["devices"] = browser_biometrics.discover_devices(storage.load_settings())
                except (cv2.error, OSError, RuntimeError, ValueError):
                    app.logger.warning("Browser device discovery failed.")
                    return page("Device discovery unavailable", "Check Windows camera and microphone access.", status=503)
                return redirect(url_for("settings"), code=303)
            if action == "devices":
                cameras, microphones = active.get("devices", ((), ()))
                camera = request.form.get("camera", "")
                microphone = request.form.get("microphone", "")
                if camera not in {str(index) for index in cameras} | {""} or microphone not in (
                        {str(index) for index, _ in microphones} | {""}):
                    abort(400)
                storage.update_user(
                    user["id"],
                    browser_camera_index=int(camera) if camera else int(storage.load_settings()["camera_index"]),
                    browser_microphone_index=int(microphone) if microphone else None,
                )
                return redirect(url_for("settings"), code=303)
            minutes = request.form.get("minutes", "")
            if minutes not in {str(choice) for choice in choices}:
                abort(400)
            storage.update_user(user["id"], browser_timeout_minutes=int(minutes))
            active["expires"] = time.monotonic() + int(minutes) * 60
            return redirect(url_for("settings"), code=303)
        return render_template("settings.html", choices=choices, csrf=session["csrf"],
                               minutes=user.get("browser_timeout_minutes", 15),
                               devices=active.get("devices"),
                               camera=user.get("browser_camera_index"),
                               microphone=user.get("browser_microphone_index"))

    @app.route("/profile", methods=["GET", "POST"])
    def profile():
        user = current_user(require_role=True)
        profile_fields = dict(name=user["name"], account_reference=user["id"], csrf=session["csrf"],
                              role=active["role"], roles=storage.BROWSER_ROLES)
        if request.method == "POST":
            try:
                storage.rename_presenter(user["id"], request.form.get("name", ""))
            except ValueError as error:
                return render_template("profile.html", **profile_fields, error=str(error)), 400
            return redirect(url_for("profile"), code=303)
        return render_template("profile.html", **profile_fields)

    @app.post("/profile/biometrics")
    def replace_biometrics():
        user = current_user(require_role=True)
        if show is not None and (not show.stop.is_set() or show.worker and show.worker.is_alive()):
            abort(409)
        modality = request.form.get("modality")
        if modality not in {"face", "voice"}:
            abort(400)
        token = secrets.token_urlsafe(32)
        session["flow"] = token
        flow.clear()
        flow.update(token=token, mode="replace", presenter=user, stage="face",
                    direction=secrets.choice((-1, 1)), expires=time.monotonic() + REPLACEMENT_PHASE_SECONDS,
                    previous=user.get("template_id", user["id"]), modality=modality,
                    identity=active["token"])
        return redirect(url_for("capture", stage="face"), code=303)

    @app.route("/profile/delete", methods=["GET", "POST"])
    def delete_account():
        user = current_user(require_role=True)
        if show is not None and not show.stop.is_set():
            abort(409)
        if request.method == "GET" or request.form.get("confirm") != "on":
            return page("Delete account",
                        "Your account will be disabled immediately after verification. Data removal is scheduled after 30 days.",
                        [("confirm", "I confirm I want to delete my account", "checkbox")],
                        "Verify face and voice")
        token = secrets.token_urlsafe(32)
        session["flow"] = token
        flow.clear()
        flow.update(token=token, mode="delete", presenter=user, stage="face",
                    direction=secrets.choice((-1, 1)), expires=time.monotonic() + 120)
        return redirect(url_for("capture", stage="face"), code=303)

    @app.route("/presentations", methods=["GET", "POST"])
    def presentations():
        user = current_user(require_role=True)
        entries = storage.list_presentations(user["id"])
        error = None
        if request.method == "POST":
            selected = request.form.get("presentation")
            if selected is not None:
                if selected not in {item[0] for item in entries}:
                    abort(404)
                active["presentation"] = selected
                return redirect(url_for("presentations"), code=303)
            upload = request.files.get("file")
            if upload is None:
                error = "Choose a PowerPoint .pptx file."
            else:
                try:
                    storage.save_presentation(user["id"], upload.filename, upload.stream)
                    session["uploaded_presentation"] = upload.filename
                except ValueError as exc:
                    error = str(exc)
                except (OSError, sqlite3.Error):
                    app.logger.warning("Presentation upload could not be saved.")
                    return page("Upload unavailable", "Check local storage access and try again.", status=503)
                else:
                    return redirect(url_for("presentations"), code=303)
        return render_template(
            "presentations.html", entries=entries, csrf=session["csrf"], error=error,
            uploaded=session.pop("uploaded_presentation", None),
            selected=active.get("presentation"),
        ), 400 if error else 200

    @app.post("/logout")
    def logout():
        user = current_user()
        if show is not None and not show.stop.is_set():
            show.close("logout")
        active.clear()
        if flow.get("token") == session.get("flow"):
            flow.clear()
        session.clear()
        storage.record_session_end(user["id"])
        return redirect(url_for("landing"), code=303)

    @app.get("/analytics")
    def analytics():
        user = current_user(require_role=True)
        page_number = request.args.get("page", default=1, type=int)
        if not 1 <= page_number <= 1_000_000:
            abort(400)
        failed, entries = storage.presenter_activity(user["id"], (page_number - 1) * 50)
        return render_template(
            "analytics.html", failures=failed,
            metrics=storage.show_analytics(user["id"]),
            entries=[(datetime.fromtimestamp(stamp, timezone.utc).strftime("%Y-%m-%d %H:%M UTC"),
                      event.replace("_", " ").capitalize(), detail) for stamp, event, detail in entries[:50]],
            previous=page_number - 1, following=page_number + 1 if len(entries) > 50 else None,
        )

    @app.post("/cancel")
    def cancel():
        if flow and flow["token"] == session.get("flow"):
            flow.clear()
            session.pop("flow", None)
        return redirect(url_for("start"), code=303)

    @app.route("/show", methods=["GET", "POST"])
    def presentation():
        nonlocal show
        user = current_user(require_role=True)
        owns_show = show is not None and show.user["id"] == user["id"]
        if request.method == "POST":
            action = request.form.get("action")
            if action in {"confirm", "end", "pause", "resume"}:
                if not owns_show or show.stop.is_set() or request.form.get("show_id") != show.identifier:
                    abort(409)
                try:
                    show.dispatch("end" if action == "confirm" else action,
                                  confirmed=action == "confirm")
                except ValueError as exc:
                    return page("Presentation", str(exc), status=409)
                return redirect(url_for("presentation"), code=303)
            if show is not None and (not show.stop.is_set() or show.worker and show.worker.is_alive()):
                return page("Presentation", "End the current presentation and wait for its device to close.", status=409)
            deck_id = active.get("presentation")
            decks = dict(storage.list_presentations(user["id"]))
            if deck_id not in decks:
                return redirect(url_for("presentations"), code=303)
            mode = request.form.get("mode")
            if action == "check_devices":
                settings = storage.load_settings()
                camera = user.get("browser_camera_index", settings["camera_index"])
                settings["camera_index"] = camera
                try:
                    cameras, microphones = browser_biometrics.discover_devices(settings)
                except (RuntimeError, OSError, cv2.error):
                    return page("Device check unavailable", "Check Windows device permissions and try again.", status=503)
                return render_template("show.html", deck=decks[deck_id], csrf=session["csrf"],
                                       devices=(cameras, microphones),
                                       camera=camera,
                                       microphone=user.get("browser_microphone_index"))
            if action == "start" and mode == "voice":
                phrase = new_voice_challenge()
                active["show_challenge"] = (phrase, deck_id, time.monotonic() + 15)
                return render_template("show.html", deck=decks[deck_id], csrf=session["csrf"], phrase=phrase)
            if action == "voice_check":
                challenge = active.pop("show_challenge", None)
                if not challenge or challenge[1] != deck_id or challenge[2] <= time.monotonic():
                    return page("Voice check expired", "Start Voice Control again.", status=408)
                mode = "voice"
            elif action != "start" or mode != "gesture":
                abort(400)
            try:
                settings = storage.load_settings()
                if mode == "voice":
                    settings["microphone_index"] = user.get("browser_microphone_index")
                    audio = browser_biometrics.capture_phrase(settings, challenge[0])
                    if time.monotonic() >= challenge[2]:
                        raise TimeoutError
                    verified = audio is not None and browser_biometrics.verify_speaker(settings, user, audio)
                    if time.monotonic() >= challenge[2]:
                        raise TimeoutError
                    if not verified:
                        return page("Voice Control denied", "Voice or phrase could not be verified.", status=403)
                show = BrowserPresentation(user, mode, settings,
                                           evaluation_bind=bind_observation if evaluation_observer else None)
                show.deck = decks[deck_id]
                show.launch(deck_id, active["role"])
            except TimeoutError:
                return page("Voice check timed out", "Start Voice Control again and read the phrase when prompted.",
                            status=408)
            except (MicrophoneInitializationError, MicrophoneCaptureError) as error:
                app.logger.warning("Voice Control microphone failed: %s", type(error).__name__)
                return page("Microphone unavailable", f"{error} Check the selected input and Windows permissions.",
                            status=503)
            except (ValueError, OSError, RuntimeError, sqlite3.Error):
                app.logger.exception("Browser presentation startup failed.")
                return page("Presentation unavailable", "Check PowerPoint and the selected capture device.", status=503)
            return redirect(url_for("presentation"), code=303)
        if owns_show:
            return render_template("show.html", deck=show.deck, csrf=session["csrf"],
                                   current=show.status(), mode=show.mode)
        decks = dict(storage.list_presentations(user["id"]))
        return render_template("show.html", deck=decks.get(active.get("presentation")), csrf=session["csrf"])

    @app.get("/show/status")
    def presentation_status():
        user = current_user(require_role=True)
        if show is None or show.user["id"] != user["id"]:
            abort(404)
        return show.status()

    @app.post("/show/setup")
    def presentation_setup():
        nonlocal show
        current_user(require_role=True)
        if show is not None:
            if not show.stop.is_set() or show.worker and show.worker.is_alive():
                abort(409)
            show = None
        return redirect(url_for("presentation"), code=303)

    def stop_presentation():
        if show is not None:
            if not show.stop.is_set():
                show.close("server_shutdown")
            if show.worker and show.worker is not threading.current_thread():
                show.worker.join(timeout=3)
                if show.worker.is_alive():
                    app.logger.warning("Presentation device worker did not stop before shutdown.")

    app.extensions["stop_presentation"] = stop_presentation

    return app


def run() -> None:
    with storage.lock_presenter_workspace():
        migrate_biometrics()
        storage.recover_enrollment_drafts()
        storage.purge_disabled_presenters()
        storage.recover_presentation_uploads()
        storage.recover_shows()
        app = create_app()
        try:
            serve(app, host="127.0.0.1", port=8765, threads=4,
                  max_request_body_size=storage.MAX_PRESENTATION_BYTES + 128 * 1024,
                  clear_untrusted_proxy_headers=True)
        finally:
            app.extensions["stop_presentation"]()


if __name__ == "__main__":
    run()
