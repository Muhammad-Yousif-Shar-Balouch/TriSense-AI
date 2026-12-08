"""Summarize manually observed, consented TriSense evaluation trials offline."""

import argparse
from collections import Counter, defaultdict
from copy import deepcopy
from datetime import datetime, timezone
from functools import partial
import json
import math
from pathlib import Path
import re
from statistics import median
from threading import Lock


DECISIONS = {"accept", "reject"}
CATEGORIES = {
    "login", "face", "speaker", "face_liveness", "voice_liveness",
    "command_speaker", "voice_command", "gesture", "gesture_other_hand",
}
EXCLUSIONS = {"device_failure", "application_failure", "lockout", "cancelled", "timeout"}
TIMINGS = ("recognition_ms", "execution_ms", "speaker_check_ms", "authentication_ms",
           "device_open_ms")
COMMANDS = {
    "start", "end", "pause", "resume", "next", "previous", "zoom_in", "zoom_out",
    "no_command", "unrecognized",
}
SECONDARY_OUTCOMES = {
    "authorization": DECISIONS,
    "device": {"opened"},
    "execution": {"executed", "failed", "rejected", "discarded", "pending_confirmation"},
}
TRIAL_SIGNALS = {
    "face_liveness": ("face", "observed"),
    "voice_liveness": ("speaker", "observed"),
    "gesture_other_hand": ("gesture", "authorization"),
}


class TrialRecorder:
    """Collect one explicitly armed trial at a time and export evaluator input."""

    def __init__(self, *, source, environment, consent_confirmed=False):
        if source == "consented_live" and consent_confirmed is not True:
            raise ValueError("Confirm participant consent before recording live trials.")
        self._dataset = dict(source=source, environment=deepcopy(environment), trials=[])
        summarize(self._dataset)
        self._lock = Lock()
        self._trial = None
        self._token = None
        self._closed = False
        self._completed_ids = set()

    def arm(self, *, trial_id, participant_id, category, condition, expected):
        if not all(isinstance(label, str) and re.fullmatch(r"[A-Za-z0-9_-]{1,64}", label)
                   for label in (trial_id, participant_id)):
            raise ValueError("Use short pseudonymous trial and participant IDs.")
        if category not in CATEGORIES or not isinstance(condition, str) or not condition.strip():
            raise ValueError("Provide a supported category and an environment condition.")
        valid_expected = (expected in COMMANDS - {"unrecognized"}
                          or isinstance(expected, str) and re.fullmatch(r"goto:[0-9]{1,8}", expected))
        if category in {"gesture", "voice_command"}:
            if not valid_expected:
                raise ValueError("Provide a supported expected command or no_command.")
        elif expected not in DECISIONS:
            raise ValueError("A decision trial expects accept or reject.")
        with self._lock:
            if self._closed:
                raise RuntimeError("The evaluation recorder is closed.")
            if self._trial is not None:
                raise RuntimeError("Finish or cancel the active trial first.")
            if trial_id in self._completed_ids:
                raise ValueError("The trial ID has already been recorded.")
            self._trial = dict(trial_id=trial_id, participant_id=participant_id,
                               timestamp=datetime.now(timezone.utc).isoformat(), category=category,
                               condition=condition, expected=expected)
            self._token = object()
            return self._token

    def bind(self):
        """Capture the active trial identity before starting an operation."""
        with self._lock:
            return partial(self, trial_token=self._token)

    def __call__(self, category, observed, elapsed_ms=None, timing="recognition_ms", *,
                 field="observed", trial_token=None):
        if field == "observed" and observed == "opened" and timing == "device_open_ms":
            field = "device"
        with self._lock:
            trial = self._trial
            if trial is None or trial_token is not self._token:
                return False
            trial_category = trial["category"]
            if TRIAL_SIGNALS.get(trial_category) == (category, field):
                field = "observed"
            elif trial_category != category:
                return False
            if field in trial:
                return False
            if field == "observed":
                labels = COMMANDS if trial_category in {"gesture", "voice_command"} else DECISIONS
                valid = observed in labels | EXCLUSIONS or (
                    labels is COMMANDS and isinstance(observed, str)
                    and re.fullmatch(r"goto:[0-9]{1,8}", observed))
            else:
                valid = field in SECONDARY_OUTCOMES and observed in SECONDARY_OUTCOMES[field]
            if not valid:
                raise ValueError("Use a supported observation label.")
            if elapsed_ms is not None:
                if (timing not in TIMINGS or type(elapsed_ms) not in (float, int)
                        or not math.isfinite(elapsed_ms) or elapsed_ms < 0):
                    raise ValueError("Use a supported timing with finite nonnegative milliseconds.")
                trial.setdefault(timing, elapsed_ms)
            trial[field] = observed
            return True

    def finish(self, outcome=None):
        """Close the trial, optionally marking a standardized exclusion reason."""
        with self._lock:
            self._finish_locked(outcome)

    def _finish_locked(self, outcome):
        if self._trial is None:
            raise RuntimeError("No evaluation trial is armed.")
        if outcome is not None:
            if outcome not in EXCLUSIONS:
                raise ValueError("Only a standardized exclusion can override the observation.")
            if "observed" in self._trial and self._trial["observed"] not in EXCLUSIONS:
                self._trial["observed_before_exclusion"] = self._trial["observed"]
            self._trial["observed"] = outcome
        if "observed" not in self._trial:
            raise ValueError("Record the observation or explicitly exclude the trial.")
        self._dataset["trials"].append(self._trial)
        self._completed_ids.add(self._trial["trial_id"])
        self._trial = None
        self._token = None

    def close(self):
        """Cancel an active trial and refuse further recording."""
        with self._lock:
            if self._trial is not None:
                self._finish_locked("cancelled")
            self._closed = True

    def snapshot(self):
        with self._lock:
            return deepcopy(self._dataset)

    def export(self, path):
        with self._lock:
            if self._trial is not None:
                raise RuntimeError("Finish or cancel the active trial before exporting.")
            payload = json.dumps(self._dataset, indent=2, allow_nan=False)
        with Path(path).open("x", encoding="utf-8") as destination:
            destination.write(payload + "\n")


def summarize(dataset):
    """Aggregate JSON-ready trials by category and condition without opening devices."""
    source = dataset["source"]
    if source not in {"consented_live", "synthetic"}:
        raise ValueError("Trial source must be consented_live or synthetic.")
    environment = dataset["environment"]
    if not all(environment.get(key) for key in ("hardware", "software")):
        raise ValueError("Record hardware and software metadata.")

    groups = defaultdict(list)
    seen = set()
    participants = set()
    for trial in dataset["trials"]:
        identifier = trial["trial_id"]
        participant = trial["participant_id"]
        if not identifier or identifier in seen or not participant:
            raise ValueError("Trials require unique IDs and pseudonymous participant IDs.")
        seen.add(identifier)
        participants.add(participant)
        if datetime.fromisoformat(trial["timestamp"]).tzinfo is None:
            raise ValueError("Trial timestamps must include a timezone.")
        category, condition = trial["category"], trial["condition"]
        if category not in CATEGORIES or not condition:
            raise ValueError("Provide a supported category and a condition.")
        expected, observed = trial["expected"], trial["observed"]
        if not expected or not observed or expected in EXCLUSIONS:
            raise ValueError("Provide a valid expected and observed outcome.")
        if category not in {"voice_command", "gesture"}:
            if expected not in DECISIONS or observed not in DECISIONS | EXCLUSIONS:
                raise ValueError("Decision trials use accept or reject, or an observed exclusion.")
        for key in TIMINGS:
            if key in trial:
                value = trial[key]
                if (type(value) not in (float, int) or not math.isfinite(value) or value < 0):
                    raise ValueError(f"{key} must be a finite, nonnegative duration.")
        groups[(category, condition)].append(trial)

    return {
        "source": source,
        "environment": environment,
        "trial_count": len(seen),
        "participant_count": len(participants),
        "groups": [dict(category=category, condition=condition, **_summary(rows))
                   for (category, condition), rows in sorted(groups.items())],
    }


def _rate(numerator, denominator):
    return numerator / denominator if denominator else None


def _summary(rows):
    excluded = Counter(row["observed"] for row in rows if row["observed"] in EXCLUSIONS)
    evaluated = [row for row in rows if row["observed"] not in EXCLUSIONS]
    confusion = defaultdict(Counter)
    for row in evaluated:
        confusion[row["expected"]][row["observed"]] += 1
    matches = sum(row["expected"] == row["observed"] for row in evaluated)
    report = dict(evaluated=len(evaluated), exclusions=dict(excluded),
                  recognition_failures=sum(row["observed"] == "unrecognized" for row in evaluated),
                  accuracy=_rate(matches, len(evaluated)),
                  confusion={label: dict(counts) for label, counts in confusion.items()})
    if rows[0]["category"] not in {"voice_command", "gesture"}:
        report.update(
            true_accepts=confusion["accept"]["accept"],
            false_rejects=confusion["accept"]["reject"],
            false_accepts=confusion["reject"]["accept"],
            true_rejects=confusion["reject"]["reject"],
            false_acceptance_rate=_rate(confusion["reject"]["accept"], sum(confusion["reject"].values())),
            false_rejection_rate=_rate(confusion["accept"]["reject"], sum(confusion["accept"].values())),
        )
    elif rows[0]["category"] == "voice_command":
        report["command_rates"] = {}
        for label in sorted({row["expected"] for row in evaluated} - {"no_command"}):
            positive = sum(row["expected"] == label for row in evaluated)
            true_negative = sum(row["expected"] != label and row["observed"] != label for row in evaluated)
            report["command_rates"][label] = {
                "positives": positive,
                "negatives": len(evaluated) - positive,
                "sensitivity": _rate(confusion[label][label], positive),
                "specificity": _rate(true_negative, len(evaluated) - positive),
            }
    report["latency"] = {}
    for key in TIMINGS:
        values = [row[key] for row in evaluated if key in row]
        if values:
            report["latency"][key] = dict(count=len(values), median=median(values), max=max(values))
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("trials", type=Path, help="UTF-8 JSON dataset containing source, environment and trials")
    args = parser.parse_args()
    try:
        report = summarize(json.loads(args.trials.read_text(encoding="utf-8")))
    except (KeyError, TypeError, ValueError, OSError) as error:
        parser.error(str(error))
    print(json.dumps(report, indent=2, allow_nan=False))


if __name__ == "__main__":
    main()
