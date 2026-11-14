#!/usr/bin/env python3
"""Reset or freshly recreate the release worktree without discarding caches."""
from __future__ import annotations

import argparse
import fcntl
import hashlib
import json
import os
from pathlib import Path
import re
import stat
import subprocess
import sys
import tempfile

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent))
from release_safety import ReleaseSafetyError, require_output_path, require_source_checkout


class WorkspaceError(RuntimeError):
    pass


class MissingWorktreeMetadata(WorkspaceError):
    """An owned gitfile points to missing metadata in this repository only."""


def info(message: str) -> None:
    print(f"INFO: {message}", file=sys.stderr)


def git(repo: Path, *args: str) -> bytes:
    # Never let ambient repository selectors redirect a destructive operation.
    env = {key: value for key, value in os.environ.items()
           if key not in {"GIT_DIR", "GIT_WORK_TREE", "GIT_COMMON_DIR", "GIT_INDEX_FILE"}}
    result = subprocess.run(["git", "-C", str(repo), "-c", "color.ui=never", "-c", "core.hooksPath=/dev/null", *args],
                            env=env, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                            check=False, timeout=60)
    if result.returncode:
        raise WorkspaceError(result.stderr.decode("utf-8", "replace").strip())
    return result.stdout


def owned(path: Path, *, directory: bool) -> os.stat_result:
    entry = path.lstat()
    expected = stat.S_ISDIR if directory else stat.S_ISREG
    if not expected(entry.st_mode) or entry.st_uid != os.getuid() or entry.st_mode & 0o022:
        raise WorkspaceError(f"expected an owned, non-symlink {'directory' if directory else 'file'} "
                             f"without group/other write permission: {path}")
    if not directory and entry.st_nlink != 1:
        raise WorkspaceError(f"refusing multiply linked control file: {path}")
    return entry


def cache_path(repo: Path, cache: Path) -> Path:
    if not cache.is_absolute() or cache.is_symlink():
        raise WorkspaceError(f"cache root must be an absolute, non-symlink directory: {cache}")
    cache = cache.resolve()
    for variable in ("GIT_DIR", "GIT_WORK_TREE", "GIT_COMMON_DIR", "GIT_INDEX_FILE"):
        if os.environ.get(variable):
            raise WorkspaceError(f"unset {variable} before reusing a release checkout")
    if cache == Path("/tmp") or Path("/tmp") in cache.parents or cache == Path("/"):
        raise WorkspaceError(f"release workspace requires disk-backed cache storage: {cache}")
    checkout = cache / "checkout"
    source = repo.resolve()
    if source == checkout or source in checkout.parents or checkout in source.parents:
        raise WorkspaceError(f"release checkout must not overlap the source repository: {checkout}")
    try:
        require_source_checkout(repo)
        require_output_path(cache, external=True)
    except ReleaseSafetyError as error:
        raise WorkspaceError(str(error)) from error
    cache.mkdir(parents=True, exist_ok=True)
    owned(cache, directory=True)
    for name in ("target", "bazel"):
        path = (cache / name).resolve()
        if path == checkout or checkout in path.parents:
            raise WorkspaceError(f"compiler cache must not resolve inside the checkout: {cache / name}")
    return cache


def lock_path(repo: Path, cache: Path) -> Path:
    cache = cache_path(repo, cache)
    path = cache / ".checkout.lock"
    fd = os.open(path, os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW | os.O_CLOEXEC, 0o600)
    try:
        owned(path, directory=False)
    finally:
        os.close(fd)
    return path


def check_lock(repo: Path, cache: Path, fd: int | None = None) -> Path:
    path = lock_path(repo, cache)
    if fd is None:
        value = os.environ.get("RELEASE_WORKSPACE_LOCK_FD", "")
        if not value.isdecimal():
            raise WorkspaceError("release workspace requires the inherited checkout lock")
        fd = int(value)
    if fd < 3:
        raise WorkspaceError("invalid checkout lock descriptor")
    actual, expected = os.fstat(fd), path.stat()
    if (actual.st_dev, actual.st_ino) != (expected.st_dev, expected.st_ino):
        raise WorkspaceError("checkout lock descriptor does not match the cache root")
    try:
        # The calling shell retains the same open file description. Closing this
        # helper's copy does not unlock it; do NOT issue LOCK_UN here.
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError as error:
        raise WorkspaceError(f"another release operation holds {path}; checkout and caches left intact") from error
    return path.parent


def worktrees(repo: Path) -> dict[Path, dict[str, str]]:
    records: dict[Path, dict[str, str]] = {}
    for record in git(repo, "worktree", "list", "--porcelain", "-z").split(b"\0\0"):
        fields = {}
        for field in record.split(b"\0"):
            if field:
                name, _, value = os.fsdecode(field).partition(" ")
                fields[name] = value
        if "worktree" in fields:
            path = Path(fields["worktree"]).resolve()
            if path in records:
                raise WorkspaceError(f"multiple Git worktree registrations resolve to {path}")
            records[path] = fields
    return records


def read_git_path(path: Path, prefix: bytes = b"") -> Path:
    entry = owned(path, directory=False)
    if entry.st_size > 8192:
        raise WorkspaceError(f"oversized Git path file: {path}")
    value = path.read_bytes().removesuffix(b"\n")
    if not value.startswith(prefix):
        raise WorkspaceError(f"invalid Git path file: {path}")
    value = value[len(prefix):]
    if not value or b"\0" in value or b"\n" in value:
        raise WorkspaceError(f"invalid Git path file: {path}")
    return (path.parent / os.fsdecode(value)).resolve()


def write_git_path(path: Path, value: bytes) -> None:
    # Only validated, single-worktree path links are replaced. `git worktree
    # repair PATH` also repairs OTHER worktrees, even with an explicit PATH.
    fd, temporary = tempfile.mkstemp(prefix=".release-link.", dir=path.parent)
    try:
        with os.fdopen(fd, "wb") as stream:
            stream.write(value + b"\n")
        os.replace(temporary, path)
    finally:
        if os.path.exists(temporary):
            os.unlink(temporary)


def worktree_metadata(repo: Path, path: Path, *, repair: bool = False) -> Path:
    """Validate both Git path links; repair only provably same-repository links."""
    owned(path, directory=True)
    dotgit = path / ".git"
    if not os.path.lexists(dotgit):
        raise WorkspaceError(f"unmanaged release checkout has no Git file; left untouched: {path}")
    forward = read_git_path(dotgit, b"gitdir: ")
    common = Path(os.fsdecode(git(repo, "rev-parse", "--path-format=absolute",
                                 "--git-common-dir").rstrip(b"\n"))).resolve()
    owned(common, directory=True)
    registry = common / "worktrees"
    git_dir = forward
    if forward.parent != registry:
        # A relocated source repository can leave the gitfile pointing at its
        # old location. Require the surviving reverse link to prove identity;
        # an existing foreign repository or merely matching basename is NOT enough.
        git_dir = registry / forward.name
        if (forward.parent.name != "worktrees" or os.path.lexists(forward)
                or not os.path.lexists(git_dir)):
            raise WorkspaceError(f"release gitfile points outside this repository: {dotgit} -> {forward}")
        owned(registry, directory=True)
        owned(git_dir, directory=True)
        if read_git_path(git_dir / "gitdir") != dotgit:
            raise WorkspaceError(f"cannot establish relocated worktree identity: {path}")
    elif not os.path.lexists(git_dir):
        # Do not reset an orphan in place: its detached/attached state is lost.
        # The caller preserves the whole directory before creating a replacement.
        if os.path.lexists(registry):
            owned(registry, directory=True)
        raise MissingWorktreeMetadata(f"linked-worktree metadata is missing: {git_dir}")
    owned(registry, directory=True)
    owned(git_dir, directory=True)
    if read_git_path(git_dir / "commondir") != common:
        raise WorkspaceError(f"release worktree belongs to a different repository: {path}")
    for name, label in (("locked", "worktree lock"), ("index.lock", "index lock"), ("HEAD.lock", "HEAD lock")):
        if os.path.lexists(git_dir / name):
            raise WorkspaceError(f"Git {label} exists; refusing to reset {path}")
    owned(git_dir / "HEAD", directory=False)
    if os.path.lexists(git_dir / "index"):
        owned(git_dir / "index", directory=False)
    # Inspect the proven administrative directory, not the potentially stale
    # forward link. Never detach a branch or overwrite an in-progress operation.
    selectors = (f"--git-dir={git_dir}", f"--work-tree={path}")
    head = git(repo, *selectors, "rev-parse", "--symbolic-full-name", "HEAD").strip()
    if head != b"HEAD":
        raise WorkspaceError(f"release worktree is attached to {os.fsdecode(head)}; refusing to reset {path}")
    git(repo, *selectors, "rev-parse", "--verify", "HEAD^{commit}")
    for name in ("rebase-merge", "rebase-apply", "sequencer", "MERGE_HEAD", "CHERRY_PICK_HEAD", "REVERT_HEAD"):
        if os.path.lexists(git_dir / name):
            raise WorkspaceError(f"Git operation {name} exists; refusing to reset {path}")
    backlink = git_dir / "gitdir"
    previous = read_git_path(backlink) if os.path.lexists(backlink) else None
    if previous is not None and previous != dotgit:
        if previous.name != ".git" or os.path.lexists(previous.parent):
            raise WorkspaceError(f"release metadata still names another existing worktree: {previous}")
    if forward != git_dir or previous != dotgit:
        if not repair:
            raise WorkspaceError(f"release worktree path links need repair: {path}")
        # A record at path with a different backlink belongs to another admin
        # directory. Do not overwrite either registration to resolve ambiguity.
        if previous != dotgit and path in worktrees(repo):
            raise WorkspaceError(f"conflicting Git worktree registration for {path}")
        info(f"Repairing same-repository release worktree path links for {path}")
        if previous != dotgit:
            write_git_path(backlink, os.fsencode(dotgit))
        if forward != git_dir:
            write_git_path(dotgit, b"gitdir: " + os.fsencode(git_dir))
    return git_dir


def validate_worktree(repo: Path, path: Path, records: dict[Path, dict[str, str]]) -> None:
    owned(path, directory=True)
    record = records.get(path)
    if record is None:
        raise WorkspaceError(f"release worktree is not registered with this repository: {path}")
    if "locked" in record:
        raise WorkspaceError(f"release worktree is locked ({record['locked'] or 'no reason given'}): {path}")
    if "detached" not in record:
        raise WorkspaceError(f"release worktree is not detached ({record.get('branch', 'invalid HEAD')}): {path}")
    if "prunable" in record:
        raise WorkspaceError(f"release worktree has stale registration ({record['prunable']}): {path}")
    worktree_metadata(repo, path)
    if Path(os.fsdecode(git(path, "rev-parse", "--show-toplevel").rstrip(b"\n"))).resolve() != path:
        raise WorkspaceError(f"release worktree root does not match its registration: {path}")
    if any(line.startswith(b"160000 ") for line in git(path, "ls-files", "--stage", "-z").split(b"\0")):
        raise WorkspaceError(f"release workspace reuse does not support submodules: {path}")


def regular_input(root: Path, name: str) -> Path | None:
    relative = Path(name)
    if relative.is_absolute() or not relative.parts or any(part in {"..", ".git"} for part in relative.parts):
        raise WorkspaceError(f"invalid workspace input path: {name!r}")
    path = root
    for part in relative.parts:
        path = path / part
        if path.is_symlink():
            return None
    try:
        entry = path.lstat()
        return path if stat.S_ISREG(entry.st_mode) and entry.st_nlink == 1 else None
    except (FileNotFoundError, NotADirectoryError):
        return None


def digest(path: Path) -> str:
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def snapshot(cache: Path, checkout: Path) -> None:
    # Git enumerates build inputs, not ignored compiler outputs or Bazel's
    # external symlink trees. Source files added by the patches are included.
    names = set(git(checkout, "ls-files", "--cached", "--others", "--exclude-standard", "-z").split(b"\0"))
    files = {}
    for raw_name in sorted(names - {b""}):
        name = os.fsdecode(raw_name)
        path = regular_input(checkout, name)
        if path is not None:
            entry = path.stat()
            files[name] = [stat.S_IMODE(entry.st_mode), entry.st_size, entry.st_mtime_ns, digest(path)]
    # Keep this outside the checkout: reset/clean intentionally removes all
    # untracked and ignored inputs there. A failed run is safe to snapshot again.
    fd, temporary = tempfile.mkstemp(prefix=".checkout-mtimes.", dir=cache)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as stream:
            json.dump({"version": 1, "checkout": str(checkout), "files": files}, stream, sort_keys=True)
            stream.write("\n")
        os.replace(temporary, cache / ".checkout-mtimes.json")
    finally:
        if os.path.exists(temporary):
            os.unlink(temporary)


def restore(repo: Path, cache: Path, *, finish: bool) -> None:
    cache = check_lock(repo, cache)
    checkout = cache / "checkout"
    validate_worktree(repo, checkout, worktrees(repo))
    state = cache / ".checkout-mtimes.json"
    owned(state, directory=False)
    with state.open(encoding="utf-8") as stream:
        saved = json.load(stream)
    if saved.get("version") != 1 or saved.get("checkout") != str(checkout):
        raise WorkspaceError("workspace timestamp snapshot does not match the checkout")
    restored = 0
    for name, (mode, size, mtime, checksum) in saved["files"].items():
        path = regular_input(checkout, name)
        if path is None:
            continue
        entry = path.stat()
        # Restore only after proving both content and permissions unchanged.
        # Never mask a changed patch, version, schema or manually edited input.
        if (entry.st_mtime_ns != mtime and entry.st_size == size
                and stat.S_IMODE(entry.st_mode) == mode and digest(path) == checksum):
            os.utime(path, ns=(entry.st_atime_ns, mtime), follow_symlinks=False)
            restored += 1
    info(f"Preserved timestamps for {restored} unchanged release inputs")
    if finish:
        state.unlink()


def prepare(repo: Path, cache: Path, base_ref: str, *, fresh: bool = False) -> Path:
    cache = check_lock(repo, cache)
    checkout = cache / "checkout"
    commit = git(repo, "rev-parse", "--verify", "--end-of-options", base_ref + "^{commit}").decode("ascii").strip()
    records = worktrees(repo)
    if (checkout not in records and checkout.is_dir() and not checkout.is_symlink()
            and not any(checkout.iterdir())):
        owned(checkout, directory=True)
        # An empty directory is not a workspace. Make room for legacy adoption
        # rather than creating a second checkout when one is already available.
        checkout.rmdir()
    if os.path.lexists(checkout):
        try:
            worktree_metadata(repo, checkout, repair=True)
        except MissingWorktreeMetadata as error:
            if checkout in records:
                raise WorkspaceError(f"conflicting Git worktree registration for {checkout}") from error
            # A replaced/pruned .git directory can orphan the cache checkout.
            # Preserve all its contents (including the original gitfile), never
            # guess its former branch, and never touch target/ or bazel/.
            backup = Path(tempfile.mkdtemp(prefix="checkout.recovery.", dir=cache))
            saved = backup / "checkout"
            checkout.rename(saved)
            try:
                # Keep the old gitfile inert: Git may reuse its administrative
                # basename for the new worktree. Preserve it outside the saved
                # tree so it cannot accidentally select the new HEAD/index.
                (saved / ".git").rename(backup / "original.gitfile")
                info(f"{error}; original checkout and gitfile preserved under {backup}")
                info(f"Creating replacement detached release checkout {checkout} from {base_ref}")
                git(repo, "worktree", "add", "--detach", str(checkout), commit)
            except (WorkspaceError, OSError):
                if not os.path.lexists(checkout):
                    if (backup / "original.gitfile").exists():
                        (backup / "original.gitfile").rename(saved / ".git")
                    saved.rename(checkout)
                    backup.rmdir()
                    info(f"Replacement failed; original checkout restored at {checkout}")
                raise
        validate_worktree(repo, checkout, worktrees(repo))
        if fresh:
            info(f"Deleting release checkout before fresh reconciliation: {checkout}")
            git(repo, "worktree", "remove", "--force", str(checkout))
            info(f"Creating fresh detached release checkout {checkout} from {base_ref}")
            git(repo, "worktree", "add", "--detach", str(checkout), commit)
            validate_worktree(repo, checkout, worktrees(repo))
        else:
            info(f"Reusing fixed release checkout {checkout}")
    else:
        # Remove only this missing checkout's registration, never globally prune
        # other worktrees and never override a worktree lock.
        if checkout in records:
            record = records[checkout]
            if "detached" not in record or "locked" in record:
                raise WorkspaceError(f"refusing stale non-release registration: {checkout}")
            git(repo, "worktree", "remove", "--force", str(checkout))
        candidates = []
        if not fresh:
            for path in records:
                if path.parent != cache or not re.fullmatch(r"checkout\.[A-Za-z0-9]{6}", path.name):
                    continue
                try:
                    validate_worktree(repo, path, records)
                except (WorkspaceError, OSError) as error:
                    info(f"Not adopting {path}: {error}")
                    continue
                candidates.append(path)
        if candidates:
            newest = max(candidates, key=lambda path: (path.stat().st_mtime_ns, path.name))
            info(f"Moving newest legacy release checkout {newest} to {checkout}")
            git(repo, "worktree", "move", str(newest), str(checkout))
        else:
            if fresh:
                info(f"No existing fixed checkout to delete; creating {checkout} from {base_ref}")
            info(f"Creating fixed detached release checkout {checkout} from {base_ref}")
            git(repo, "worktree", "add", "--detach", str(checkout), commit)
    validate_worktree(repo, checkout, worktrees(repo))
    snapshot(cache, checkout)
    info(f"Resetting release checkout to {commit} and removing stale checkout-local files")
    git(checkout, "reset", "--hard", commit)
    # Two -f flags also remove nested untracked repositories in this explicitly
    # disposable linked worktree. Git does not follow the Bazel output symlinks.
    # Cargo target/ and Bazel caches are siblings, never beneath this path.
    git(checkout, "clean", "-ffdx")
    return checkout


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("operation", choices=("lock-path", "lock", "prepare", "restore"))
    parser.add_argument("--repo-root", required=True, type=Path)
    parser.add_argument("--cache-root", required=True, type=Path)
    parser.add_argument("--fd", type=int)
    parser.add_argument("--base-ref")
    parser.add_argument(
        "--fresh",
        action="store_true",
        help="Delete and recreate the validated fixed checkout before preparing it.",
    )
    parser.add_argument("--finish", action="store_true")
    args = parser.parse_args()
    try:
        if args.operation == "lock-path":
            print(lock_path(args.repo_root, args.cache_root))
        elif args.operation == "lock":
            check_lock(args.repo_root, args.cache_root, args.fd)
        elif args.operation == "prepare":
            if not args.base_ref:
                parser.error("prepare requires --base-ref")
            print(prepare(args.repo_root, args.cache_root, args.base_ref, fresh=args.fresh))
        else:
            restore(args.repo_root, args.cache_root, finish=args.finish)
    except (WorkspaceError, OSError, ValueError, KeyError, TypeError) as error:
        print(f"ERROR: release workspace: {error}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
