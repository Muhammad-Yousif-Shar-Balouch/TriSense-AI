# TriSense AI defense checklist

Use a Windows workstation with desktop PowerPoint, the Python environment and models described in README.md, a webcam and a microphone. Rehearse with disposable decks and profiles and consenting test presenters.

| Step | Action | Expected result |
|---|---|---|
| Setup | Open PowerPoint, clear startup dialogs, check device access. | Desktop PowerPoint and both capture devices are available. |
| Startup | Run python main.py in the project environment and select a disposable deck. | The welcome screen shows the selected file. |
| Registration and login | Obtain consent, complete both captures, authenticate, and try a nonmatching presenter in a separate attempt. | A complete matching profile receives access. A failed match is denied. |
| Voice control | Use the configured wake word and exercise Start, Next, Previous and Stop. Retry without the wake word and with a nonmatching speaker. | Allowed commands affect the selected show. Rejected commands leave it unchanged. |
| Gesture control | Exercise the programmed gestures. Repeat with a second consenting participant visible and with the presenter out of frame. | Commands follow the shipped identity, proximity and presence checks. |
| Permissions | Select a test preset that denies an action and attempt it. | The app reports the denial and the slide does not change. |
| Account deletion | Confirm deletion of a disposable browser profile, complete fresh face and voice challenges, then retry login. | Access is denied after disabling. Purge timing is verified separately with a controlled clock. |
| Interruption | Close the slideshow and test explicit restart. In a separate run, unplug and reconnect a capture device. | Failure is visible and other decks are unaffected. |

For PowerPoint error 0x80080005, open desktop PowerPoint in the same Windows session and clear any dialogs before retrying. For capture failures, check the Windows default input and desktop-app permissions. Log failed stages in REMEDIATION.md. The full rehearsal and biometric performance measurements remain open.
