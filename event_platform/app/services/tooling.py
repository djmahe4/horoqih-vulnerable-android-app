from __future__ import annotations

import shutil
import subprocess
from dataclasses import dataclass
from pathlib import Path
from typing import Sequence

ALLOWED_CATEGORIES = frozenset({"web", "pwn", "stego", "crypto"})
ALLOWED_SUBCOMMANDS: dict[str, frozenset[str]] = {
    "sha256sum": frozenset(),
    "file": frozenset(),
    "strings": frozenset({"-n"}),
    "ls": frozenset({"-la", "-l"}),
    "cat": frozenset(),
}
DEFAULT_IMAGE = "event-platform-ctf-tools:local"
DEFAULT_TIMEOUT_SECONDS = 15
DEFAULT_CPUS = "0.5"
DEFAULT_MEMORY = "128m"
DEFAULT_PIDS_LIMIT = "64"
DEFAULT_USER = "65534:65534"


class ToolingError(ValueError):
    """Raised when an offline tooling request violates safety policy."""


@dataclass(frozen=True)
class ToolResult:
    status: str
    command: list[str]
    returncode: int | None
    stdout: str
    stderr: str


def _resolve_workspace(base_dir: Path, team_slug: str, category: str) -> Path:
    if category not in ALLOWED_CATEGORIES:
        raise ToolingError(f"Unsupported category: {category}")
    if not team_slug or "/" in team_slug or "\\" in team_slug or ".." in team_slug:
        raise ToolingError(f"Invalid team slug: {team_slug}")

    teams_root = (base_dir / "teams").resolve()
    workspace = (teams_root / team_slug / category).resolve()
    if teams_root not in workspace.parents:
        raise ToolingError("Workspace path escapes ctf_challenges/teams root")
    if not workspace.is_dir():
        raise ToolingError(f"Workspace does not exist: {workspace}")
    return workspace


def _validate_command(subcommand: str, args: Sequence[str]) -> list[str]:
    if subcommand not in ALLOWED_SUBCOMMANDS:
        raise ToolingError(f"Subcommand not allowlisted: {subcommand}")
    for arg in args:
        if arg.startswith("/"):
            raise ToolingError(f"Absolute path argument disallowed: {arg}")
        if ".." in Path(arg).parts:
            raise ToolingError(f"Parent traversal argument disallowed: {arg}")
    return [subcommand, *args]


def build_docker_command(
    base_dir: Path,
    team_slug: str,
    category: str,
    subcommand: str,
    args: Sequence[str] = (),
    *,
    image: str = DEFAULT_IMAGE,
    cpus: str = DEFAULT_CPUS,
    memory: str = DEFAULT_MEMORY,
    pids_limit: str = DEFAULT_PIDS_LIMIT,
    user: str = DEFAULT_USER,
) -> list[str]:
    workspace = _resolve_workspace(base_dir, team_slug, category)
    validated = _validate_command(subcommand, args)
    return [
        "docker",
        "run",
        "--rm",
        "--network",
        "none",
        "--read-only",
        "--user",
        user,
        "--cpus",
        cpus,
        "--memory",
        memory,
        "--pids-limit",
        pids_limit,
        "--security-opt",
        "no-new-privileges",
        "-v",
        f"{workspace}:/workspace:ro",
        "-w",
        "/workspace",
        image,
        *validated,
    ]


def _docker_image_available(image: str) -> bool:
    if shutil.which("docker") is None:
        return False
    try:
        proc = subprocess.run(
            ["docker", "image", "inspect", image],
            capture_output=True,
            text=True,
            timeout=5,
            check=False,
        )
        return proc.returncode == 0
    except (OSError, subprocess.SubprocessError):
        return False


def run_offline_tool(
    base_dir: Path,
    team_slug: str,
    category: str,
    subcommand: str,
    args: Sequence[str] = (),
    *,
    image: str = DEFAULT_IMAGE,
    timeout_seconds: int = DEFAULT_TIMEOUT_SECONDS,
) -> ToolResult:
    """Admin-only offline Docker wrapper. Never wired to any FastAPI endpoint."""
    command = build_docker_command(
        base_dir,
        team_slug,
        category,
        subcommand,
        args,
        image=image,
    )
    if not _docker_image_available(image):
        return ToolResult(
            status="TOOL_UNAVAILABLE",
            command=command,
            returncode=None,
            stdout="",
            stderr="Local offline tool image is not available; use local static inspection.",
        )

    try:
        proc = subprocess.run(
            command,
            capture_output=True,
            text=True,
            timeout=timeout_seconds,
            check=False,
        )
        return ToolResult(
            status="OK" if proc.returncode == 0 else "TOOL_ERROR",
            command=command,
            returncode=proc.returncode,
            stdout=proc.stdout,
            stderr=proc.stderr,
        )
    except subprocess.TimeoutExpired:
        return ToolResult(
            status="TIMEOUT",
            command=command,
            returncode=None,
            stdout="",
            stderr=f"Tool execution timed out after {timeout_seconds}s.",
        )
