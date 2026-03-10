"""Entry point for stream CLI."""

import subprocess
import sys

import tyro

from .commands import (
    cmd_add,
    cmd_delete,
    cmd_dir,
    cmd_list,
    cmd_new,
    cmd_regen,
    cmd_status,
)
from .config import (
    AddCmd,
    CLI,
    DeleteCmd,
    DirCmd,
    ListCmd,
    NewCmd,
    RegenCmd,
    StatusCmd,
    load_config,
)


def main() -> None:
    """Main entry point."""
    try:
        config = load_config()
        cli = tyro.cli(CLI, prog="stream")  # pyright: ignore[reportAny]

        match cli.subcommand:
            case NewCmd() as cmd:
                cmd_new(config, cmd)
            case AddCmd() as cmd:
                cmd_add(config, cmd)
            case DeleteCmd() as cmd:
                cmd_delete(config, cmd)
            case StatusCmd() as cmd:
                cmd_status(config, cmd)
            case ListCmd():
                cmd_list(config)
            case RegenCmd() as cmd:
                cmd_regen(config, cmd)
            case DirCmd() as cmd:
                cmd_dir(config, cmd)
    except KeyboardInterrupt:
        sys.exit(130)
    except PermissionError as e:
        print(f"Permission denied: {e}", file=sys.stderr)
        sys.exit(1)
    except (OSError, subprocess.SubprocessError) as e:
        print(f"Error: {e}", file=sys.stderr)
        sys.exit(1)


if __name__ == "__main__":
    main()
