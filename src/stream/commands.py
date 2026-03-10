"""Command implementations for stream CLI."""

import os
import shutil
import subprocess
import sys
from datetime import datetime
from pathlib import Path

from .config import (
    AddCmd,
    Config,
    DeleteCmd,
    DirCmd,
    NewCmd,
    RegenCmd,
    SourceSpec,
    StatusCmd,
    get_source_dir,
    get_stream_dir,
)
from .templates import generate_mkosi_local_conf


# =============================================================================
# Helpers
# =============================================================================


def get_current_stream(config: Config) -> str | None:
    """Detect current stream from cwd."""
    cwd = Path.cwd()
    try:
        rel = cwd.relative_to(config.streams_dir)
        return rel.parts[0] if rel.parts else None
    except ValueError:
        return None



def list_sources_in_stream(config: Config, stream_name: str) -> list[str]:
    """List source directories present in a stream."""
    stream_dir = get_stream_dir(config, stream_name)
    sources: list[str] = []
    if not stream_dir.exists():
        return sources
    for entry in sorted(stream_dir.iterdir()):
        # A source directory is a git worktree (has .git file or directory)
        if entry.is_dir() and (entry / ".git").exists():
            sources.append(entry.name)
    return sources


def run_hook(config: Config, hook_name: str, args: list[str]) -> None:
    """Run a hook executable if it exists.

    Prints a warning on non-zero exit, does not abort.
    """
    hook = config.hooks_dir / hook_name
    if not hook.exists():
        return
    if not os.access(hook, os.X_OK):
        print(f"Warning: hook '{hook}' is not executable, skipping", file=sys.stderr)
        return

    result = subprocess.run([str(hook), *args])
    if result.returncode != 0:
        print(
            f"Warning: hook '{hook_name}' exited with code {result.returncode}",
            file=sys.stderr,
        )


def regenerate_configs(config: Config, stream_name: str) -> None:
    """Regenerate mkosi.local.conf and run post-create hook for a stream."""
    stream_dir = get_stream_dir(config, stream_name)
    sources = list_sources_in_stream(config, stream_name)

    if not sources:
        print(f"No sources found in stream '{stream_name}'", file=sys.stderr)
        sys.exit(1)

    # Create mkosi.build directory
    build_dir = stream_dir / "mkosi.build"
    if not build_dir.exists():
        build_dir.mkdir(parents=True)

    # Generate mkosi.local.conf
    mkosi_conf = stream_dir / "mkosi.local.conf"
    _ = mkosi_conf.write_text(generate_mkosi_local_conf(stream_dir, sources, stream_name))
    print(f"Generated: {mkosi_conf}")

    # Run post-create hook
    run_hook(config, "post-create", [str(stream_dir), stream_name, *sources])


# =============================================================================
# Worktree Operations
# =============================================================================


def create_worktree(
    repo: Path,
    worktree_dir: Path,
    branch: str | None,
    refspec: str | None = None,
) -> bool:
    """Create a git worktree.

    Args:
        repo: Path to the source git repository
        worktree_dir: Where to create the worktree
        branch: Branch name (creates new branch if specified)
        refspec: Git ref to base on (tag, branch, commit SHA)

    Returns:
        True if successful, False otherwise
    """
    if not repo.exists():
        print(f"Repository not found: {repo}", file=sys.stderr)
        return False

    if worktree_dir.exists():
        print(f"Worktree already exists: {worktree_dir}")
        return True

    cmd = ["git", "-C", str(repo), "worktree", "add"]

    if branch:
        cmd.extend(["-b", branch, str(worktree_dir)])
        if refspec:
            cmd.append(refspec)
    else:
        if refspec:
            cmd.extend([str(worktree_dir), refspec])
        else:
            cmd.extend(["--detach", str(worktree_dir)])

    print(f"Creating worktree: {worktree_dir}")
    result = subprocess.run(cmd, capture_output=True, text=True)

    if result.returncode != 0:
        print(f"Failed to create worktree: {result.stderr}", file=sys.stderr)
        return False

    print(f"Created: {worktree_dir}")
    return True


def remove_worktree(repo: Path, worktree_dir: Path, force: bool = False) -> bool:
    """Remove a git worktree.

    Returns True if successful or worktree doesn't exist.
    """
    if not worktree_dir.exists():
        return True

    cmd = ["git", "-C", str(repo), "worktree", "remove"]
    if force:
        cmd.append("--force")
    cmd.append(str(worktree_dir))

    result = subprocess.run(cmd, capture_output=True, text=True)

    if result.returncode != 0:
        print(f"Failed to remove worktree: {result.stderr}", file=sys.stderr)
        return False

    print(f"Removed worktree: {worktree_dir}")
    return True


def find_worktree_repo(worktree_dir: Path) -> Path | None:
    """Find the main repository for a worktree by reading its .git file."""
    git_path = worktree_dir / ".git"
    if not git_path.exists():
        return None

    if git_path.is_dir():
        # It's a regular repo, not a worktree
        return worktree_dir

    # .git is a file containing "gitdir: /path/to/.git/worktrees/<name>"
    content = git_path.read_text().strip()
    if not content.startswith("gitdir:"):
        return None

    gitdir = Path(content.split(":", 1)[1].strip())
    # Walk up from .git/worktrees/<name> to .git, then parent is the repo
    # gitdir is like /path/to/repo/.git/worktrees/<worktree-name>
    if "worktrees" in gitdir.parts:
        idx = gitdir.parts.index("worktrees")
        repo_git_dir = Path(*gitdir.parts[:idx])
        return repo_git_dir.parent

    return None


# =============================================================================
# Interactive Mode
# =============================================================================


def get_git_refs(repo_path: Path) -> list[str]:
    """Get all branches and tags from a git repository."""
    result = subprocess.run(
        [
            "git",
            "-C",
            str(repo_path),
            "for-each-ref",
            "refs/heads",
            "refs/tags",
            "refs/remotes/origin",
            "--sort=-creatordate",
            "--format=%(refname:short)",
        ],
        capture_output=True,
        text=True,
    )
    if result.returncode != 0:
        return []
    return [ref.strip() for ref in result.stdout.strip().split("\n") if ref.strip()]


def run_interactive_setup(
    config: Config,
) -> tuple[list[SourceSpec], str | None]:
    """Interactive source and branch selection.

    Returns:
        Tuple of (source_specs, branch_name)
    """
    try:
        from simple_term_menu import TerminalMenu  # pyright: ignore[reportMissingImports,reportUnknownVariableType]
        from iterfzf import iterfzf  # pyright: ignore[reportMissingImports,reportUnknownVariableType]
    except ImportError:
        print(
            "Interactive mode requires optional dependencies.",
            file=sys.stderr,
        )
        print("Install them: pip install 'stream[interactive]'", file=sys.stderr)
        sys.exit(1)

    if not config.sources:
        print("No source aliases configured. Add [sources] to config.toml.", file=sys.stderr)
        sys.exit(1)

    source_names = list(config.sources.keys())
    print("Stream Setup")
    print("=" * 40)

    # Step 1: Multi-select sources
    menu = TerminalMenu(  # pyright: ignore[reportUnknownVariableType]
        source_names,
        title="Select sources (Space to toggle, Enter to confirm):",
        multi_select=True,
        show_multi_select_hint=True,
        preselected_entries=[0],
    )
    selected_indices: tuple[int, ...] = menu.show()  # pyright: ignore[reportUnknownMemberType,reportUnknownVariableType]

    if not selected_indices:
        selected_indices = (0,)
    if isinstance(selected_indices, int):
        selected_indices = (selected_indices,)

    # Step 2: For each selected source, fuzzy-select refspec
    specs: list[SourceSpec] = []
    for idx in selected_indices:  # pyright: ignore[reportUnknownVariableType]
        source = source_names[idx]
        repo = config.sources[source]

        print(f"\nSelect {source} refspec (or press Esc for HEAD):")
        refs = get_git_refs(repo)

        refspec: str | None = None
        if refs:
            refs_with_head = ["HEAD (detached)"] + refs
            selected: str | None = iterfzf(refs_with_head, prompt=f"{source}> ")  # pyright: ignore[reportUnknownVariableType]
            if selected and selected != "HEAD (detached)":
                refspec = selected  # pyright: ignore[reportUnknownVariableType]

        specs.append(SourceSpec(name=source, repo_path=repo, refspec=refspec))  # pyright: ignore[reportUnknownArgumentType]

    # Step 3: Optionally create a new branch
    branch = input("\nCreate new branch for all worktrees (empty for none): ").strip() or None

    return specs, branch


# =============================================================================
# Time Formatting
# =============================================================================


def format_relative_time(dt: datetime) -> str:
    """Format datetime as relative time (e.g., '2 days ago')."""
    now = datetime.now()
    delta = now - dt

    if delta.days == 0:
        if delta.seconds < 60:
            return "just now"
        elif delta.seconds < 3600:
            mins = delta.seconds // 60
            return f"{mins}m ago"
        else:
            hours = delta.seconds // 3600
            return f"{hours}h ago"
    elif delta.days == 1:
        return "yesterday"
    elif delta.days < 7:
        return f"{delta.days}d ago"
    elif delta.days < 30:
        weeks = delta.days // 7
        return f"{weeks}w ago"
    else:
        return dt.strftime("%Y-%m-%d")


# =============================================================================
# Commands
# =============================================================================


def cmd_new(config: Config, cmd: NewCmd) -> None:
    """Create a new stream with git worktrees."""
    branch = cmd.branch

    if cmd.interactive:
        specs, branch = run_interactive_setup(config)
    else:
        if not cmd.source:
            print("No sources specified. Use --source to add sources.", file=sys.stderr)
            print("Examples:", file=sys.stderr)
            print("  stream new myfix --source kernel", file=sys.stderr)
            print("  stream new myfix --source kernel@v6.13 --source fstests", file=sys.stderr)
            print("  stream new myfix --source mykernel=~/linux@v6.13", file=sys.stderr)
            sys.exit(1)

        specs = [SourceSpec.parse(s, config.sources) for s in cmd.source]

    stream_dir = get_stream_dir(config, cmd.name)

    if stream_dir.exists():
        print(f"Stream already exists: {stream_dir}", file=sys.stderr)
        sys.exit(1)

    # Create stream directory
    stream_dir.mkdir(parents=True)
    print(f"Created stream: {stream_dir}")

    # Create worktrees
    for spec in specs:
        worktree_dir = stream_dir / spec.name
        if not create_worktree(spec.repo_path, worktree_dir, branch, spec.refspec):
            print(f"Warning: Failed to create {spec.name} worktree", file=sys.stderr)

    # Generate config files and run hooks
    regenerate_configs(config, cmd.name)


def cmd_add(config: Config, cmd: AddCmd) -> None:
    """Add a source to a stream."""
    spec = SourceSpec.parse(cmd.source, config.sources)

    worktree_dir = get_source_dir(config, cmd.name, spec.name)
    if not create_worktree(spec.repo_path, worktree_dir, cmd.branch, spec.refspec):
        sys.exit(1)

    # Regenerate configs and run hooks
    regenerate_configs(config, cmd.name)


def cmd_delete(config: Config, cmd: DeleteCmd) -> None:
    """Delete a stream and its git worktrees."""
    stream_dir = get_stream_dir(config, cmd.name)

    if not stream_dir.exists():
        print(f"Stream not found: {cmd.name}", file=sys.stderr)
        sys.exit(1)

    sources = list_sources_in_stream(config, cmd.name)

    # Confirmation prompt
    if not cmd.yes:
        print(f"This will delete stream '{cmd.name}' with sources: {', '.join(sources) or '(none)'}")
        response = input("Are you sure? [y/N] ").strip().lower()
        if response != "y":
            print("Aborted")
            return

    # Run post-delete hook before teardown
    run_hook(config, "post-delete", [str(stream_dir), cmd.name])

    # Remove worktrees
    all_removed = True
    for source in sources:
        worktree_dir = get_source_dir(config, cmd.name, source)
        repo = find_worktree_repo(worktree_dir)
        if repo is None:
            print(f"Warning: could not find repo for {source}, removing directory", file=sys.stderr)
            continue
        if not remove_worktree(repo, worktree_dir, cmd.force):
            all_removed = False

    if not all_removed and not cmd.force:
        print(
            "Some worktrees could not be removed. Use --force to force delete.",
            file=sys.stderr,
        )
        sys.exit(1)

    # Remove stream directory
    try:
        shutil.rmtree(stream_dir)
    except PermissionError:
        print(
            f"Permission denied removing {stream_dir}.",
            file=sys.stderr,
        )
        print(f"mkosi builds may contain root-owned files. Try:", file=sys.stderr)
        print(f"  sudo rm -rf {stream_dir}", file=sys.stderr)
        sys.exit(1)
    print(f"Deleted stream: {cmd.name}")


def cmd_status(config: Config, cmd: StatusCmd) -> None:
    """Show status of a stream."""
    stream_dir = get_stream_dir(config, cmd.name)
    if not stream_dir.exists():
        print(f"Stream not found: {cmd.name}", file=sys.stderr)
        sys.exit(1)

    print(f"Stream: {cmd.name}")
    print(f"Directory: {stream_dir}")
    print()

    sources = list_sources_in_stream(config, cmd.name)
    if sources:
        print("Sources:")
        for source in sources:
            source_dir = get_source_dir(config, cmd.name, source)
            result = subprocess.run(
                ["git", "-C", str(source_dir), "describe", "--always", "--dirty"],
                capture_output=True,
                text=True,
            )
            ref = result.stdout.strip() if result.returncode == 0 else "unknown"

            # Also get branch name
            branch_result = subprocess.run(
                ["git", "-C", str(source_dir), "branch", "--show-current"],
                capture_output=True,
                text=True,
            )
            branch = branch_result.stdout.strip()
            if branch:
                print(f"  {source}: {branch} ({ref})")
            else:
                print(f"  {source}: {ref} (detached)")
    else:
        print("No sources found")

    print()
    mkosi_conf = stream_dir / "mkosi.local.conf"
    status = "present" if mkosi_conf.exists() else "missing"
    print(f"mkosi.local.conf: {status}")


def cmd_list(config: Config) -> None:
    """List all streams."""
    if not config.streams_dir.exists():
        print(f"Streams directory not found: {config.streams_dir}")
        return

    streams = sorted(
        (d for d in config.streams_dir.iterdir() if d.is_dir()),
        key=lambda d: d.stat().st_mtime,
        reverse=True,
    )

    if not streams:
        print("No streams found")
        return

    current = get_current_stream(config)

    for stream_dir in streams:
        name = stream_dir.name
        sources = list_sources_in_stream(config, name)
        sources_str = ", ".join(sources) if sources else "(empty)"
        marker = "*" if name == current else " "
        mtime = datetime.fromtimestamp(stream_dir.stat().st_mtime)
        time_str = format_relative_time(mtime)
        print(f"{marker} {name}: {sources_str} ({time_str})")


def cmd_regen(config: Config, cmd: RegenCmd) -> None:
    """Regenerate config files for a stream."""
    regenerate_configs(config, cmd.name)


def cmd_dir(config: Config, cmd: DirCmd) -> None:
    """Print the stream directory path."""
    stream_dir = get_stream_dir(config, cmd.name)
    if not stream_dir.exists():
        print(f"Stream not found: {cmd.name}", file=sys.stderr)
        sys.exit(1)
    print(stream_dir)
