from __future__ import annotations

import shlex
import subprocess
from dataclasses import dataclass
from pathlib import Path
from typing import Iterable, List


ALLOWED_EXT = {
    ".cs",
    ".csproj",
    ".sln",
    ".json",
    ".md",
    ".yml",
    ".yaml",
    ".editorconfig",
    ".props",
    ".targets",
    ".http",
    ".gitignore",
    ".sample",
    ".txt",
    ".config",
}


@dataclass
class SafeWorkspace:
    """Read/write workspace restricted to a single root directory."""
    root: Path

    @classmethod
    def from_dir(cls, root_dir: str) -> "SafeWorkspace":
        p = Path(root_dir).resolve()
        p.mkdir(parents=True, exist_ok=True)
        return cls(root=p)

    def _resolve_under_root(self, rel_path: str) -> Path:
        rel = Path(rel_path)
        if rel.is_absolute():
            raise ValueError("Absolute paths are not allowed.")
        candidate = (self.root / rel).resolve()
        if self.root not in candidate.parents and candidate != self.root:
            raise ValueError(f"Refusing to write outside workspace: {rel_path}")
        if candidate.suffix and candidate.suffix.lower() not in ALLOWED_EXT:
            raise ValueError(f"Extension not allowed: {candidate.suffix}")
        return candidate

    def write_text(self, rel_path: str, content: str) -> str:
        p = self._resolve_under_root(rel_path)
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(content, encoding="utf-8")
        return f"Wrote {rel_path} ({len(content)} chars)"

    def read_text_if_exists(self, rel_path: str) -> str | None:
        p = self._resolve_under_root(rel_path)
        if not p.exists():
            return None
        return p.read_text(encoding="utf-8")

    def list_tree(self, max_files: int = 200) -> List[str]:
        lines: List[str] = []
        count = 0
        for path in sorted(self.root.rglob("*")):
            if count >= max_files:
                lines.append("... (truncated)")
                break
            if path.is_dir():
                continue
            rel = path.relative_to(self.root).as_posix()
            lines.append(rel)
            count += 1
        return lines


class DotnetRunner:
    """Run dotnet commands with an allowlist."""
    def __init__(self, workspace: SafeWorkspace):
        self.workspace = workspace

    def run(self, command: str, timeout_s: int = 600) -> str:
        # Accept either "dotnet ..." or already tokenized like "dotnet new sln ..."
        tokens = shlex.split(command)
        if not tokens:
            raise ValueError("Empty command")
        if tokens[0] != "dotnet":
            raise ValueError(f"Command not allowed: {tokens[0]}")

        proc = subprocess.run(
            tokens,
            cwd=str(self.workspace.root),
            capture_output=True,
            text=True,
            timeout=timeout_s,
        )
        out = (proc.stdout or "") + "\n" + (proc.stderr or "")
        return out.strip()