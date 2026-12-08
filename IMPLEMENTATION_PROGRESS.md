# TriSense AI browser implementation

## Working decisions

SRS v1.2 approval remains pending. The Flask interface runs alongside the Tkinter implementation in the repository. A Windows workspace lock allows one active process against the presenter store at a time. Both entry points use the existing SQLite tables, biometric template formats, login lockout, and interrupted-draft recovery. The browser process uses its own role fields on presenter records because Tkinter uses domain-specific role presets. Changing browser roles leaves the desktop role intact.

Waitress listens on 127.0.0.1:8765. Flask verifies the Host header and source address, rejects POSTs without a session-bound CSRF token, and keeps the authorized session in server memory. Browser pages instruct the user while the local Python process operates Windows devices. The browser never receives biometric frames, recordings, templates, or a local presentation path. The server releases captured enrollment data when the flow is cancelled, superseded, or expires on the next request.

### Proposed SRS change

FR-094 and OP-06 describe login-only gesture authorization. Retain fresh face matching and hand proximity as conditions for gesture execution. Extend the gesture tests associated with FR-058–FR-062 and NFR-004 to report unintended acceptance and authorized gesture rejection under realistic lighting and positioning. This mitigates the risk of another person's gesture advancing the slides, but can reject gestures when the presenter moves out of view. Tkinter has automated authorization and frame-expiry evidence. Equivalent Flask gesture control and the live multi-person test remain open. Formal approval is pending.

## Continuation record

| Requirements | Work completed | Evidence | Next action |
|---|---|---|---|
| FR-001–FR-005 | Landing, entry choices, sign-up validation and protected entry | Waitress HTTP smoke, Flask CSRF, host and session tests | Verify entry in supported Windows browsers. |
| FR-006–FR-019, FR-092–FR-093 | Local capture, movement challenge, spoken phrase, biometric matching and shared lockout wired | Flask fixture flow tests and temporary SQLite tests | Move device reads into a cancellable worker with enforceable deadlines, handle unusable input within a step, and run a consented hardware pilot. |
| FR-024–FR-034 | Four exact SRS roles, transactional cooldown, role selection after login, logout and inactivity options | Role, session isolation and expiry tests | Implement role-specific tools, remaining workspace pages and presentation-aware timers. |
| FR-036–FR-040 | Private, validated PPTX library, user-owned listing and selection | Real PPTX upload, damaged-file and authorization tests. Account deletion removes its owned files. | Connect selected deck to browser Voice and Gesture controls. |
| FR-073, FR-076 | Owner-only display name changes and audit event, role change link | Duplicate-name denial, ID isolation and audit checks | Integrate all remaining profile and activity-log requirements. |

Phase 2 and shared workspace features are implemented. Full role workspaces and browser presentation control remain incomplete. The latest completed check is FR-040 browser listing and selection. The next implementation is browser-owned PowerPoint session lifecycle with cancellable Windows device workers, followed by voice and gesture mode integration. Integration fixtures did not verify actual microphone, camera, or Office behavior from the Flask process. Existing F06, F07, F10, F11 and F16 conclusions remain in REMEDIATION.md.

Changed files include web_app.py, modules/browser_biometrics.py, modules/storage.py, requirements.txt, templates, tests/test_browser.py, README.md, REQUIREMENTS_TRACEABILITY.md, and REMEDIATION.md.

Final checkpoint: 82 tests passed in 3.926 seconds and pip check found no broken requirements. Of 123 requirements, 19 are implemented and verified in the recorded scope, 6 are implemented but partially verified, 76 are partially implemented, 21 are not implemented, and FR-094 is a documented deviation.

## Strict SRS checkpoint

Flask is the primary product target. Tkinter remains available for migration and regression testing. Account deletion now uses the browser with fresh face and voice checks, immediate disablement, and delayed purge. The administrator recovery UI and approval CLI are unavailable pending approval. The stronger gesture safeguards are retained.

85 tests passed in 3.983 seconds. The updated matrix reconciles 123 requirements. Next implementation: the Windows-profile biometric migration and permission validation for SEC-002, then the missing browser presentation and workspace features. The existing templates have been preserved. Role-specific Gemini tools, History, Analytics, and live browser verification remain open.

## Protected storage and browser workspace checkpoint

| Requirement | Implemented | Verification | Next action |
|---|---|---|---|
| SEC-002 | Move both template types into a per-store folder under the Windows profile with a user-only inherited DACL. Verify each copy, commit updated SQLite references, then remove verified legacy copies. Journal deletes on each file's volume and retain legacy journal compatibility. | Disposable files passed real Windows ACL, reference, rollback and retry tests. Flask refuses static template requests. Existing enrolled profiles were left untouched. | Run the protected build with a consenting presenter on the target workstation. |
| FR-069, FR-070, FR-090 | Owner-only Activity Log, failed login totals, logout, expiry, role changes, uploads and tool events. | Owner isolation, unknown-event exclusion and authenticated HTTP routes tested. | Add browser presentation command and re-enrollment events. |
| FR-071 | Browser-side choice from server-discovered camera and microphone indexes. Selected devices apply at sign-in with an explicit default-device fallback. | Route fixtures verify validation and next-sign-in use. | Verify actual device selection and reconnection with consenting users. |
| FR-064, FR-065, FR-080–FR-088 | All 16 exact Table 3 tools, role guards, text and document handling, explicit generation, saved results and three exports. | Locally verified file extraction, generated file formats, duplicate protection, malformed response handling, private history, and role isolation. The official SDK is installed. No live provider call was made. | A deployer with an eligible account must verify the configured model. Add a reusable library for non-PPTX source documents and full browser compatibility checks. |

Baseline was 85 tests. Final suite passed 94 tests in 12.163 seconds. pip check reported no broken requirements. Waitress startup using a disposable store and real ACLs returned HTTP 200. Unauthenticated Analytics, History and tool access returned 403; the static template probe returned 404. The workspace sandbox denied ACL changes, so the real ACL tests ran outside it on temporary fixtures. The non-escalated suite substitutes the single ACL mutation call.

Current phase: browser workspace and role-tool implementation complete for the features above. Next implementation: bind an owner-selected PPTX to a browser-controlled PowerPoint session, then attach mutually exclusive Voice and Gesture workers and persist actual start/end and command events for FR-041–FR-070. OP-02, OP-03 and OP-10 remain open. The stronger gesture safeguards remain and the SRS approval status did not change.

## Browser PowerPoint checkpoint

- An authenticated, role-selected owner can select a stored PPTX and start it in Windows PowerPoint from the browser. One background worker owns either Voice or Gesture. A second start, mode switch, or stale confirmation cannot modify the active show. Browser status polls real COM position and worker outcomes. Logout, shutdown, and loss of browser heartbeat stop the session.
- Voice uses a fresh phrase and speaker match before start and verifies every recognized command before dispatch. Gesture uses the exact Table 2 mapping and a one-second hold, with fresh presenter face matching and hand proximity. Zoom remains a recognized rejection pending OP-10. OP-02 uses a provisional 15-second confirmation window and OP-03 uses PowerPoint's paused state. These are implementation decisions pending approval.
- SQLite stores show ownership, duration inputs, role, mode, outcomes, recognized-to-COM timing for executed device commands, and distinct command counts. History combines presentation sessions and tool results newest first. Browser-owned analytics and account purge include these records. Restart marks interrupted records at their last recorded activity.
- Commands: `.venv/Scripts/python.exe -m unittest discover -s tests -q` passed 99 tests in 7.085 seconds. `pip check` passed. Live COM with a disposable deck verified position, slide jump, paused navigation rejection, resume and end. A Flask test-client run with real Office COM and fixture biometric/device inputs verified browser start, pause, resume, explicit End confirmation and persisted History. No live presenter data, microphone, webcam or Gemini call was used in this run.
- Next: test the browser workers with consenting participants and actual devices. Measure NFR-004 outcomes and NFR-001 latency under the SRS conditions, test browser background-tab heartbeat and Office process disconnect/restart, and verify unsupported-pose feedback on live devices. Run the OP-10 zoom feasibility experiment and confirm the open SRS decisions. Continue remaining implementation rows in REQUIREMENTS_TRACEABILITY.md.

## 2026-12-05 capture reliability checkpoint

FR-008, FR-013, FR-053 and FR-071 retain their existing statuses. Fixed-duration capture checks for stream overflow and invalid samples. Targeted remediation suite passed 31 tests and full discovery passed 100. NFR-004 is the only unimplemented requirement. See REMEDIATION.md for the evaluation procedure and actual microphone probe. Continue with browser camera delivery and disposable Office disconnect/restart checks while live microphone acceptance is pending. Keep the 123-row classifications until each requirement has evidence for a status change.

## Partial implementation queue at the 100-test baseline

I = independently actionable, H = hardware, P = consenting participants, C = provider credentials, A = approval, F = feasibility. For each row, the dependency column identifies what is needed for acceptance. External dependencies do not block the fixture and code work marked I.

| ID | Missing behavior or evidence | Dependency | Blocker | Action | Acceptance |
|---|---|---|---|---|---|
| FR-002 | Entry page replaces required two-button dialog | I | None identified | Implement accessible dialog | Start opens a keyboard-operable sign-up/login choice |
| FR-003 | Role gate evidence omits some workspace endpoints | I | None identified | Check protected routes together | Anonymous and roleless sessions denied for every listed feature |
| FR-009 | Local file and SQLite reference evidence incomplete | I | None identified | Trace both enrollments and no-password login | Both references resolve locally and credentials are unnecessary |
| FR-010 | Enrollment deadlines and retry need per-step coverage | I/H | H | Enforce deadline through capture and persistence | Expired capture cannot enroll and retry works |
| FR-012 | Device-specific messages and remediation incomplete | I/H | H | Review each capture failure | Each unavailable device is named with connection and permission guidance |
| FR-014 | Desktop parity and live browser movement acceptance open | I/H | H | Check every supported login path | Every supported login requires an accepted fresh movement |
| FR-015 | Successful attempt reset and role redirect need joint evidence | I | None identified | Test successful login after a failure | Counter resets and role selection opens |
| FR-016 | Per-stage accounting and cancellation evidence incomplete | I/H | H | Exercise mismatch, invalid input, cancel and timeout | Exactly one failure per mismatch and no voice after failed face |
| FR-019 | End-to-end face and voice deadlines need evidence | I/H | H | Test expiry before accepting each result | Both exceedance cases retry without increment |
| FR-021 | Step-specific failure messages need alignment | I | None identified | Review and test account and biometric errors | Each requested failure produces distinct feedback |
| FR-023 | Old template rejection remains open | I/H | H | Complete replacement path and verify old matches fail | Only replacement accepted after re-enrollment |
| FR-031 | Profile lacked direct role form | I | None identified | Reuse workspace role submit | Profile choice applies and fourth change is blocked |
| FR-033 | Window closure versus server shutdown behavior open | I/H | H | Exercise real-browser close and server stop | Session ceases when application closes |
| FR-036 | Upload row predates browser integration | I | None identified | Verify owned PPTX upload and reject unsuitable files | Valid PPTX selectable and invalid files rejected |
| FR-043 | Zoom conditional on OP-10 | F | F | Probe controlled slideshow and implement supported outcome | Both mappings operate or provide SRS fallback |
| FR-044 | Threshold calibration and immutable settings evidence open | I/A | A | Review dispatch gates and run OP-01 pilot | Below-threshold commands never reach COM |
| FR-074 | Complete browser re-enrollment with liveness missing | I/H | H | Connect profile replacement and challenge | Updated face or voice saved after fresh challenge |
| FR-075 | Fresh current checks before replacement need coverage | I/H | H | Gate replacement on both existing biometrics | Either failure preserves both enrolled templates |
| FR-079 | Full purge and interrupted cleanup acceptance open | I/H | H | Check fixture records and restart on Windows | All listed data gone at eligibility boundary |
| FR-082 | Full formats and size boundary need coverage | I | None identified | Test supported inputs and package limits | Each format works within limits and oversize is rejected |
| FR-089 | Some events have empty detail | I | None identified | Populate short privacy-safe details | Known actor, time, event and detail rendered |
| FR-090 | Registration and re-enrollment audit gaps remain | I | None identified | Record required outcomes in existing log | All named events appear in owner log |
| FR-091 | Retention lifecycle evidence incomplete | I | None identified | Exercise event persistence and purge | Rows survive restart until owner purge |
| FR-092 | Four-word and no-repeat rules need full path coverage | I/H | H | Exercise enrollment, login, start and retry | Each challenge follows fixed list and never immediately repeats |
| FR-093 | Invalid sensor inputs need retry feedback through deadline | I/H | H | Distinguish input quality outcomes | Invalid frames or audio are retryable and do not count |
| NFR-001 | Fixed runs and OP-01 pass rule outstanding | H/P/A | H/P/A | Collect per-command timings under NFR-002 conditions | Report median and maximum per mode and condition |
| NFR-002 | Lighting-condition latency report missing | H/P | H/P | Run repeatable lighting trials | Record conditions, counts and measured latencies |
| NFR-003 | Reference workstation coverage open | H | H | Run on specified Windows hardware | Record app behavior on reference specification |
| NFR-005 | Single-user cross-session evidence incomplete | I | None identified | Verify second client and process exclusion | Only one authenticated user can operate at once |
| NFR-006 | Dependency failure behavior needs integrated coverage | I/H/C | H/C | Test absence and cleanup for each dependency | Clear feedback and no partial operation |
| NFR-007 | Failure messages need complete review | I | None identified | Exercise visible failure paths | Each observed failure gives a next action |
| NFR-008 | Offline operation needs clean deployment verification | I | None identified | Run local workflows offline with prepared models | Only generation depends on internet |
| NFR-009 | Rendered visual and readability review open | I | None identified | Inspect existing layouts in supported browsers | Requested colors and readable interactions shown |
| NFR-010 | Interface and command language evidence incomplete | I | None identified | Review visible strings and command mapping | English labels and supported phrases throughout |
| NFR-011 | Maintainability evidence incomplete | I | None identified | Trace module boundaries and runtime entry paths | Named concerns map to maintained modules |
| NFR-012 | Windows and three-browser coverage open | H | H | Run actual browser workflows | Required Windows/browser scope demonstrated |
| NFR-013 | Manual needs start, data path and key verification | I | None identified | Exercise documented setup on disposable store | Each documented step matches deployment |
| SAF-001 | Full confidence gate evidence and OP-01 calibration open | I/A | A | Run boundary scenarios in both modes | Subthreshold input never dispatches |
| SAF-003 | Feedback needs coverage for all command outcomes | I/H | H | Check rendered feedback on both device workers | Every outcome yields on-screen feedback |
| SAF-005 | Live rejection of other speakers open | H/P | H/P | Test authorized presenter with consenting second speaker | Other speaker cannot execute commands |
| SEC-001 | Credential-free login and biometric display review open | I | None identified | Review routes and responses | No credentials used and no template bytes served |
| SEC-003 | Source and config key-handling verification open | I | None identified | Check credential paths and responses | Key stays outside source and browser |
| SEC-004 | Liveness, phrase and cross-interface lockout acceptance open | I/H | H | Exercise full login and retry lifecycle | All factors required and lockout enforced |
| SEC-005 | Complete multi-account isolation matrix open | I | None identified | Exercise owner-only routes and storage | Every listed resource isolated |
| SEC-006 | Protected route coverage incomplete | I | None identified | Map and verify session gates | Every protected call rejects absent session |
| SEC-008 | Combined validation evidence incomplete | I | None identified | Test file, text and slide-number boundaries | Invalid input rejected before use |
| SEC-009 | Required event coverage remains open | I | None identified | Compare Activity Log with FR-090 scenarios | Every listed security event is recorded |
| SEC-010 | Outbound data verification incomplete | I/C | C | Review local model paths and provider payload | Only approved role-tool content leaves workstation |

### Continuation results

Baseline 100 tests passed. Final browser test module passed 22 tests. Full discovery passed 102 tests in 11.055 seconds and pip check found no broken requirements. The baseline queue above contains all 48 original partial rows. FR-031 is verified. FR-036 and FR-079 are implemented with acceptance pending. Forty-five rows remain partial. Browser presentation interruption fixes and tests changed modules/browser_presentation.py and tests/test_browser.py. Profile role selection also changed web_app.py and templates/profile.html. The three trackers record the evidence and remaining Office COM blocker. The next independent requirement is FR-002, the two-choice sign-up and login dialog with keyboard and focus verification.

FR-002 follow-up. Implemented the native Start Presentation dialog through templates/landing.html, templates/controls.js and web_app.py. Fixture route test covers the two destinations and signed-in state. Full discovery passed 103 tests. FR-002 moves from partial to implemented with live browser acceptance pending. The next browser check is to open the dialog with Enter, verify focus and Escape, and follow both destinations in Chrome and Edge. FR-003 remains the next independently actionable route coverage item.

## FR-003 continuation

FR-003 moved from partially implemented to implemented and verified for the Flask product. The shared current-user check now verifies a supported selected role at every protected workspace endpoint, including show status and setup. The workspace selector and logout remain available before role selection. The baseline queue remains the reference for the remaining 43 partial requirements. FR-089 now records the destination role for successful changes. Other event details remain open. Modified web_app.py, modules/storage.py, tests/test_browser.py and the three trackers.

The 103-test baseline passed. Targeted browser route suite passed 24 tests before the activity detail assertion. Final discovery passed 104 tests in 9.343 seconds. pip check and node --check templates/controls.js passed. Next independent implementation is FR-089, populating privacy-safe details on remaining current log writers and asserting persistence in the Activity Log.

## Activity, analytics, export and evaluation checkpoint

104 baseline tests passed. Final discovery passed 110 tests in 7.220 seconds. pip check found no broken requirements. FR-091 moved to implemented and verified on owner retention and purge evidence. FR-089 and FR-090 stay partial because historical details and browser re-enrollment remain open. FR-068 now has a populated independent expected-value regression. FR-085 stays partially verified after real artifact parsing. NFR-004 stays incomplete with synthetic-tested offline analysis and no participant data. The existing queue continues with FR-074/FR-075, adding browser re-enrollment behind current face and voice verification and logging only successful replacement.

Changed modules/storage.py, modules/role_tools.py, modules/biometric_evaluation.py, tests/test_browser.py, tests/test_role_tools.py, tests/test_biometric_evaluation.py and the three project trackers.

## Browser biometric replacement checkpoint

FR-074 and FR-075 move from partially implemented to implemented but partially verified. The existing Flask flow verifies both current factors before a one-modality replacement, uses expiring account-bound state, and stages templates through the existing protected storage and deletion journal. The unchanged modality is copied to the new template ID. A fixture failure after staging exercises SQLite rollback, restoration of both old files, no success event and a fresh successful retry. Another route test covers failed current speaker verification, expiry and successful three-sample voice replacement. Remaining acceptance includes live verification of the replacement and rejection of obsolete samples.

FR-089 and FR-090 remain partial. The Activity Log renders a missing-detail label for historical blanks and records replacement success only within publication. The opt-in face, spoken phrase and speaker timing observer starts the NFR-004 browser instrumentation. Next action is to connect voice-command and gesture timings to an explicit trial recorder compatible with the evaluator. No attendee samples or recordings were collected.

Changed web_app.py, modules/storage.py, templates/profile.html, templates/analytics.html, tests/test_browser.py and the three project trackers. Reproduced 110 baseline tests. The final suite and environment evidence are in REMEDIATION.md.

## Timing and evaluation continuation

FR-010 and FR-019 now have a 15-second result acceptance deadline in the Flask capture handler. The exact boundary rejects a face result without counting a failed login. A blocking driver or model can return later than the deadline. The separate 75-second replacement-phase limit remains provisional because the SRS specifies the individual biometric step limit but gives no overall replacement authorization lifetime. It accommodates sequential checks and operator interaction while limiting reuse of fresh verification. The same account, session and original template binding remain required.

NFR-004 now has an opt-in TrialRecorder supporting explicit trial arming, separate expectations and observations, exclusion reasons and evaluator-compatible JSON export. Flask presentation workers emit recognition, authorization, device-open and COM execution observations where available. Consent and participant trials are still outstanding. No requirement changed classification. Next independent work is FR-090 event coverage and enforcing the capture deadline within the device/model path where cancellation is supported.

Changed web_app.py, modules/browser_presentation.py, modules/voice_commands.py, modules/biometric_evaluation.py, tests/test_browser.py, tests/test_biometric_evaluation.py and the three trackers.

## 2026-12-06 audit and recorder continuation

FR-090 now logs a lock expiry at the next authentication check even if the user does not finish login. Flask and Tkinter share storage.refresh_login_lock. An exact-boundary test verifies reset and one unlock event. FR-089 and FR-090 retain their partial classifications. Full cross-interface writer coverage remains to be established.

NFR-004 observations are bound to an opaque trial identity at capture, audio stream, camera-open or frame-operation start. Command authorization and execution carry the same bound callback. Closing the recorder cancels its active trial and prevents new arms. Deterministic tests cover delayed callbacks, cancellation and concurrent duplicates. Gesture camera read failure is recorded on the trial bound before the read. Other fault sources, timed hardware cancellation and live trials remain open.

Changed web_app.py, interface/app.py, modules/storage.py, modules/browser_presentation.py, modules/voice_commands.py, modules/biometric_evaluation.py, tests/test_browser.py, tests/test_biometric_evaluation.py, tests/test_permissions_and_pipeline.py and the trackers. Next independent implementation is to distinguish voice stream initialization and capture failures from recognizer/model failures at their source.

## Local browser GUI checkpoint

All browser templates now use a shared masthead and light navy/cyan stylesheet. Capture forms show a pending status and cancel action. The microphone recorder distinguishes initialization from interrupted, empty or invalid capture, and Flask classifies these as device failures rather than generic model errors. Browser command-stream and model-specific fault classification remain open. FR-089 and FR-090 remain partial. No traceability classifications changed.

Changed all browser HTML templates, templates/appearance.css, templates/controls.js, modules/voice_identification.py, web_app.py, tests/test_remediation.py, Start_TriSense.bat, README.md and the three trackers. The running server on 127.0.0.1:8765 returned 200 using its earlier cached stylesheet. Fresh Flask test-client checks verified the new HTML, CSS and JavaScript. Restart the server to load the updated build for interactive testing.

## Live demonstration preparation

Added an explicit presentation device discovery action, a visible SRS command reference and a five-slide numbered disposable PowerPoint deck. Device availability is reported separately from actual frame delivery and voice verification. Existing launcher and localhost binding are reused. Changed web_app.py, templates/show.html, tests/test_browser.py, TriSense_Demo_Navigation.pptx and project documentation. No SRS classification changed. Next live step is to run the numbered deck in an interactive Windows session with a consenting presenter and verify both modes independently.

## Frontend layout continuation

Reworked the landing entry into a responsive mode explanation and start sequence. Authentication forms use a narrower reading width. Role workspace places Start Presentation before role tools, and the presentation view groups actual state, slide position and elapsed time. Device discovery now reports when the selected microphone is missing from the enumerated inputs. Changed templates/landing.html, start.html, form.html, workspace.html, show.html and appearance.css. No requirement classification changed.

## Light theme and modal deployment

Updated templates/appearance.css, templates/landing.html and templates/form.html. The shared theme uses the specified palette and styled native controls. The Start dialog gains instructions, separate actions and native Cancel. Shared forms gain full-width labeled inputs and differentiated actions. Restarted and verified the actual localhost build. Baseline and final unittest discovery both passed 121 tests. Final suite took 24.438 seconds. pip check and JavaScript syntax check passed. No status promotion. Next live check is interactive dialog and form acceptance, followed by the numbered PowerPoint deck when Office and authorized test participants are available.

Refined landing header, control mode pictograms and three-step guide. Voice startup now distinguishes deadline expiry and microphone capture errors from speaker mismatches. Changed templates/landing.html, templates/appearance.css, web_app.py and tests/test_browser.py. Baseline and final suites passed 121 tests. Next independent acceptance is to use the numbered demo deck in separate Gesture and Voice sessions.

## Persistent identity and enrollment verification (2026-12-08)

Both browser and desktop entry points use modules.storage and migrate the private template directories under the presenter-workspace lock. The database resolves from the source tree as E:\New-FYP_Code\database\users.sqlite3. It does not depend on the launch directory. Duplicate comparison now checks the SQLite references for enrolled records before scanning existing templates and rejects invalid or incompatible voice data. Browser confirmation serializes enrollment and publication and discards failed drafts. Signup can select a camera index and microphone, Profile displays the signed-in account reference, and lockout responses show the remaining time. The live deployment was restarted with Start_TriSense.bat. Read-only pre/post comparison found the production presenter rows and template bytes identical. Live login and the FYP walkthrough are pending.
