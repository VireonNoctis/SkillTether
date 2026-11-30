"""Bounded discovery of Agent Skill package roots.

Discovery is deliberately conservative: it never descends through a directory
symlink, stops at the first SKILL.md in each branch, and reports when traversal
limits or filesystem errors prevent a complete inventory.
"""
from __future__ import annotations

import os
import stat
from dataclasses import dataclass
from pathlib import Path

from .analysis import normalize_package_root

MAX_DISCOVERY_DEPTH = 12
MAX_DISCOVERY_DIRECTORIES = 10_000
MAX_DISCOVERED_PACKAGES = 1_000


@dataclass(frozen=True, slots=True)
class DiscoveryIssue:
    code: str
    path: str
    message: str


@dataclass(frozen=True, slots=True)
class DiscoveryResult:
    packages: tuple[Path, ...]
    issues: tuple[DiscoveryIssue, ...]
    directories_scanned: int

    @property
    def complete(self) -> bool:
        """Whether every directory within the configured traversal boundary was inspected."""
        return not self.issues


def _identity(metadata: os.stat_result) -> tuple[int, int]:
    return metadata.st_dev, metadata.st_ino


def _same_identity(left: os.stat_result, right: os.stat_result) -> bool:
    # Some filesystems expose no stable inode number. In that case the no-follow
    # open still protects the final path component, but identity comparison is
    # necessarily weaker.
    if not left.st_ino or not right.st_ino:
        return left.st_dev == right.st_dev
    return _identity(left) == _identity(right)


def _relative_path(path: Path, root: Path) -> str:
    try:
        relative = path.relative_to(root).as_posix()
    except ValueError:
        return path.name
    return relative or "."


def _read_directory(
    path: Path,
    expected_identity: tuple[int, int],
    root: Path,
) -> tuple[bool, list[tuple[Path, tuple[int, int]]], list[DiscoveryIssue]]:
    """Read one directory without following its final-component symlink."""
    issues: list[DiscoveryIssue] = []
    children: list[tuple[Path, tuple[int, int]]] = []

    def classify_entries(iterator) -> bool:
        # Keep the scandir iterator and, on POSIX, its directory descriptor open
        # while querying DirEntry metadata. DirEntry methods from fd-backed
        # iterators require that descriptor to remain valid.
        entries = sorted(iterator, key=lambda item: item.name)
        if any(entry.name == "SKILL.md" for entry in entries):
            return True

        for entry in entries:
            child = path / entry.name
            try:
                if entry.is_junction():
                    # Windows junctions are reparse points, not symbolic links.
                    # Treat them as incomplete rather than descending into a
                    # directory that may escape the requested collection root.
                    issues.append(DiscoveryIssue(
                        "DISCOVERY_JUNCTION_DIRECTORY",
                        _relative_path(child, root),
                        "A directory junction was skipped; discovery never follows junctions.",
                    ))
                    continue

                if entry.is_symlink():
                    # Stat the link target only to distinguish a directory link;
                    # never enumerate or open the linked directory.
                    try:
                        is_directory_link = entry.is_dir(follow_symlinks=True)
                    except OSError:
                        issues.append(DiscoveryIssue(
                            "DISCOVERY_SYMLINK_UNRESOLVED",
                            _relative_path(child, root),
                            "A symbolic-link target could not be classified; discovery did not follow it.",
                        ))
                        continue
                    if is_directory_link:
                        issues.append(DiscoveryIssue(
                            "DISCOVERY_SYMLINK_DIRECTORY",
                            _relative_path(child, root),
                            "A symbolic-link directory was skipped; discovery never follows directory symlinks.",
                        ))
                    continue

                if entry.is_dir(follow_symlinks=False):
                    # Use the same path-based, no-follow metadata API as the
                    # Windows traversal fallback. DirEntry.stat() and lstat()
                    # can expose inconsistent file IDs on some Windows runners.
                    metadata = os.lstat(child)
                    if stat.S_ISLNK(metadata.st_mode) or not stat.S_ISDIR(metadata.st_mode):
                        issues.append(DiscoveryIssue(
                            "DISCOVERY_ENTRY_CHANGED",
                            _relative_path(child, root),
                            "A directory entry changed type during discovery.",
                        ))
                        continue
                    children.append((child, _identity(metadata)))
            except OSError:
                issues.append(DiscoveryIssue(
                    "DISCOVERY_ENTRY_UNREADABLE",
                    _relative_path(child, root),
                    "A directory entry could not be inspected safely.",
                ))
        return False

    if os.name != "nt" and hasattr(os, "O_NOFOLLOW") and hasattr(os, "O_DIRECTORY"):
        descriptor = os.open(
            path,
            os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW,
        )
        try:
            opened = os.fstat(descriptor)
            if not stat.S_ISDIR(opened.st_mode) or _identity(opened) != expected_identity:
                raise OSError("directory identity changed during discovery")
            with os.scandir(descriptor) as iterator:
                is_package = classify_entries(iterator)
        finally:
            os.close(descriptor)
        return is_package, children, issues

    before = os.lstat(path)
    if stat.S_ISLNK(before.st_mode) or not stat.S_ISDIR(before.st_mode):
        raise OSError("directory type changed during discovery")
    if _identity(before) != expected_identity:
        raise OSError("directory identity changed during discovery")
    with os.scandir(path) as iterator:
        is_package = classify_entries(iterator)
    after = os.lstat(path)
    if stat.S_ISLNK(after.st_mode) or not stat.S_ISDIR(after.st_mode):
        raise OSError("directory type changed during discovery")
    if not _same_identity(before, after):
        raise OSError("directory identity changed during discovery")
    return is_package, children, issues

def discover_skill_packages(
    root: str | Path,
    *,
    max_depth: int = MAX_DISCOVERY_DEPTH,
    max_directories: int = MAX_DISCOVERY_DIRECTORIES,
    max_packages: int = MAX_DISCOVERED_PACKAGES,
) -> DiscoveryResult:
    """Find nested packages in deterministic order within explicit resource limits.

    If root itself is a skill package, it is the only result. Otherwise a
    depth-first traversal searches for SKILL.md, stopping at each package root.
    Directory symlinks are never traversed. Any skipped or unreadable directory
    makes the result incomplete so callers can fail closed.
    """
    for name, value in (
        ("max_depth", max_depth),
        ("max_directories", max_directories),
        ("max_packages", max_packages),
    ):
        if isinstance(value, bool) or not isinstance(value, int) or value < 1:
            raise ValueError(f"{name} must be a positive integer")

    package_root = normalize_package_root(root)
    root_metadata = os.stat(package_root, follow_symlinks=False)
    pending: list[tuple[Path, int, tuple[int, int]]] = [
        (package_root, 0, _identity(root_metadata))
    ]
    packages: list[Path] = []
    issues: list[DiscoveryIssue] = []
    directories_scanned = 0

    while pending:
        current, depth, expected_identity = pending.pop()
        if directories_scanned >= max_directories:
            issues.append(DiscoveryIssue(
                "DISCOVERY_DIRECTORY_LIMIT",
                _relative_path(current, package_root),
                f"Discovery reached the {max_directories}-directory limit; remaining paths were not inspected.",
            ))
            break
        directories_scanned += 1

        try:
            is_package, children, directory_issues = _read_directory(
                current, expected_identity, package_root,
            )
        except OSError:
            issues.append(DiscoveryIssue(
                "DISCOVERY_DIRECTORY_UNREADABLE",
                _relative_path(current, package_root),
                "A directory could not be opened safely or changed during discovery.",
            ))
            continue

        issues.extend(directory_issues)
        if is_package:
            if len(packages) >= max_packages:
                issues.append(DiscoveryIssue(
                    "DISCOVERY_PACKAGE_LIMIT",
                    _relative_path(current, package_root),
                    f"Discovery reached the {max_packages}-package limit; additional packages were not inspected.",
                ))
                break
            packages.append(current)
            continue

        if depth >= max_depth and children:
            issues.append(DiscoveryIssue(
                "DISCOVERY_DEPTH_LIMIT",
                _relative_path(current, package_root),
                f"Discovery reached the maximum depth of {max_depth}; deeper directories were not inspected.",
            ))
            continue

        # Reverse push preserves ascending lexical traversal with a LIFO stack.
        pending.extend(
            (child, depth + 1, identity)
            for child, identity in reversed(children)
        )

    packages.sort(key=lambda item: _relative_path(item, package_root))
    issues.sort(key=lambda item: (item.path, item.code))
    return DiscoveryResult(
        packages=tuple(packages),
        issues=tuple(issues),
        directories_scanned=directories_scanned,
    )
