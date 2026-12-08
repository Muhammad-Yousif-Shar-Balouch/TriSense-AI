# TriSense AI

TriSense AI targets a local Flask browser application on Windows under SRS v1.2. The repository also includes the Tkinter application for existing presentation workflows and migration testing. Biometric inference runs locally on the CPU.

> **Proposal note:** No proposal file was present in the supplied project folder or chat artifacts. This implementation follows the detailed requirements in the project brief; proposal-specific requirements still need to be cross-checked when the official document is available.

## What is implemented

- Tkinter desktop workflow: welcome, consent-based registration, face/voice enrollment, staged authentication, domain/role selection, and control dashboard.
- Webcam face recognition using OpenCV's LBPH face recognizer. Enrollment stores local LBPH model templates, not webcam recordings. The default face-distance cutoff is configurable.
- ECAPA-TDNN speaker embeddings using SpeechBrain. Enrollment/authentication audio remains in memory; only the normalized speaker template is saved.
- Face-first, voice-second authorization. Select a saved complete profile first so face and voice checks are bound to the same user ID; a failed stage leaves access denied. Every voice command is speaker-verified against that same profile before execution; a rejected speaker never executes the command.
- MediaPipe Tasks hand landmarks with a stability window and cooldown: open palm starts, closed fist pauses, V sign advances, and index-point goes back. Gesture control requires an authenticated session and exactly one detected face and hand. The shipped settings additionally require a fresh match to the signed-in face and that the detected hand is near that face. Existing installations retain their configured settings.
- Vosk recognizes configured command phrases offline. Always use the configured wake word in hands-free voice mode. Holding push-to-talk allows short phrases without the wake word. Commands still require a matching speaker in an authenticated session and the configured voice-command permission. Single-word commands require push-to-talk.
- JSON domain and role selections act as presenter-selected command presets. They do not grant administrative authority. A preset can specify a `manual` action list. Presets without that key retain their existing manual behavior by using the voice-command list.
- PowerPoint COM control when an active PowerPoint presentation is available. When PowerPoint is unavailable, the command fails with a visible error.
- A **Select PowerPoint file** button on the Welcome screen lets the presenter choose an existing `.ppt` or `.pptx`; Start opens and controls that selected presentation.

LBPH and voice similarity thresholds require calibration for the actual room, camera, microphone, and enrolled speakers. Login matches the speaker across spoken phrases and cannot prevent replay attacks.

## Requirements and setup

The Tkinter application uses `python main.py`. For the browser application, install the same requirements, exit Tkinter, run `python web_app.py`, and open `http://127.0.0.1:8765`. Use the exact loopback address. Stop the browser server before starting Tkinter again.

The browser supports sign-up and login using the local camera and microphone, role selection with cooldown, device and inactivity settings, private PowerPoint uploads, role tools, and owner-only History and Analytics. Administrator-assisted biometric replacement is disabled in this SRS release.

### Browser presentations

Sign in, choose a role, then use **Presentations** to upload and select a PPTX. Open **Start Presentation** and select **Voice** or **Gesture**. Voice mode requires a fresh spoken phrase before PowerPoint starts. Keep the control page open while presenting. It shows the current slide and command feedback. Changing modes requires ending the current presentation first.

| Action | Voice | Gesture |
|---|---|---|
| Start | Start presentation | Thumbs up |
| End request | End presentation | Thumbs down |
| Pause | Pause | Closed fist |
| Resume | Resume | Open palm |
| Next | Next slide | Index finger up |
| Previous | Previous slide | Index and middle fingers up |
| Jump | Go to slide plus an English number | Unavailable |
| Zoom in | Zoom in | Thumb and index pinch |
| Zoom out | Zoom out | Index, middle, and ring fingers up |

Use the browser button to start the show. A Start command during a running show leaves it unchanged. Hold each gesture for one second. Confirm an End request on the control page within the provisional 15-second window. Navigation is blocked during a pause. Zoom requests are rejected pending the SRS feasibility decision. History stores actual presentation sessions and command outcomes alongside saved role-tool results.

Live Office commands passed on a disposable deck, including a Flask lifecycle test with fixture biometrics. Live voice and gesture authorization still need consented acceptance testing.

### Gemini role tools

The deployer configures `GEMINI_API_KEY` and `TRISENSE_GEMINI_MODEL` in the server process environment. The key stays server-side. The operator must use an account permitted to access the Gemini API. Browser generation sends the tool instruction, selected options, and source text only after the user chooses **Generate** or **Generate again**. Document text is extracted locally from supported PPTX, PDF, DOCX or UTF-8 TXT inputs. The app does not send enrolled biometrics or raw document files.

Tool results can be saved to History and exported to PDF, DOCX or TXT. A missing key or model returns a message in the tool screen. Live Gemini generation has not been verified with a configured deployment account.

Use 64-bit Python 3.11 or 3.12 on Windows. The application was dependency-tested on Python 3.11; Python 3.13 has not been validated.

From the project directory:

```powershell
py -3.11 -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install --upgrade pip
python -m pip install -r requirements.txt
python main.py
```

On the Welcome screen, choose **Select PowerPoint file** to pick an existing presentation. After authentication, **Start presentation** opens and runs that selected file in desktop PowerPoint.

SpeechBrain downloads the public ECAPA model on first voice enrollment/verification and stores it under `models\speechbrain-ecapa`. The hand-landmarker task model is downloaded from Google's MediaPipe model host and the small English Vosk model from Alpha Cephei the first time the control dashboard starts. Internet access is needed for these first downloads. Subsequent use is local.

### Offline voice-command model

The app downloads and extracts Vosk's small English model (about 40 MB) automatically from the official model host:

<https://alphacephei.com/vosk/models>

If automatic setup is blocked, download and extract the model manually to:

```text
models\vosk-model-small-en-us-0.15\
```

Speaker verification still uses the separate ECAPA model.

## Presenter workflow

1. Register a presenter and give local biometric storage consent. Signup stays a draft until both face and voice are enrolled. Display names are unique.
2. Select **Capture face samples**. Look straight at the webcam and keep one face in the frame while the app collects samples and checks for duplicate registrations.
3. Select **Enroll / re-enroll voice**. Wait for **Recording now** and read the displayed commands for each of the three samples. The app checks the resulting speaker template against saved voices. Raw audio is discarded after processing.
4. Select **Authenticate presenter**. Look straight at the camera with one face in view. The app waits up to five seconds for a fresh face frame and checks it against the selected profile before starting microphone capture. Speak a full sentence in your normal voice when **Recording now** appears. Three failed biometric checks lock the profile for five minutes. Capture timeouts and cancellations do not count.
5. Select domain and role. The matching profile from `database\permissions.json` is persisted with the user.
6. Select **Start presentation**, then choose **Gesture**, **Voice**, or **Manual**. **Change mode (M)** switches input, and **Use last choice** recalls the saved selection. In Gesture mode, hold a gesture for 0.5 seconds. The camera shows detected hand landmarks and the meter shows hold or cooldown. Thumbs up is an additional Start pose. In Voice mode, say **slide start**, **slide stop**, **slide next**, or **slide previous** as a stand-alone phrase. Each voice command is checked against the authenticated speaker. Use **Mute microphone** or enable **Hold Ctrl for one-word commands**, then hold **Ctrl** and say just **next**, **previous**, **start**, or **stop**. Manual mode supports dashboard buttons, arrow keys, and PowerPoint's native controls.
7. If PowerPoint is unavailable, start desktop PowerPoint and retry after the application can connect.


## Configuration and local data

Voice command text is available in the current dashboard session. The app does not write transcripts or speaker-match scores to disk. Older installs may still have a `database/voice_debug.log` that an authorized operator can review under the project's retention policy.

To manage an existing profile, authenticate as that presenter and select **Manage presenter profile** on the dashboard. Access requires the current face and voice.

### Enrollment recovery

Only one TriSense AI desktop process can use a local presenter store at a time. After an interruption, close any remaining TriSense AI window and restart. Once it holds the Windows workspace lock, the app removes unpublished enrollment records and only their associated template files. Published presenter profiles are preserved. If Windows prevents cleanup, resolve the reported file access issue and restart to retry.

- `database/settings.json` stores the last mode, wake word, confidence threshold, push-to-talk, and camera preview preferences. Existing camera, biometric, gesture frame count, gesture face identity and hand proximity settings also live here. To use a separately installed Hindi or Urdu Vosk model, set `voice_command_model_path` to its model directory and restart. The bundled English model may mishear Hindi and Urdu speech.
- `database\permissions.json`: permitted gestures and voice commands for each domain/role. Voice commands currently allow start, pause, next, and previous for every configured role.
- `database/users.sqlite3` stores profile metadata, template paths and login counters. Existing `database/users.json` records are imported once on first access. The old JSON file is retained as the migration source.
- Under `%USERPROFILE%\AppData\Local\TriSenseAI-<store-id>`, `face_encodings` holds OpenCV LBPH templates and `voice_profiles` holds normalized ECAPA templates. On startup the app copies legacy templates, verifies their bytes, updates SQLite references, and then removes the verified legacy copies. The Windows access list is limited to the running account. Restart under the same Windows account to retry an interrupted migration.
- `models\`: downloaded model assets. Keep these local; biometric profiles are not uploaded.

To delete your account in the browser, open **Profile**, choose **Delete account**, confirm, and complete fresh face and voice checks. Successful verification disables the account and signs you out. The app purges eligible accounts on startup and during periodic browser request checks at or after 30 days. Purge removes stored templates, uploads, presentation sessions and command events, saved role-tool results, activity records, and matching legacy migration records.

## Troubleshooting

- **Webcam unavailable:** close other camera apps; change `camera_index` in `database\settings.json`.
- **OpenCV face module unavailable:** install `opencv-contrib-python` (not only `opencv-python`).
- **Microphone capture error:** check Windows microphone privacy permissions and the default input device. Audio is resampled to the models' required 16 kHz rate.
- **Speaker model download failure:** check internet access and retry voice enrollment.
- **Voice commands unavailable:** check the Vosk model directory and install `vosk` from `requirements.txt`.
- **PowerPoint control:** choose a `.ppt` or `.pptx` on the Welcome screen; Start opens and runs that file in desktop PowerPoint. If no file is selected, Start can control a presentation already open in PowerPoint. Pause and slide navigation require a running slideshow. Next/Previous automatically resume a paused or blacked-out slideshow so a pause no longer blocks the next slide command. If COM control cannot connect, the UI reports an error. The first successful command binds the controller to that deck. To switch decks, select the new file in TriSense AI. The four gestures are separate: open palm starts, closed fist pauses, V sign moves to the next slide, and index-point moves to the previous slide. Gestures must remain steady for the configured number of frames.
- **Voice works but gestures do not:** show exactly one hand and keep one face visible in the camera. With the shipped configuration the visible face must match the signed-in profile and the detected hand must be near that face.
- **Control actions no longer trigger re-authentication:** a missed face or gesture only ignores that single action. Use the dashboard's **Sign out** button when you actually want to end the session.

## Testing status

Pure permission and fail-closed authorization tests can run without camera, microphone, or downloaded models:

```powershell
python -m unittest discover -s tests -v
```

End-to-end biometric and hardware tests must be run on the target Windows workstation with the webcam, microphone, and first-run model downloads available. No hardware authentication result is simulated.

## Windows browser acceptance

From the project directory run Start_TriSense.bat or `.\.venv\Scripts\python.exe web_app.py`. Open http://127.0.0.1:8765/. Press Ctrl+C in the server terminal to stop it. Restart after source or template changes because normal operation caches templates. Run under the same Windows account used for biometric storage. Core workflows use local files and models. Desktop PowerPoint is required for presentation control. Configure GEMINI_API_KEY and TRISENSE_GEMINI_MODEL only if testing role-tool generation.

Use consented participants and disposable decks and accounts for destructive tests. If a step fails, record its route or screen, browser and Windows versions, time, action, visible error and matching server log message. Leave recordings, face images, tokens and credentials out of the report.

| Where and what to do | Expected behavior and evidence | SRS |
|---|---|---|
| Landing. Open Start Presentation with Enter. Try Escape, Sign up and Login. | The dialog opens and restores focus when dismissed. Both entry choices open the correct form. Record any focus loss or broken link. | FR-002 |
| Sign up. Give consent and follow the face movement and voice phrase prompts. Then log in with the enrolled identity. | Each successful step advances only after backend verification. Record the step and visible feedback if capture fails, times out or cannot proceed. | FR-007, FR-008, FR-013, FR-019 |
| Workspace. Choose each role as permitted. Test role change through Profile. | The selected workspace opens with its assigned tools. A cooldown gives feedback. Record any incorrect tool assignment or role. | FR-025, FR-027, FR-031 |
| Presentations. Upload and select a disposable PPTX. Try a disposable unsupported file. | The valid deck is listed and selectable. Invalid files are rejected without appearing in the library. | FR-036, FR-040 |
| Start Presentation. Try Voice and Gesture in separate sessions. Pause, resume and confirm End. | PowerPoint opens the selected deck. Compare slide changes and visible command feedback with the deck. Record device errors or interruption if they occur. Zoom is pending feasibility. | FR-041, FR-042, FR-043, FR-047 |
| History and Analytics. Open a finished session and compare its outcomes with the totals and Activity Log. | Records and totals reflect your own activity. Record any missing or incorrect events. | FR-065, FR-068, FR-089 |
| Role tools. Use authorized Gemini configuration and disposable source text. Generate, regenerate, save and open each export. | Output appears after Generate. Compare each export with the saved result and record provider errors without credentials. | FR-083, FR-085 |
| Settings and Profile. Save settings and reopen them. Try re-enrollment and cancel at a verification step. | Settings persist. Cancellation leaves the enrolled templates usable. Use a disposable account for a completed replacement or deletion. | FR-071, FR-074, FR-075, FR-077 |
| Log out. Then reopen a protected workspace URL. | The application denies access until a new login and role selection. | FR-003, SEC-006 |

### FYP navigation deck

Upload TriSense_Demo_Navigation.pptx from this directory and select it under Presentations. On Start Presentation, use Check device availability before launch. Camera open and audio enumeration are separate from frame delivery and recording. Confirm the microphone by completing the Voice phrase challenge. Choose one mode, then open Voice and gesture commands on the control screen. On the five-slide deck, go from slide 1 to slide 2, return to slide 1, and try Pause and Resume. In Voice mode say Go to slide three to verify a direct jump. Request End, confirm in the browser, check History, then start a separate session in the other mode. Zoom remains pending the SRS feasibility test.
