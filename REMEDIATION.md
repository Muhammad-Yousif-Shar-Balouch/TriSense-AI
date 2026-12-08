# TriSense AI remediation tracker

Baseline `python -m unittest discover -s tests -v` on the project virtual environment passed 44 tests in 2.967 seconds before edits.

Rulebook revision `771f8f9591864d0fc8c1d529ba9ed2de7106894c`.

## Core browser presentation continuation

- F06: live disposable-deck COM passed new slide-position, goto, strict-pause, resume and end checks. Integrated Flask routes started live Office, paused, resumed and ended after confirmation, then verified persisted History. Biometric and device inputs were fixtures. Office process restart remains open.
- F07 and F11: browser workers use selected devices. Automated tests covered exact voice-command routing and speaker rejection, expanded pose recognition and hold, and mode exclusivity. Live, consented browser acceptance remains open. FR-094 protections and pending approval remain in force.
- History, analytics and audit entries now record actual session and command outcomes, including failure and interruption. New command latency records need a representative evaluation.
- Final regression: 99 passed in 7.085 seconds; dependency consistency passed. Live Gemini, full accessibility, representative latency and accuracy, zoom feasibility, and formal SRS acceptance remain open.

## Protected storage and workspace continuation

- SEC-002 migration is wired into both application entry points. Real Windows ACL checks and interrupted migration recovery passed on disposable data. No existing presenter was migrated or deleted during verification.
- Browser device choices, role-scoped Gemini tools, saved-result History, exports, and owner-only activity data are connected. No live Gemini call was made, and no live biometric or Office workflow was rerun.
- `.venv/Scripts/python.exe -m unittest discover -s tests -q` passed 94 tests in 12.163 seconds; `pip check` found no broken requirements. The disposable Waitress smoke passed and rejected anonymous protected routes. See IMPLEMENTATION_PROGRESS.md for the exact continuation point.

## Strict SRS checkpoint

- The requested double-copy filename was not present. The two available SRS v1.2 copies in the FYP documents directory had identical Word document XML. SRS v1.2 is still pending formal approval.
- FR-077 and FR-078 now have a browser deletion workflow with explicit confirmation, fresh face and voice verification, immediate disablement, and session revocation. FR-079 purges eligible implemented data at or after 30 days on application startup or a periodic browser request. Existing Tkinter immediate account deletion was removed.
- Existing F16 recovery internals and regression tests are retained for review. Its Tkinter entry and approval CLI are disabled under FR-022 and SEC-001. Historical F16 verification records below describe the earlier implementation and do not authorize enabling it.
- FR-020 and FR-090 now have unknown-account and login outcome events. The full Activity Log remains open. SEC-002 Windows-profile storage and protection are open, and no existing biometric data was relocated.

## Flask alignment checkpoint

- Baseline rerun passed 74 tests before changes. The final run of `.venv/Scripts/python.exe -m unittest discover -s tests -q` passed 82 tests in 3.926 seconds. `pip check` reported no broken requirements.
- A disposable Waitress server returned HTTP 200 on loopback and denied a second local workspace lease. The first harness received HTTP 200 but raced Windows file-handle cleanup during shutdown. The bounded cleanup retry passed.
- Browser sign-up, login, role selection, inactivity settings, profile updates and private uploads are wired. Tests used temporary SQLite, a real PPTX fixture and isolated biometric doubles. Live browser hardware verification is open.
- FR-094 remains a proposed deviation. Tkinter gesture safeguards remain enabled. See IMPLEMENTATION_PROGRESS.md for the working architecture and continuation point.

## SRS v1.2 alignment

- Mapped 94 functional, 13 nonfunctional, 5 safety, and 11 security requirements from the supplied DOCX. The document records v1.2 approval as pending.
- FR-017 now creates a five-minute lock after three failures. Existing stored lock expiry times remain valid. The regression covers rejection during the lock, expiration at the boundary, and a fresh attempt after expiration.
- `.venv/Scripts/python.exe -m unittest discover -s tests -q` passed 74 tests in 3.780 seconds after the change.
- The SRS requires a Flask/browser application with four role workspaces, whereas the current project is Tkinter. Resolve migration scope and the FR-094 conflict before replacing the desktop entry point or changing existing gesture safeguards.

## FYP integration checkpoint

| Item | Status | Evidence and next action |
|---|---|---|
| Regression baseline and final suite | VERIFIED | `.venv/Scripts/python.exe -m unittest discover -s tests -q` passed 73 baseline tests and 74 after the PowerPoint diagnostic change. `pip check` reported no broken requirements. Git metadata was unavailable. |
| F06 desktop PowerPoint | PARTIALLY VERIFIED | Office x64 16.0.20625.20142 and Python 3.11.5. Outside the workspace sandbox, live COM verified start, next, previous, pause, two-deck isolation, rejection after slideshow closure, and explicit restart. A first two-deck harness retained a stale COM object and failed. The rerun used the controller's fresh connections and passed. Recovery after terminating the Office process remains unverified. The controller now reports 0x80080005 while retaining the original cause. |
| F07 microphone | PARTIALLY VERIFIED | Outside the sandbox real PortAudio callbacks received frames through MME, DirectSound and WASAPI. WDM-KS produced no callback during the two-second probe. No audio was saved. End-to-end speaker enrollment, matching and commands require a consenting presenter. |
| F11 camera | PARTIALLY VERIFIED | Real DirectShow capture returned a 640x480 BGR frame. No image was saved. Live biometric and multi-person gesture authorization require consenting participants. |
| F16 recovery | BLOCKED | The administrator policy is implemented. Owner-designated account SIDs and consenting test participants are still required for provisioning and live acceptance. |
| Approved SRS mapping | BLOCKED | The supplied attachment is an integration brief. Section-level traceability is available in REQUIREMENTS_TRACEABILITY.md. Awaiting the approved SRS the owner said they will provide. |
| Defense and release | PARTIALLY VERIFIED | FYP_DEMO_CHECKLIST.md contains the rehearsal procedure. Full accessibility, clean installation, sustained performance and the combined hardware workflow remain open. |

## Release continuation

| Finding | Remaining issue | Current action | Implementation status | Verification | Remaining blocker |
|---|---|---|---|---|---|
| F10 | Interrupted unpublished enrollment | Recover draft-owned files under an OS workspace lease | Implemented | Windows lock contention, forcibly terminated process, partial files, repeat recovery, error and retry exercised with synthetic records | Physical power-loss behavior was not tested |
| F16 | Legacy ownership and biometric replacement | Restrict issuance to elevated, designated Windows account SIDs after in-person verification | Implemented | Disposable SQLite approval, replay protection, cancellation and publication tests. Real unelevated CLI exited 1. Mocked elevated account allowlist and handle cleanup passed | Provision designated SIDs and run the complete device-backed workflow on target Windows |
| F06 | Live Office | Prevent navigation from launching Office on disconnect | Automated correction verified | COM fixtures passed. Real DispatchEx returned -2146959355, Server execution failed | Run multi-deck and restart acceptance on a workstation with functioning desktop PowerPoint |
| F07 | Live audio and invalid buffers | Fail closed on corrupted or interrupted input and close the stream | Automated correction verified | Synthetic invalid input test passed. PortAudio detected a default input but stream open failed with -9999 (MME error 1) | Restore audio input permissions or drivers, then test consented recordings and unplug/reconnect |
| F11 | Camera and fresh authorization | Reject invalid and stale frames and discard buffers on capture failure | Automated correction verified | Real DirectShow device returned one 640x480 BGR frame. Synthetic expiry test passed | Run multi-person and authorized gesture workflows with consenting subjects |
| Accessibility | Keyboard, focus, Windows assistive technology | Enable registration tab keyboard traversal | Partially verified | Real Tk Control+Tab switched tabs. 940x680 geometry and two contrast pairs checked | Full keyboard and Windows screen-reader walkthrough |

- [x] Anti-AI-Slop installation and persistent configuration. Official installer succeeded. A fresh Codex app server returned anti-ai-slop as enabled. Installed SKILL.md matched upstream after newline normalization and was applied directly in this turn. AGENTS.md records the requirement.
- [x] Current baseline verification. 62 passed in 3.903 seconds. pip check reported no broken requirements. No Git metadata was present.
- [x] F10 enrollment recovery.
- [ ] F16 secure profile recovery. Implementation tested with disposable data. Live Windows approval and device workflow remain open.
- [ ] F06 live PowerPoint validation.
- [ ] F07 microphone validation.
- [ ] F11 camera validation.
- [ ] Accessibility verification.
- [x] Complete regression testing. 73 tests passed in 3.385 seconds.
- [x] Final Anti-AI-Slop audit within available verification scope. Hardware and accessibility limitations remain on their own rows.
- [x] Documentation synchronization. Recovery, machine policy, and interrupted-enrollment behavior documented.
- [x] Release readiness assessment. Release criteria remain unmet until the recorded live checks pass.

| Finding ID | Severity | Status | Files changed | Tests added | Verification result |
|---|---|---|---|---|---|
| F01 | High | FIXED AND VERIFIED | modules/storage.py, interface/app.py, .gitignore | Three disposable deletion and recovery cases | Full suite passed 47 tests in 4.105 seconds |
| F02 | Medium | FIXED AND VERIFIED | modules/storage.py, interface/app.py | Startup handles malformed JSON, wrong shape, and invalid value without changing input | 49 tests passed. GUI error reporting checked with a dialog double |
| F03 | Medium | FIXED AND VERIFIED | modules/voice_identification.py, modules/face_authentication.py | Real damaged synthetic LBPH and NumPy files, plus repaired voice duplicate | Both corruption tests passed. New enrollment fails closed until the named file is repaired |
| F04 | Low | FIXED AND VERIFIED | interface/app.py | Worker constructor receives two configured cooldown values | Two focused cooldown tests passed |
| F05 | Medium | FIXED AND VERIFIED | modules/voice_commands.py, README.md | Rejection without wake word for default and custom hands-free settings | Resolver checks also cover gated push-to-talk and wake-prefixed long Start |
| F06 | Medium | FIXED BUT PARTIALLY VERIFIED | modules/presentation_control.py, interface/app.py, README.md | Two-window COM fixture switches active deck after binding. All unavailable actions fail | Automated checks passed. Live PowerPoint multi-window behavior remains unverified |
| F07 | Low | FIXED BUT PARTIALLY VERIFIED | modules/voice_identification.py | Reject exact and off-bin steady tones while retaining harmonic fixture | Automated checks passed. The prefilter needs representative recordings before claiming field accuracy |
| F08 | Low | FIXED AND VERIFIED | interface/app.py, modules/storage.py, database/settings.json | Existing gesture and speaker session cases rerun | 58 tests passed. Production reference search found no retired settings or event |
| F09 | Medium | FIXED AND VERIFIED | interface/app.py | Pump reschedules after an exception. Failed profile reload denies access and drains later events | Both injected-failure tests passed |
| F10 | Medium | FIXED AND VERIFIED | interface/app.py, modules/storage.py, .gitignore | Windows lock contention, actual subprocess termination, retry and published-profile preservation | Windows synthetic crash/restart regression passed |
| F11 | High | FIXED BUT PARTIALLY VERIFIED | database/settings.json, modules/storage.py, interface/app.py, README.md | Existing strict and presence-only gesture tests | Shipped and fallback settings require both safeguards. Live false-rejection and proximity validation remain open |
| F12 | Medium | FIXED AND VERIFIED | README.md | SQLite profile removal independent of legacy JSON | Disposable-data test passed |
| F13 | Low | FIXED AND VERIFIED | Both defense decks | Archive and presentation-text regression | Removed unsupported PyAutoGUI and fuzzy command claims. Native Office rendering remains unverified |
| F14 | Low | FIXED AND VERIFIED | tests/test_permissions_and_pipeline.py | Assertion now exercises the production exception | Focused public output test passed |
| F15 | Medium | FIXED AND VERIFIED | interface/app.py, modules/permission_manager.py, README.md | Manual denies independent of voice, with legacy configuration preserved | Focused policy test passed. Named roles remain command presets by design |
| F16 | High | FIXED BUT PARTIALLY VERIFIED | modules/profile_recovery.py, modules/storage.py, interface/app.py, face and voice modules, README.md | Administrator allowlist, unprivileged CLI, profile-bound and expiring one-time approval, cancellation, publication rollback and retry | Owner approved designated Windows administrator policy. Target workstation provisioning and live biometric recovery remain open |
| F17 | Medium | FIXED AND VERIFIED | interface/app.py, .gitignore, README.md | Voice loop verifies and dispatches from a synthetic command without a persistent logger | Active logging removed. Existing historical logs were preserved |
| F18 | Medium | FIXED AND VERIFIED | modules/storage.py | Separate connection reads while write lock is reserved | 57 tests passed, including the SQLite contention regression |
| F19 | Low | FIXED AND VERIFIED | README.md and three slide decks | Archive and release wording regression | Removed unsupported completion figure. Historical scoring basis remains unavailable |
| F20 | Medium | FIXED AND VERIFIED | TriSense_AI_Multimodal_Presentation_Control.pptx | Slide verification status checks | Slide 5 labels hardware and calibration as pending. Historical runs remain unverified |


## Release verification

- Removed the old presentation simulation after the real-user deployment requirement was clarified. Unavailable PowerPoint now fails every action, and the selected slideshow persists across focus changes.
- Fixed a related session-state defect found on the second pass. Starting a new login clears previous authentication and speaker state. If presenter reload fails after biometric checks, the UI revokes authorization and surfaces the error.
- Windows Python 3.11.5. `.venv/Scripts/python.exe -m unittest discover -s tests -q` passed 62 tests in 3.053 seconds. `.venv/Scripts/python.exe -m pip check` reported no broken requirements. AST and JSON parsing succeeded. Tkinter constructed the welcome screen. The existing SQLite integrity check returned `ok` through an immutable, read-only connection. Personal templates and historical diagnostic logs were preserved.
- Static syntax and import checks, isolated automated tests, and startup smoke testing were available. Fresh dependency resolution, advisory scanning, screen-reader testing, native slide rendering, and Python 3.12 testing were not performed.

## Manual release checks

1. Use an isolated Windows installation and synthetic or consenting test presenters. Exercise enrollment, restart, both biometric stages, owner-only changes and deletion, lockout, and erroneous configuration. Test a nonmatching presenter, ambient tones, different devices, and representative speech. Record false accepts and rejects by device and condition.
2. In desktop PowerPoint open two different files and run both slide shows. Start the intended deck through TriSense AI, change PowerPoint focus, and verify Pause, Next, and Previous still target the original file. Close PowerPoint and check that every action fails visibly. Repeat with an explicitly selected file and check the three edited decks for overflow in Slide Show mode.
3. Exercise the shipped gesture safeguards using two consenting test presenters and different hand positions. Check legitimate gestures, rejection of another presenter, and UI feedback. Verify the operation using keyboard-only navigation and a Windows screen reader.
4. Force power-off or terminate during a disposable enrollment. Confirm no partial profile can authenticate and inspect the unpublished draft. Restart and confirm that only the draft and its template files are removed. Provision the approved recovery administrator and run the new owner recovery workflow with a disposable profile.

## Second-pass Anti-AI-Slop matrix

A pass applies only to the evidence named in the row. The pin contains 50 patterns and 13 false-positive controls. Punctuation, conventional layouts, synthetic test inputs and plain language are not evidence of a quality failure.

| Pattern ID | Pattern name | Applicable | Status | Evidence | Finding IDs |
|---|---|---|---|---|---|
| WRT-001 | Generic, swappable content | Yes | PASS | Setup and usage specify local devices, models, commands and data paths | - |
| WRT-002 | Padding and empty framing | Yes | NOT VERIFIED | No full rendered editorial review | - |
| WRT-003 | Performative empathy and tone mismatch | No | NOT APPLICABLE | The supplied project has no matching artifact or workflow for this pattern. | - |
| ACA-001 | Fabricated or unverifiable citation | Yes | NOT VERIFIED | Original proposal and citations unavailable | - |
| ACA-002 | Claim stronger than the evidence | Yes | PASS | Unsupported completion percentage removed from reviewed release material | F19 |
| ACA-003 | Literature review as a chain of summaries | No | NOT APPLICABLE | The supplied project has no matching artifact or workflow for this pattern. | - |
| ACA-004 | Vague attribution | Yes | NOT VERIFIED | No independent contributor or course records | - |
| ACA-005 | Clustered stock vocabulary and phrasing (review prompt only) | Yes | NOT VERIFIED | Style alone is excluded under the false-positive controls | - |
| RES-001 | Stale or undated information presented as current | Yes | NOT VERIFIED | Current compatibility independently checked only on Python 3.11 | - |
| RES-002 | Detector-based statistic presented as fact about quality or authorship | No | NOT APPLICABLE | The supplied project has no matching artifact or workflow for this pattern. | - |
| COD-001 | Placeholder presented as a working feature | Yes | PASS | Simulated PowerPoint success and retired configuration removed from inspected control paths | F06, F08 |
| COD-002 | Hallucinated API, flag or package | Yes | NOT VERIFIED | Dependencies resolve locally. Live COM and fresh setup remain unverified | F06, F13 |
| COD-003 | Swallowed errors and fake error handling | Yes | NOT VERIFIED | Targeted recovery checks pass. No full hardware fault campaign | F01-F03, F09-F10 |
| COD-004 | Unrequested scope: refactors, abstractions and dependencies | Yes | NOT VERIFIED | No project Git baseline or original changesets | - |
| TST-001 | Unverified 'tests pass' claim | Yes | PASS | Verified automated results and pending hardware checks distinguished in release material | F20 |
| TST-002 | Tests that cannot fail | Yes | PASS | Flagged assertion now evaluates a production exception. No systematic mutation audit | F14 |
| SEC-001 | Secrets in code, logs or examples | Yes | NOT VERIFIED | Transcript and score writer removed. Legacy content and secret scan remain open | F17 |
| SEC-002 | Authorization only in the front end | Yes | NOT VERIFIED | Owner and command policy tests pass. Administrator-assisted legacy recovery implemented. Live provisioned workflow remains open | F15-F16 |
| UIX-001 | Controls that do nothing and missing states | Yes | NOT VERIFIED | Startup and failure paths tested. Full interactive walkthrough remains open | F02, F06, F09 |
| UIX-002 | Inaccessible interaction | Yes | NOT VERIFIED | Keyboard and assistive-technology matrix remains open | - |
| UIX-003 | Template layout with no product reason (review prompt) | Yes | NOT VERIFIED | No rendered task walkthrough | - |
| MED-001 | Synthetic media presented as documentary evidence | Yes | NOT VERIFIED | Original asset provenance unavailable | - |
| MED-002 | Unintended inconsistency within an image or between frames | No | NOT APPLICABLE | No video or audio media product requiring frame-to-frame continuity. | - |
| AGT-001 | Claimed action without tool confirmation | No | NOT APPLICABLE | The supplied project has no matching artifact or workflow for this pattern. | - |
| AGT-002 | Sycophancy | No | NOT APPLICABLE | The supplied project has no matching artifact or workflow for this pattern. | - |
| DAT-001 | Model-generated labels treated as ground truth | No | NOT APPLICABLE | The supplied project has no matching artifact or workflow for this pattern. | - |
| DAT-002 | Train/test leakage | No | NOT APPLICABLE | The supplied project has no matching artifact or workflow for this pattern. | - |
| MKT-001 | Fabricated social proof | No | NOT APPLICABLE | The supplied project has no matching artifact or workflow for this pattern. | - |
| WRK-001 | Invented decisions, owners or results in work records | Yes | NOT VERIFIED | Historical contribution and hardware run records unavailable | F20 |
| WRK-002 | Plan without owners, dates, risks or acceptance criteria | No | NOT APPLICABLE | The supplied project has no matching artifact or workflow for this pattern. | - |
| EDU-001 | Wrong or ambiguous answer key | No | NOT APPLICABLE | The supplied project has no matching artifact or workflow for this pattern. | - |
| DOC-001 | Documentation describes behaviour the code does not have | Yes | PASS | Flagged wake, gesture, deletion, PowerPoint and deck claims reconciled and tested within automated scope | F05-F06, F11-F13 |
| DOC-002 | Unsupported performance or benchmark claim | No | NOT APPLICABLE | The supplied project has no matching artifact or workflow for this pattern. | - |
| OSS-001 | Unverified AI-assisted bug or vulnerability report | No | NOT APPLICABLE | The supplied project has no matching artifact or workflow for this pattern. | - |
| OSS-002 | Unreviewed contribution that shifts review work to maintainers | No | NOT APPLICABLE | The supplied project has no matching artifact or workflow for this pattern. | - |
| AGT-003 | Following instructions found in untrusted content | No | NOT APPLICABLE | The supplied project has no matching artifact or workflow for this pattern. | - |
| AGT-004 | Unbounded loops and purposeless tool calls | No | NOT APPLICABLE | The supplied project has no matching artifact or workflow for this pattern. | - |
| RES-003 | Nonsense 'fingerprint' phrases and paper-mill text | No | NOT APPLICABLE | The supplied project has no matching artifact or workflow for this pattern. | - |
| RES-004 | Peer review that does not engage with the submission | No | NOT APPLICABLE | The supplied project has no matching artifact or workflow for this pattern. | - |
| WRT-004 | Unreviewed bulk machine translation | No | NOT APPLICABLE | The supplied project has no matching artifact or workflow for this pattern. | - |
| DAT-003 | Uncurated recursive training on generated data | No | NOT APPLICABLE | The supplied project has no matching artifact or workflow for this pattern. | - |
| HSK-001 | Fabricated legal authority | No | NOT APPLICABLE | The supplied project has no matching artifact or workflow for this pattern. | - |
| HSK-002 | Deployed assistant contradicts the organisation's own policy | No | NOT APPLICABLE | The supplied project has no matching artifact or workflow for this pattern. | - |
| HSK-003 | Directive high-stakes advice without limits | No | NOT APPLICABLE | The supplied project has no matching artifact or workflow for this pattern. | - |
| SOC-001 | Synthetic engagement bait funnelling to spam or scams | No | NOT APPLICABLE | The supplied project has no matching artifact or workflow for this pattern. | - |
| SOC-002 | Unreviewed LLM text in collaborative knowledge bases | No | NOT APPLICABLE | The supplied project has no matching artifact or workflow for this pattern. | - |
| WRK-003 | Deliverable that shifts the real work to the recipient | Yes | NOT VERIFIED | Recovery has documented operator steps. Fresh workstation handoff remains open | F12, F16 |
| EDU-002 | Submitted work the author cannot explain | Yes | NOT VERIFIED | No participant interviews or defense observation | - |
| MKT-002 | Fabricated market research or projections | No | NOT APPLICABLE | The supplied project has no matching artifact or workflow for this pattern. | - |
| MED-003 | Voice cloning or impersonation without consent | No | NOT APPLICABLE | The supplied project has no matching artifact or workflow for this pattern. | - |


### Continuation verification record

- Official Codex installer used the pinned GitHub skill. Codex app-server skills/list reported the installed skill enabled; upstream skill validation reported 0 errors and 0 warnings. Rulebook validation reported 50 patterns, 15 categories and 0 errors.
- Full suite command: `.venv/Scripts/python.exe -m unittest discover -s tests -q`. Final result: 73 passed in 3.385 seconds. `.venv/Scripts/python.exe -m pip check` reported no broken requirements. AST and configuration JSON parsed. The existing SQLite database passed an immutable, read-only integrity check.
- Real device and desktop checks: DirectShow opened the webcam and returned a valid BGR frame. Default audio discovery worked but the actual MME input stream failed to open. PowerPoint COM was registered but had no attachable instance and could not launch an isolated instance. No live biometric rates or slideshow outcomes were measured.
- Native Tk registration tabs responded to Control+Tab at 940x680. The checked text/background pairs measured 16.72:1 and 7.95:1. This was a scoped keyboard and contrast check. Windows screen-reader support remains unverified.
- Recorded follow-up defects: disconnected navigation could launch Office, invalid audio reached the meter, camera buffers survived capture failure, and the Windows token returned by PyWin32 requires explicit Close. Each affected path was corrected and covered by targeted or full-suite checks.
- Next release action: deploy on a Windows workstation with functioning Office and microphone drivers, provision designated recovery administrator SIDs under the approved policy, and execute the live acceptance checks above. Preserve the real presenter store and use disposable or consenting test identities.
## 2026-12-05 live acceptance checkpoint

- FR-008, FR-013, FR-053 and FR-071. Shared fixed-duration capture now checks PortAudio callback status before speech processing and rejects empty or non-finite audio. A retry regression verifies overflow rejection and a clean subsequent recording with mocked input. The command stream already checks its own callback status. Full unittest discovery passed 100 tests in 6.632 seconds and `pip check` found no broken requirements.
- Workstation microphone probe. The microphone and desktop-app consent registry values read `Allow`. Mono callback stream initialization failed for the Realtek microphone on MME and DirectSound at 44.1 kHz and on WASAPI at 48 kHz. WDM-KS opened at 44.1 kHz but a second probe received no unflagged callbacks within three seconds. No driver or privacy setting was changed. Next action is to verify device delivery in the same interactive Windows session with a known-working microphone before testing enrollment, login and commands.
- FR-043/OP-10. The SRS makes Zoom conditional on the PowerPoint experiment. The SDS also describes a key-emulation candidate. A disposable slideshow test is still required before deciding the fallback. Office recovery, browser compatibility, live Gemini and camera acceptance remain open. SRS and gesture deviation approvals remain pending.

### NFR-004 biometric evaluation procedure

1. Use a disposable TriSense store and PowerPoint deck. Obtain consent for each participant and separately for any test media. Assign pseudonymous IDs. Record the Windows, Office, browser, package and model versions, device names and settings, lighting and room noise. Keep biometric templates in the disposable store. Keep raw face and voice samples out of the trial log.
2. Enroll participants using the browser. Use separate fresh live trials for evaluation. Freeze thresholds before testing. Use the SDS feasibility design of three users with three enrollment phrases each and record genuine and impostor attempts in quiet and noisy rooms against its 20 genuine and 20 impostor trial design. Record actual counts and any departures. Alternate the presenter and consenting second participant. Exercise fresh random phrases and face prompts. Record face, voice and combined decisions separately where observable, including login lockout as a separate outcome.
3. In Voice mode, exercise each Table 2 command and spoken slide numbers. Include silence, unrelated speech and a second speaker reading valid commands. In Gesture mode, exercise each Table 2 pose, short holds and repeated poses. Test a consenting second participant's hand with the presenter in and out of frame. Record observed deck changes and keep conditional Zoom outcomes separate. For liveness, record outcomes for approved photo and replay samples from consenting participants and report the tested presentations and conditions.
4. Log one row per attempt with participant ID, condition, mode, expected decision or command, observed decision and stage, execution result, and timing. Use monotonic timestamps for device open, authentication, recognition, speaker-check entry and exit, and completed COM action. Measure speaker-check time within the enabled path. Record device and application failures separately with reasons and preserve raw denominator counts.
5. Report false accepts divided by impostor attempts evaluated, false rejects divided by genuine attempts evaluated, and exclusions and operational failures separately. Report voice sensitivity and specificity per command, gesture correct responses by pose and hold condition, spoof rejections by type, second-person outcomes and latency distributions with sample counts. Limit conclusions to the participants, devices and conditions tested.

No live participant trial was executed for this checkpoint.

## Office and workspace continuation

- Office is installed at the registered Office16 location. A disposable copy could not start in this execution session. GetActiveObject returned operation unavailable and DispatchEx returned 0x80080005. This blocks manual slideshow close, PowerPoint restart acceptance and the controlled FR-043/OP-10 Zoom test. Start PowerPoint in the interactive Windows session before retrying with a disposable deck.
- FR-041/FR-042/NFR-006. Interruption now clears obsolete slide position. Gesture cleanup releases the camera even if recognizer shutdown fails. The Flask test exercises mocked COM loss, terminal status rendering, worker exit, camera release, command denial, persisted History and a new session. No live Office interruption was induced.
- FR-031 verified through Profile and workspace route fixtures, including three allowed changes and cooldown rejection. FR-036 and FR-079 moved to implemented but partially verified on existing upload and purge evidence. Live acceptance remains open.
- Git confirmed E:\New-FYP_Code as the working directory, with no detectable .git metadata there or at E:\. E:\FYP-Docs is also outside a Git repository and contains a project ZIP. The checkout may be an export. Recover the canonical repository into a sibling directory and compare this copy before importing changes. Do not initialize or overwrite metadata in this copy as part of that comparison.
- Chrome and Edge executables were found in standard install paths. Firefox was absent from the checked standard path. Browser interaction, live devices, Gemini, biometric measurements and performance measurements were not executed in this checkpoint.

- FR-002 now has a native two-choice dialog on the signed-out landing page. The existing Start page is retained for browsers without dialog support. Flask fixture tests exercised both destinations. Real browser keyboard and focus acceptance is pending.

## FR-003 security and performance checkpoint

- Shared browser access check rejects anonymous, roleless, invalid-role and expired request states across 21 method and path combinations. A disabled account loses access and a valid role cannot open another role's tool. Existing owner isolation tests passed in the full suite. This is fixture-backed Flask evidence.
- Chrome headless launch using a disposable profile failed before rendering about:blank. Crashpad and Mojo reported Windows access denied (0x5). FR-002 and FR-031 interaction checks still need an interactive browser or a permitted automation session. Edge interaction was not attempted. Prior Office and microphone evidence remains current for this checkpoint. Live Gemini and biometric trials were not run.
- Local performance sample used Windows build 26300, Python 3.11.5, and Intel Family 6 Model 142. One process timed 30 calls each with perf_counter and disposable SQLite data. App factory median/max 6.98/8.50 ms, Flask test-client landing 0.39/7.88 ms, empty History 1.21/2.02 ms, empty Analytics 1.19/1.57 ms. PDF export 2.18/175.14 ms, DOCX 27.54/164.88 ms, TXT rounded to 0.00/0.01 ms. Exports used 50 repeats of a short fixture sentence. One cold module import took 910.25 ms. Process CPU totals for the respective 30-call groups were 218.75, 31.25, 31.25, 15.62, 187.50, 937.50 and 0.00 ms at the host timer resolution. No browser, COM, biometric timing, populated database load or memory measurement was included. These samples establish no pass threshold.

## Activity and evaluation verification

- Current Activity Log writers record short operational details without including captured samples, actual display names, credentials or generation content. Publishing a completed draft adds a registration event in the same transaction. The disposable regression checks no record for a partially enrolled draft, one record on publication, account isolation, retention before eligibility and purge on the boundary. Historical blank details and browser re-enrollment remain outstanding.
- The export regression reopens the generated PDF and DOCX and decodes TXT, checking multiline fixture content, accented text, a euro sign and a check mark. Wider script support in PDF and live Gemini acceptance remain open.
- Run the offline evaluator with python -m modules.biometric_evaluation trials.json. Input is UTF-8 JSON with source, environment and trials. Tests use synthetic inputs only. The CLI computes grouped decision and recognition metrics from supplied timestamps and durations. Live timing capture and required consented trials remain open.
- Windows Edge headless with an isolated temporary profile failed before rendering about:blank. Mojo and profile network setup reported access denied (0x5). No security settings were changed.
- Populated SQLite benchmark used 40 completed sessions, 160 commands and 20 saved results in a disposable store. After one warm-up, 40 timed calls per workload used perf_counter_ns. Median/p95/max milliseconds were History 1.585/1.961/2.037, Analytics 1.655/2.324/2.634, Activity Log 2.698/4.184/4.769, saved-result listing 1.705/2.632/2.809. Total process CPU milliseconds were 62.5, 62.5, 93.75 and 78.125 respectively. No memory, browser or live biometric measurements were collected.

## Biometric replacement checkpoint

- Flask fixtures verify owner flow gating, failure after staging, SQLite rollback, old-file restoration, successful retry, denial of a replayed completion, expired authorization and a successful three-recording voice replacement. Live Windows ACL, camera, microphone, model and browser acceptance for this workflow remain open. The provisional replacement flow uses 75 seconds per verification or enrollment phase. Real presenter records were left untouched.
- The scoped timing observer is enabled only by injection into create_app for an authorized evaluation. Face observation measures capture and verification together. Spoken phrase observation measures the capture/transcription path together. Speaker observation measures the verifier call. The observer receives category, outcome and elapsed milliseconds. No raw face frames or recordings are emitted by the observer. Separate device initialization, command recognition, trial export wiring and live evaluation remain pending.
- Measured 40 calls after one warm-up per format on Windows build 26300, Python 3.11.5, Intel Family 6 Model 142. An 80-line disposable fixture was exported and extracted. Median/p95/max milliseconds were PDF export 19.303/21.004/23.578 and extraction 21.532/23.192/28.321, DOCX export 28.153/41.702/44.241 and extraction 11.531/23.700/25.653, TXT export 0.001/0.003/0.010 and extraction 0.015/0.030/0.069. Total CPU milliseconds per PDF and DOCX group were 781.25, 875.00, 1203.12 and 546.88. TXT CPU deltas were below timer resolution. Windows working set was 24.91 MiB after import. The lifetime peak reached 119.42 MiB by DOCX export. DOCX export working-set snapshots after garbage collection were 57.12 to 58.06 MiB. This short fixture run does not establish long-duration memory behavior.
- Interactive acceptance on a disposable store. In Chrome and Edge, open Start with the keyboard, verify initial focus, both destinations, Escape and focus restoration. Register and log in, select and change roles through Profile and check cooldown. Verify workspace links, Settings, History, Analytics and role tools. With consenting participants, cancel a replacement, try an incorrect current factor, then replace each modality in separate runs and verify the new template in a fresh login. With available Office, use a disposable deck to verify presentation startup, commands, interruption and restart. Confirm account deletion using a disposable profile and verify later access denial and logout.

## Evaluation timing and target-workstation continuation

- In an isolated evaluation harness, construct TrialRecorder with hardware and software metadata, explicitly confirm participant consent for consented_live, and inject it into create_app(evaluation_observer=recorder). From the harness, arm one trial with a pseudonymous ID, condition and expected outcome before performing the action. Wait for the operation to settle before finishing and arming the next trial. Finish with a standardized exclusion when appropriate. Export to a new UTF-8 JSON path and process it with python -m modules.biometric_evaluation. Ordinary application launch has no recorder. No device was activated for these synthetic tests.
- Voice recognition timing starts when the audio meter first detects speech and ends when a resolved command event is built. Very quiet audio may produce a command without that timing. Gesture recognition timing covers the triggering frame's recognizer call. It excludes preceding pose-hold time. The COM timer covers dispatch through return or exception. Command authorization and COM outcome are separate from recognition. Camera-open and first microphone stream-open measurements are conditional on an armed matching command trial. Login face and phrase observations remain combined. Full device fault classification, trial isolation against late emissions and live participant acceptance remain open.
- After 30 warm-up Flask test-client landing requests, 1,000 more requests in four groups of 250 took 1.2771 ms median, 1.6522 ms p95 and 2.6968 ms maximum. Process CPU time was 1.390625 seconds. At group boundaries after garbage collection, Python traced current bytes were 8,904, 17,318, 25,389 and 34,324. Traced peak was 157,207 bytes. This measures Python allocations under tracemalloc during a short local run. It leaves process memory, prolonged workloads and leak diagnosis open.
- Target-workstation order. Follow the interactive-browser checklist in the prior checkpoint with an isolated store. Confirm camera and microphone delivery before registering consenting participants. Open PowerPoint interactively before testing a disposable slideshow, interruption, restart and OP-10. Supply an authorized Gemini configuration only for non-sensitive role-tool inputs. Run the armed biometric protocol after the device checks and preserve participant consent and pseudonymous trial exports. Use disposable accounts for replacement, deletion and purge checks. Browser, Office, audio and provider blockers were carried forward without repeating earlier probes.

## 2026-12-06 trial isolation and lock expiry

- An expired account lock is cleared and its event committed together at the next authentication check. The event timestamp is the observed unlock time. This requires no timer or background account update. Legacy blank details are preserved. Full FR-089/FR-090 cross-interface event verification remains open.
- The evaluation recorder was tested with deterministic synchronization and synthetic records. Delayed observations cannot mutate a completed, cancelled or subsequent trial. Audio binds when the stream operation starts and gesture binds before the frame read. Arm the applicable trial before starting its operation. Live device/model fault classification and participant evaluation remain incomplete.
- Current checkpoint did not repeat prior browser, Office, microphone or provider probes. The earlier 15-second result acceptance boundary still cannot interrupt blocking driver or model work. No new resource benchmark or live acceptance result was collected.

## GUI and local deployment verification

Loopback listener verified on 127.0.0.1:8765. Live HTML and stylesheet returned HTTP 200. The existing process served cached earlier assets. A fresh app instance returned HTTP 200 for the updated page, CSS and JavaScript, 404 for the database and raw template paths, and 403 for anonymous Profile. No real-browser interaction or device activation was performed. The README has the interactive acceptance checklist. Next independent backend work is source-level classification of voice command stream and model errors followed by cross-interface FR-089 and FR-090 event verification.

## Demonstration checkpoint

The existing localhost server returned HTTP 200 on 127.0.0.1:8765. Restart it through Start_TriSense.bat to load the new source. A fixture route exercises discovery and confirms it creates no presentation History. The demo PPTX reopened with all five numbered slide titles. No new live Office, camera, microphone, gesture, voice or interactive browser acceptance was performed. The previously logged Office and microphone failures remain relevant. Device check does not exercise microphone capture, PowerPoint, or model availability.

## Frontend redesign verification

No screenshot was present in the pasted-text attachment directory. Fresh Flask smoke checks returned 200 and contained the updated landing copy and readout styles. The existing loopback process returned 200 but lacked the updated landing copy. The updated process still needs a clean restart through Start_TriSense.bat. No browser screenshot, live Office, camera or voice result was collected. Continue with an interactive PowerPoint test using TriSense_Demo_Navigation.pptx and distinguish device enumeration from usable capture.

## Updated localhost build verified

The previous Waitress process returned the original 567-byte dark stylesheet with Cache-Control no-store. Before restart, SQLite showed zero open presentation records. The known server session was stopped and Start_TriSense.bat started a new loopback listener. The landing page, login page, stylesheet and JavaScript returned HTTP 200 with updated content and appropriate MIME types. The three screenshots were absent from the attachment folder. Actual rendered 1366 x 768 layout, keyboard interaction and live presentation acceptance remain open.

Refinement verification. Confirmed zero open presentation records before restarting the localhost launcher. Updated landing, CSS and JavaScript returned HTTP 200 with expected content. A fixture checks that a Voice startup capture finishing at the deadline does not reach speaker verification and that the challenge cannot be replayed. No live Office, device capture or browser visual acceptance was performed.

Biometric capture checkpoint. Direct or completed capture requests retain 403 with recovery instructions. A valid signup moves through face to voice in fixtures. Signup and login refresh the pending-flow window after successful steps while retaining the 15-second result deadline. Face enrollment and verification can preview real frames from the active Python capture via an owner-bound, no-store endpoint. Preview bytes are discarded at completion. Full suite passed 122 tests. The restarted localhost build serves the new script. Live frame acquisition, preview rendering, audio and presentation acceptance remain pending. The reported screenshot was absent.

Registration confirmation checkpoint. Face capture tries Windows Media Foundation only if DirectShow fails to open the selected index. Camera open and unusable-frame errors have distinct feedback. Signup reports the current voice sample, then requires confirmation before publishing the account. Fixture verifies no early account publication and denies replay. All 122 tests passed. Localhost was restarted after confirming zero open presentations. Live camera, voice and Office acceptance remain unverified.

Capture refinement and identity decision. Presenter IDs are existing UUID primary keys. Retain unique display names pending the proposed SRS amendment. A future approved flow can resolve a same-name candidate using a non-secret account reference and require both biometric checks against that one ID. Keep existing IDs and ownership keys. Current enrollment conservatively blocks a duplicate candidate from either matcher, which does not prove an identity is duplicated. Biometric matcher calibration and multi-template ambiguity handling remain open.

Browser signup and login can retry a camera timeout or device error from the same authorized face step. Each retry gets a fresh 15-second capture-result limit. Preview aspect ratio is preserved and sample counts come from the backend. Regression verifies recovery from a simulated camera-open failure with the same flow. Live hardware acceptance remains open.

## Interactive biometric capture checkpoint (2026-12-07)

- Reviewed SRS v1.2 FR-008, FR-010, FR-016, FR-019, FR-043, FR-092 through FR-094 and the SDS enrollment and verification flows. Browser signup and login start a fresh 15-second attempt on submit. Face capture uses the same deadline as result acceptance and matches the account after the movement and return. The face UI reports actual challenge phase and sample counts.
- Voice capture reports microphone frames, measured RMS, recording time and phrase or speaker processing. The startup screen offers a three-second Windows-default microphone test that checks recorded speech without creating an account or saving audio. Timeouts and device errors issue a new challenge on retry. Phase and elapsed-time logs exclude biometric data, phrases and session identifiers.
- Fixture verification on the project virtual environment passed 125 tests with `.venv\Scripts\python.exe -m unittest discover -s tests`. `node --check templates/controls.js` passed. The restarted local server returned HTTP 200 for the landing page, start page, microphone test and capture script. No presentation sessions were open before restart.
- Open acceptance work: user-run camera and voice verification, signup and publication, native PowerPoint upload and actual slideshow, gesture and voice commands, resource cleanup and History. The previous COM activation failure did not recur in a direct controller run using a disposable copy of the demo deck. Actual slide positions were 1, 2, 1 and pause, resume and end returned successfully. The temporary copy was closed and removed. Browser end confirmation, History and device-backed commands still need live acceptance. Earlier microphone failures carry forward until reproduced or cleared in the interactive session. Blocking driver and model calls may return after the 15-second deadline, at which point results are discarded. Liveness and biometric accuracy still need representative evaluation.

## Face detector false positive (2026-12-07)

The user's enrollment screenshot yielded two Haar detections on its resized preview crop, including a box over the background. With the minimum supporting group count raised from five to six, the same crop yielded one face and the earlier single-face crop still yielded one. A composite with two visible copies still yielded multiple detections. The source screenshots were read in memory. Matching, directional movement and timeout thresholds were preserved. Fixture suite passed 125 tests and the restarted app returned HTTP 200 on /start. Live enrollment remains pending.

## Face movement interrupted by missing detections (2026-12-08)

Live logs showed repeated zero-face intervals and a return-stage attempt reset by a brief detector miss. Browser capture now retains its movement reference during a missing detection for up to 450 ms only when the reacquired box overlaps the last box by at least half of the larger area. Multiple faces, longer gaps and interruptions during sample collection still reset capture. Missing frames contribute no samples. The mirrored preview marks the detected face and the return position. Matching and movement thresholds and the 15-second deadline were preserved. A fixture tests movement and return across a missing detection. All 125 tests passed and the restarted server served the updated capture script with HTTP 200. Live enrollment awaits the next interactive attempt.

## Voice phrase rejection during signup (2026-12-08)

Live logs reached face sample completion, microphone recording and speech processing. The browser took the phrase mismatch branch after the first signup recording. Signup now retains the face enrollment and accepted recordings after a rejected phrase, issues a fresh challenge and explains the rejection. Login still counts a phrase mismatch and applies its existing lockout. Vosk transcription now consumes quarter-second chunks and collects each endpoint while preserving the exact word comparison. The restarted app served /start with HTTP 200. Live acceptance of the updated recognizer and all three signup samples remains pending.

## Voice enrollment diagnostics and microphone test (2026-12-08)

The previous build repeatedly reached speech processing and rejected the four-word comparison. Its logs contain no recognized words, so the cause of those mismatches remains open. The updated signup has a selectable microphone and a stoppable live input test, a short pre-roll before the speak prompt, and a temporary expected/recognized comparison on the rejecting response. Recording submissions use a single-use stage token. The route regression covers transcript visibility and stale-request rejection. All 126 tests passed, dependency checks found no broken requirements, and JavaScript syntax passed. The app was restarted with Start_TriSense.bat and returned HTTP 200. Live accent recognition, all three samples, account creation, login and the authenticated PowerPoint demonstration remain open pending interactive results.

## Low-contrast camera detection (2026-12-08)

The latest blue-tinted screenshot crop yielded zero faces before adjustment and one after histogram equalization. The detector now tries that contrast correction only after a zero-face result, with the same cascade settings. The earlier normal crop still yielded one face, a blank image yielded zero, and a two-face composite yielded multiple detections. The browser shows the measured face center and the current movement target. Matching, liveness displacement and deadline remain unchanged. The app restarted with Start_TriSense.bat, the updated script returned HTTP 200, and all 126 tests passed. Live enrollment awaits an interactive retry.

## Integrated stabilization checkpoint (2026-12-08)

| Bug | Observed symptom and cause | Correction and verification | Open |
| --- | --- | --- | --- |
| DEMO-01 | Camera POSTs could reuse the pending flow after a retry. Preview and cancellation were authorized only by the broader flow ID. | web_app.py, form.html and controls.js bind camera, voice, poll and cancel to a single capture attempt. Browser regression rejects a stale camera POST after a device failure without invoking the camera. | Repeat live camera start, cancel and retry. |
| DEMO-02 | Screenshot showed a blue-tinted preview. Logs separately showed intermittent detection loss. The screenshot alone cannot identify whether tint came from browser selection or the camera feed. | appearance.css and form.html prevent image selection and dragging and thin the guide. Earlier detector replay recovered the low-contrast crop. | Check natural colors and liveness on the laptop. |
| DEMO-03 | Login had no in-flow microphone test. Cancelling signup's mic test during the final transition could abort the flow. | Login now uses the same selected-device test as signup. The test catches cancellation through the recording handoff. Existing voice challenge and speaker checks remain. | Test real audio, compare expected and recognized words, complete three live samples and login. |
| DEMO-04 | Upload did not provide explicit success feedback. | presentations.html and web_app.py label the native picker and show the uploaded filename after a successful POST. Existing private storage and size validation are exercised by browser fixtures. | Run the native picker and authenticated upload on the laptop. |

Baseline and updated suite both passed 126 tests. Dependency and JavaScript syntax checks passed. Startup through Start_TriSense.bat returned HTTP 200 for the landing page, CSS and script.

Live current-build acceptance is NOT TESTED for repeatable camera opening, natural preview, face detection and liveness, face and voice enrollment, login, role selection, native picker, upload, gesture and voice navigation, confirmed end, History and repeatable resource cleanup. Earlier live logs established camera acquisition and a prior face enrollment transition. Earlier voice phrase matching failed. A previous isolated desktop PowerPoint run passed real navigation, pause, resume and end. That run did not establish current authenticated browser acceptance.

## Capture request recovery and live route check (2026-12-08)

The reported expired-request text is emitted by the attempt-token check before camera acquisition. Separately, the previous live log shows a face attempt reached return at 11.25 seconds and ended at 15.30 seconds. The revised form blocks duplicate submissions, distinguishes stale and missing tokens in privacy-safe logs, and presents plain-language movement instructions and higher-contrast markers. Baseline and updated suites passed 126 tests. After restart through Start_TriSense.bat, a disposable HTTP signup on the actual server returned 409 for a stale attempt, retained the valid Retry form, and kept the preview endpoint inactive. The disposable flow was cancelled without starting the camera. Live hardware acceptance remains open.

## Enrollment idle window and timing diagnostics (2026-12-08)

Earlier live face capture reached completion in 10.75 s, after a separate 15.34 s timeout. The voice screenshot shows rejection before an active recording, but the old handler combined absent flow, different session and wrong stage in one response. New logs distinguish those cases. Signup now permits five minutes of idle time between stages (previously two), offers Continue registration in the owning browser, and keeps each active operation at 15 seconds. Terminal errors clear the misleading recording label. The browser regression verifies the staged face survives 125 seconds. An alternate cascade replay added 7.5 ms on one missed crop and recovered no additional faces across two crops, so it was excluded. Camera-open, first-frame, mean detector timing and processed frame rate now log without retaining images. All 126 tests passed and the updated script returned HTTP 200 after restart. Live retest and the exact cause of the prior voice-flow rejection remain open.

## Face return losses and duplicate timeout response (2026-12-08)

Live capture opened in 322 ms, first frame arrived at 1.326 s, and 138 frames were processed at 9 FPS with mean detector time of 22.5 ms. The return phase lost its detection and the attempt timed out. A duplicate stale POST arrived immediately after timeout. Changed the zero-detection fallback from global equalization to local contrast enhancement after replay recovered two previously missed screenshot crops. Retry replays the last face timeout only for the same consumed token and does not reopen the camera. Existing deadline and matching safeguards remain. The full 126-test suite passed and the updated server was restarted. Live repeatability remains open.

## Voice recording request URL (2026-12-08)

Live face enrollment advanced in 10.42 s. The voice POST then reached stage [object HTMLButtonElement], before audio capture, because the submit button named action shadowed the DOM form.action property. controls.js now reads the actual form action attribute. JavaScript syntax and all 126 tests passed, and the restarted server served the corrected script. A fresh live voice sample remains to be verified.

## Spoken challenge vocabulary (2026-12-08)

Live logs show six seconds of actual microphone samples, followed by failed phrase comparison. The user screenshot shows free transcription substituting words and adding others. Spoken challenges now decode against the full approved vocabulary plus Vosk unknown, independent of the expected phrase. Exact word order and speaker checks remain. The fixture covers wrong order, unknown words and exact match. Vosk loaded the grammar and returned no words for silence. The restarted server returned HTTP 200. Live speaker acceptance remains pending.

## Registration confirmation voice profile error (2026-12-08)

Live logs recorded three exact challenge matches, then an unclassified ValueError during confirmation after ECAPA model initialization. The precise exception text was unavailable in that build. Browser signup checks the existing two-second trimmed audio requirement before advancing. Confirmation identifies typed voice sample and consistency errors, cleans the failed draft, keeps staged face enrollment and returns to voice. Duplicate biometric matches receive a separate rejection. The 127-test suite passed and the restarted server returned HTTP 200. Successful live confirmation remains open.

## Single-frame face login rejection (2026-12-08)

Live login reached liveness return and face processing, then rejected the single matching frame and eventually showed the configured lockout. Login now compares three centered frames from the live sequence using the detected box and requires two verified matches at the existing distance threshold. Missing or multi-face detections discard the frame group. A fixture verifies recovery from one rejected frame after movement. All 127 tests passed. The restarted login endpoint returned HTTP 200. The existing five-minute lockout and enrolled templates were preserved. Live login remains pending.

## Live face login remains blocked (2026-12-08)

Three completed live liveness attempts each matched zero of three centered frames. One separate attempt timed out before matching. Read-only checks confirmed that the account points to the expected protected face template, OpenCV can read it, and it contains ten samples with the expected label. The built-in lockout followed the third mismatch. The three-frame change did not resolve live matching. The reason the fresh frames fail the enrolled template remains unresolved. Do not repeat unchanged live attempts or change thresholds without controlled evidence.

## Live PowerPoint isolation and face score replay (2026-12-08)

The current local app returned HTTP 200 for landing and login. Actual desktop PowerPoint opened a disposable copy of TriSense_Demo_Navigation.pptx. The controller observed positions 1, 2 and 1, then paused, resumed and ended. The disposable deck was closed. Integrated browser gestures, voice commands and History remain unverified. Read-only replay of five previously shared, compressed preview crops against the registered face template yielded LBPH distances 79.5 to 102.5 at a configured cutoff of 65. This corroborates mismatch behavior on preview crops and does not calibrate the threshold or diagnose the live false negatives. The registered templates and matching settings were preserved.

## Capture expiration and template validation (2026-12-08)

Preview polling now returns HTTP 410 at the active deadline and the browser stops displaying movement or recording status while waiting for device cleanup. The result deadline remains 15 seconds. Missing or structurally invalid face templates raise an operational error before mismatch accounting. Genuine face and speaker mismatch now have distinct text. The 127-test suite, pip check and JavaScript syntax check passed. The restarted server served the new expiration handler. No template migration, live matcher repair, or new live biometric run has been verified. The existing template is structurally readable and its enrollment samples agree with each other, while prior live login frames did not match. A consented read-only diagnostic is needed before considering matching changes.

## Local startup verification (2026-12-08)

The sandboxed launch stopped at Windows SetNamedSecurityInfo with access denied on the private biometric directory. The documented launch succeeded in the normal Windows user context with the existing biometric protection enabled. A running Waitress instance returned HTTP 200 for /, /start, /entry/login and /controls.js. The startup logs were empty at verification. The Python 3.11 virtual environment ran 127 tests via python -m unittest discover -s tests and reported OK. Application code required no change for this startup. Live face and voice login and integrated browser presentation controls remain unverified.

## Face login investigation and restart (2026-12-08)

Read-only SQLite inspection found one published presenter, a unique normalized display name, a consistent internal ID, and existing face and voice files whose template IDs and stored paths agreed with runtime lookup. The selected face model loaded as LBPH with default radius, neighbors and grid and ten samples. Signup and sign-in share grayscale conversion, crop equalization and resize and use unmirrored frames; only the preview flips horizontally. A disposable OpenCV enrollment round trip matched its own template and rejected the other account's template.

Two consented local camera checks created no sign-in session and recorded no login outcome. The first reached the return phase and timed out. The second rejected the stationary pre-movement comparison and timed out during liveness. This reproduces an identity mismatch against the selected template independently of liveness. The reason the saved template and current frames differ remains unknown. No threshold or saved template was changed. The next controlled comparison should train a temporary in-memory model from one centered capture and evaluate a second independent capture against both models at the existing threshold.

Enrollment now discards its sample group if the face drifts from the centered position after liveness. Face sign-in shows the selected account and offers retry on the same screen until the existing third-failure lockout. 130 tests passed via the Python 3.11 virtual environment. Pip check reported no broken requirements and node --check succeeded for controls.js. Restarted through Start_TriSense.bat and verified HTTP 200 on /entry/login. Live face-and-voice login and the authenticated browser PowerPoint gesture, voice and History walkthrough remain pending.

## Independent face comparison (2026-12-08)

The diagnostic now waits for Space before enabling the camera and compares a second capture after the participant leaves and re-enters the frame against both the saved model and a first-capture model held in memory. No frames or biometric templates are written. The local launch exited before recording a comparison result. Live diagnosis remains pending and the production matcher was unchanged in this follow-up.

## Identity and duplicate-registration follow-up (2026-12-08)

The read-only production audit found one published presenter, one protected biometric migration, both canonical template references, and no orphan face or voice templates in the protected store. SQLite quick_check returned ok. The current store cannot establish why the user observed a second registration. Two implementation gaps were confirmed: a directory-only scan could miss a registered template if its file was absent, and voice duplicate detection skipped shape-mismatched and zero-norm profiles. Missing or invalid candidates now block confirmation. Browser publication is serialized and failed drafts are removed. The face matcher's selected-account lookup and browser voice verification reject incorrect stored references. Matching thresholds and the account lifecycle policy were preserved. No schema migration was needed for these fixes.

Restarted through Start_TriSense.bat. Login returned HTTP 200 and the updated lockout script was served. Before-and-after read-only snapshots matched for all presenter records and referenced template bytes. No account repair or deletion was performed. If a later audit identifies a suspected duplicate, first preserve the records and templates, verify their associations, then confirm the identity and get authorization for any account lifecycle change. Similarity alone cannot establish ownership.

Capture-quality versus saved-template drift remains unresolved for the live account. Complete the consented two-capture comparison in diagnose_face.py before retrying normal login. Live face-and-voice completion, role selection and separate Gesture and Voice PowerPoint sessions with History remain pending.

Verification with Python 3.11: python -m unittest discover -s tests ran 134 tests and reported OK. The browser synthetic lifecycle used real OpenCV face templates and local NumPy voice profiles with fixture recordings and stubbed speaker embeddings. A child process reopened its SQLite fixture from a different working directory and resolved the original account into the face step. Additional checks covered concurrent confirmations, rejected partial publication, invalid and incorrectly linked templates, and lockout. Pip check reported no broken requirements, node --check passed, and the deployed landing, login and controls routes returned HTTP 200.

## Browser movement and authentication diagnostic (2026-12-08)

The existing startup log records camera open, usable frames, movement, return, and three centered verification frames with zero identity matches. Voice and session creation were not reached in that attempt. The underlying reason for the face scores remains open. Run the consented two-capture comparison in diagnose_face.py before considering threshold changes or profile recovery.

Synthetic boxes verified both signed directions, neutral, wrong-way motion, return boundaries, and repeats. An unstable first box changed the movement origin, a one-frame detector excursion advanced the challenge, and one missing detection after return reset the challenge during sample collection. Evaluate stable baselines and transitions and bounded reacquisition with deterministic tests before live acceptance. Browser presentation gestures are pose-based. Confirm intended behavior before treating horizontal hand swipes as a feature requirement.

Python 3.11 unittest discovery ran 134 tests and reported OK. JavaScript syntax and pip check succeeded. Read-only SQLite quick_check returned ok. The running loopback server returned HTTP 200 for landing, start, login, and controls, and HTTP 403 for an unauthenticated workspace request. No new physical camera or microphone attempt was run. Code changes are pending approval. Live verification still requires both prompted directions, face and voice sign-in, role selection, logout, and authenticated PowerPoint gesture and voice sessions with History.
