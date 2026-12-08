from typing import Any

from modules.storage import load_permissions


class PermissionManager:
    def __init__(self, permissions: dict[str, Any] | None = None) -> None:
        self.permissions = permissions if permissions is not None else load_permissions()

    def domains(self) -> list[str]:
        return list(self.permissions)

    def roles(self, domain: str) -> list[str]:
        if domain not in self.permissions:
            raise ValueError(f"Unknown domain: {domain}")
        return list(self.permissions[domain])

    def profile(self, domain: str, role: str) -> dict[str, list[str]]:
        try:
            raw = self.permissions[domain][role]
        except KeyError as error:
            raise ValueError(f"Unsupported domain/role selection: {domain} / {role}") from error
        return {
            "gestures": list(raw.get("gestures", [])),
            "voice_commands": list(raw.get("voice_commands", [])),
        }

    def allows(self, domain: str, role: str, channel: str, action: str) -> bool:
        if channel == "manual":
            profile = self.profile(domain, role)
            raw = self.permissions[domain][role]
            return action in raw.get("manual", profile["voice_commands"])
        if channel not in {"gestures", "voice_commands"}:
            raise ValueError(f"Unknown permission channel: {channel}")
        return action in self.profile(domain, role)[channel]
