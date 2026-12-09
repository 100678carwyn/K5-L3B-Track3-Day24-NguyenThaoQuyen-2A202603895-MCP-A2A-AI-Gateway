from __future__ import annotations

import os
import re
from dataclasses import dataclass
from pathlib import Path

from dotenv import load_dotenv

TEAM_KEY_PATTERN = re.compile(r"^sk-team-[A-Za-z0-9_-]{16,128}$")


def api_key_from_env() -> str:
    """The key that identifies this student to the evidence server and in its audit log."""
    return os.getenv("MCP_API_KEY", "").strip()


@dataclass(frozen=True)
class Settings:
    team_api_key: str
    mcp_endpoint: str
    root: Path

    @classmethod
    def load(cls, root: Path | None = None) -> Settings:
        resolved_root = (root or Path.cwd()).resolve()
        load_dotenv(resolved_root / ".env")
        team_key = api_key_from_env()
        mcp_endpoint = os.getenv("MCP_ENDPOINT", "").strip()
        errors: list[str] = []
        if not TEAM_KEY_PATTERN.fullmatch(team_key):
            errors.append(
                "MCP_API_KEY must look like sk-team-<16+ letters, digits, _ or ->, "
                "e.g. sk-team-<your student id>_<random>"
            )
        if not mcp_endpoint.startswith(("http://", "https://")):
            errors.append("MCP_ENDPOINT must be an absolute HTTP(S) URL")
        if errors:
            raise ValueError("; ".join(errors))
        return cls(team_key, mcp_endpoint, resolved_root)
