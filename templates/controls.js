const entryChoice = document.querySelector("#entry-choice");

function showLockCountdown(status, seconds) {
  const unlockAt = performance.now() + seconds * 1000;
  const update = () => {
    const remaining = Math.ceil((unlockAt - performance.now()) / 1000);
    status.textContent = remaining > 0
      ? `Account locked. Try again in ${remaining} seconds.`
      : "The lockout period has ended. You can try Login again.";
    if (remaining > 0) setTimeout(update, 1000);
  };
  update();
}

const lockStatus = document.querySelector("[data-lock-seconds]");
if (lockStatus) showLockCountdown(lockStatus, Number(lockStatus.dataset.lockSeconds));

for (const form of document.querySelectorAll("[data-capture]")) {
  let submitting = false;
  form.addEventListener("submit", async (event) => {
    if (submitting) {
      event.preventDefault();
      return;
    }
    submitting = true;
    const testing = event.submitter?.value === "test";
    for (const button of form.querySelectorAll("button")) button.disabled = true;
    const status = form.querySelector("[data-capture-status]");
    const voice = form.hasAttribute("data-voice");
    status.textContent = voice ? "Preparing microphone and speech recognition..." :
      form.dataset.preview ? "Opening camera..." : "Waiting for capture to complete...";
    if (!form.dataset.preview) return;
    event.preventDefault();
    const image = form.querySelector("[data-camera-image]");
    const view = form.querySelector("[data-camera-view]");
    const time = form.querySelector("[data-capture-time]");
    const meter = form.querySelector("[data-audio-meter]");
    const cancel = document.querySelector("[data-cancel-capture]");
    const data = new URLSearchParams(new FormData(form));
    if (testing) data.set("action", "test");
    const progressURL = new URL(form.dataset.preview, location.href);
    progressURL.searchParams.set("attempt", data.get("attempt"));
    const leadingButton = form.querySelector("button");
    leadingButton.textContent = testing ? "Testing microphone" : voice ? "Recording in progress" : "Camera in progress";
    const cancelButton = cancel.querySelector("button");
    const cancelLabel = cancelButton.textContent;
    if (testing) cancelButton.textContent = "Stop test";
    const resultPanel = document.querySelector("[data-recognition]");
    if (resultPanel) resultPanel.hidden = true;
    const previousMessage = document.querySelector("[data-capture-message]");
    if (previousMessage) previousMessage.hidden = true;
    let running = true;
    let retry = false;
    let retryFormLabel;
    let url;
    const stopCapture = async (cancelEvent) => {
      cancelEvent.preventDefault();
      try {
        const response = await fetch(progressURL, {method: "POST", body: data});
        if (response.ok) status.textContent = "Cancelling capture…";
      } catch {
        status.textContent = "Could not cancel. Wait for the capture to finish.";
      }
    };
    cancel.addEventListener("submit", stopCapture);
    async function poll() {
      try {
        const response = await fetch(progressURL);
        if (response.status === 410 && running) {
          leadingButton.textContent = "Capture timed out";
          status.textContent = "Time expired. Waiting for the device to release.";
          time.hidden = true;
          if (view) view.hidden = true;
          if (meter) meter.hidden = true;
          return;
        }
        if (response.status === 200 && running) {
          if (voice) {
            const current = await response.json();
            if (!running) return;
            const recording = ["ready", "record", "test"].includes(current.phase);
            time.hidden = meter.hidden = !recording;
            meter.querySelector("meter").value = Math.min(1, current.level);
            meter.querySelector("meter").max = 0.15;
            time.textContent = `${current.seconds} seconds of recording remaining`;
            const message = {
              prepare: "Preparing microphone and speech recognition...",
              ready: "Microphone ready. Wait for Recording.",
              record: "Recording. Say the phrase now.",
              test: "Microphone test is listening. Speak normally.",
              speech: "Checking the spoken phrase...",
              speaker: "Verifying the registered speaker..."
            }[current.phase];
            if (status.textContent !== message) status.textContent = message;
            return;
          }
          const blob = await response.blob();
          if (!running) return;
          if (url) URL.revokeObjectURL(url);
          url = URL.createObjectURL(blob);
          image.src = url;
          view.hidden = false;
          time.hidden = false;
          time.textContent = `${response.headers.get("X-Capture-Seconds")} seconds remaining`;
          const count = Number(response.headers.get("X-Faces-Detected"));
          const samples = Number(response.headers.get("X-Samples-Captured"));
          const required = Number(response.headers.get("X-Samples-Required"));
          const phase = response.headers.get("X-Capture-Phase");
          const message = phase === "reacquire" ? "Face briefly lost. Keep facing the camera." :
            count === 0 ? "Center your face and look straight at the camera." :
            count > 1 ? "Keep only your face in view." :
            phase === "move" ? `One face detected. Lean slightly to your ${form.dataset.direction} while facing the camera.` :
            phase === "return" ? "Movement detected. Return to where you started and hold still." :
            phase === "collect" ? `Hold still. Collected ${samples} of ${required} face samples.` :
            `Processing ${samples} of ${required} collected face samples.`;
          if (status.textContent !== message) status.textContent = message;
        }
      } finally {
        if (running && leadingButton.textContent !== "Capture timed out") setTimeout(() => poll().catch(() => {}), 200);
      }
    }
    try {
      const pending = fetch(form.getAttribute("action"), {method: "POST", body: data});
      poll().catch(() => {});
      const response = await pending;
      if (response.redirected) {
        location.assign(response.url);
      } else {
        const result = new DOMParser().parseFromString(await response.text(), "text/html");
        running = false;
        const retryForm = result.querySelector("[data-preview]");
        retry = Boolean(retryForm);
        status.textContent = result.querySelector("[role=status]")?.textContent ||
          "Capture failed. Return to Start Presentation and retry.";
        if (retry) {
          retryFormLabel = retryForm.querySelector("button").textContent;
          const attempt = retryForm.elements.namedItem("attempt");
          if (attempt) form.elements.namedItem("attempt").value = attempt.value;
          if (voice) {
            const phrase = result.querySelector("[data-voice-phrase]");
            if (phrase) document.querySelector("[data-voice-phrase]").textContent = phrase.textContent;
            const recognition = result.querySelector("[data-recognition]");
            if (recognition && !recognition.hidden) {
              resultPanel.querySelector("[data-expected]").textContent = recognition.querySelector("[data-expected]").textContent;
              resultPanel.querySelector("[data-heard]").textContent = recognition.querySelector("[data-heard]").textContent;
              resultPanel.hidden = false;
            }
          }
          form.dataset.direction = retryForm.dataset.direction;
          document.querySelector("[data-capture-instruction]").textContent =
            result.querySelector("[data-capture-instruction]").textContent;
        } else {
          leadingButton.textContent = "Capture ended";
          const restart = document.createElement("a");
          const lock = result.querySelector("[data-lock-seconds]");
          restart.href = lock ? "/entry/login" : "/start";
          restart.textContent = lock ? "Continue to login" : "Return to Start Presentation";
          if (lock) showLockCountdown(status, Number(lock.dataset.lockSeconds));
          status.after(restart);
        }
      }
    } catch {
      leadingButton.textContent = "Capture status unavailable";
      status.textContent = "Could not reach the server. Return to Start Presentation and retry.";
    } finally {
      running = false;
      submitting = false;
      if (view) view.hidden = true;
      if (meter) meter.hidden = true;
      time.hidden = true;
      image?.removeAttribute("src");
      if (url) URL.revokeObjectURL(url);
      cancel.removeEventListener("submit", stopCapture);
      cancelButton.textContent = cancelLabel;
      if (retry) {
        leadingButton.textContent = retryFormLabel;
        for (const button of form.querySelectorAll("button")) button.disabled = false;
      }
    }
  });
}
if (entryChoice && typeof entryChoice.showModal === "function") {
  document.querySelector("[data-entry-choice]").addEventListener("click", (event) => {
    if (event.metaKey || event.ctrlKey || event.shiftKey || event.altKey) return;
    event.preventDefault();
    entryChoice.showModal();
  });
}

for (const form of document.querySelectorAll("[data-generation]")) {
  form.addEventListener("submit", () => {
    for (const button of document.querySelectorAll("[data-generation] button")) {
      button.disabled = true;
    }
    form.querySelector("button").textContent = "Generating…";
  });
}
for (const list of document.querySelectorAll("[data-flashcards]")) {
  const cards = [...list.children];
  let position = 0;
  const next = document.createElement("button");
  next.type = "button";
  next.textContent = "Next card";
  next.addEventListener("click", () => {
    cards[position].querySelector("details").open = false;
    position = (position + 1) % cards.length;
    update();
  });
  const status = document.createElement("p");
  status.setAttribute("role", "status");
  function update() {
    cards.forEach((card, index) => { card.hidden = index !== position; });
    status.textContent = `Card ${position + 1} of ${cards.length}`;
  }
  list.after(status, next);
  update();
}
for (const panel of document.querySelectorAll("[data-show-status]")) {
  async function refresh() {
    try {
      const response = await fetch(panel.dataset.showStatus);
      if (response.status === 403 || response.status === 404) {
        panel.querySelector("[data-show-actions]").hidden = true;
        panel.querySelector("[data-feedback]").textContent = "The presentation session is no longer available.";
        return;
      }
      if (response.ok) {
        const current = await response.json();
        const running = current.state === "running" || current.state === "paused";
        panel.querySelector("[data-state]").textContent = current.state.replaceAll("_", " ");
        panel.querySelector("[data-position]").textContent = current.slide ?? "Unavailable";
        panel.querySelector("[data-seconds]").textContent = current.seconds;
        const feedback = panel.querySelector("[data-feedback]");
        if (feedback.textContent !== current.feedback) feedback.textContent = current.feedback;
        panel.querySelector("[data-show-actions]").hidden = !running;
        panel.querySelector("[data-restart]").hidden = running;
        panel.querySelector("[data-pause]").hidden = current.state !== "running";
        panel.querySelector("[data-resume]").hidden = current.state !== "paused";
        panel.querySelector("[data-confirm]").hidden = !current.confirm;
      }
    } catch {
      panel.querySelector("[data-feedback]").textContent = "The local server could not be reached. Retrying.";
    }
    window.setTimeout(refresh, 2000);
  }
  refresh();
}
