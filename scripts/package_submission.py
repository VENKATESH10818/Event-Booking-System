"""Create a source ZIP without local secrets, Git data, caches, or test logs."""

import argparse
import os
import re
from pathlib import Path
from zipfile import ZIP_DEFLATED, ZipFile


ROOT = Path(__file__).resolve().parents[1]
EXCLUDED_DIRS = {
    ".git",
    ".pytest_cache",
    ".mypy_cache",
    ".ruff_cache",
    ".tox",
    ".nox",
    "__pycache__",
    ".venv",
    "venv",
    "dist",
    "build",
    "htmlcov",
    "logs",
    "tmp",
    "temp",
    "node_modules",
}

EXCLUDED_SUFFIXES = {
    ".pyc",
    ".pyo",
    ".zip",
    ".log",
    ".tmp",
    ".temp",
    ".bak",
    ".orig",
    ".swp",
    ".out",
    ".err",
    ".sqlite",
    ".sqlite3",
    ".db",
    ".pem",
    ".key",
    ".p12",
    ".pfx",
}

SECRET_PATTERNS = (
    ("private key", re.compile(r"-----BEGIN (?:RSA |EC |OPENSSH |DSA )?PRIVATE KEY-----")),
    ("AWS access key", re.compile(r"\bAKIA[0-9A-Z]{16}\b")),
    ("GitHub token", re.compile(r"\bgh[pousr]_[A-Za-z0-9_]{20,}\b")),
    ("Google API key", re.compile(r"\bAIza[0-9A-Za-z_-]{35}\b")),
    ("Stripe live key", re.compile(r"\b(?:sk|rk)_live_[A-Za-z0-9]{20,}\b")),
    (
        "JWT",
        re.compile(
            r"\beyJ[A-Za-z0-9_-]{20,}\.eyJ[A-Za-z0-9_-]{10,}\."
            r"[A-Za-z0-9_-]{10,}\b"
        ),
    ),
)


def _excluded_file(name: str) -> bool:
    lowered = name.lower()
    return (
        (lowered.startswith(".env") and lowered != ".env.example")
        or lowered in {
            "app_check.txt",
            "credentials.json",
            "service-account.json",
            "id_rsa",
            "id_ed25519",
            ".coverage",
        }
        or Path(lowered).suffix in EXCLUDED_SUFFIXES
        or lowered.endswith("_check.txt")
        or lowered.startswith(("inspect_", "inspection_", "tmp_", "temp_"))
        and lowered.endswith((".txt", ".log", ".out", ".err"))
        or (lowered.startswith("test_") and lowered.endswith(".txt"))
        or (lowered.startswith("alembic_") and lowered.endswith(".txt"))
        or (lowered.startswith("test_") and lowered.endswith((".log", ".out", ".err")))
    )


def _assert_no_secret_tokens(source: Path) -> None:
    if source.name.lower() == ".env.example":
        return
    try:
        contents = source.read_text(encoding="utf-8")
    except (UnicodeDecodeError, OSError):
        return

    for label, pattern in SECRET_PATTERNS:
        if pattern.search(contents):
            relative = source.relative_to(ROOT)
            raise ValueError(
                f"Possible {label} detected in {relative}; remove or rotate it "
                "before packaging."
            )


def create_archive(output: Path) -> Path:
    output = output.resolve()
    output.parent.mkdir(parents=True, exist_ok=True)

    with ZipFile(output, "w", compression=ZIP_DEFLATED) as archive:
        for current, dirs, files in os.walk(ROOT):
            dirs[:] = sorted(
                name for name in dirs if name.lower() not in EXCLUDED_DIRS
            )
            for name in sorted(files):
                if _excluded_file(name):
                    continue
                source = Path(current, name)
                if source.is_symlink():
                    continue
                _assert_no_secret_tokens(source)
                archive.write(source, source.relative_to(ROOT))
    return output


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--output",
        type=Path,
        default=Path("dist/event-booking-system-submission.zip"),
        help="Output ZIP path, relative to the project root unless absolute.",
    )
    args = parser.parse_args()
    output = args.output if args.output.is_absolute() else ROOT / args.output
    print(create_archive(output))


if __name__ == "__main__":
    main()
