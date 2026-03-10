# stream

Stream manages parallel, isolated development environments for working on multiple things at once. Each stream bundles git worktrees of the source repos you care about with auto-generated [mkosi](https://github.com/systemd/mkosi) configuration, so you can independently build and test across streams without interference.

## The idea

You get a bug report, or have an idea, or need to test a patch. You create a stream:

```bash
stream new myfix -s kernel@v6.13 -s fstests
```

This creates `~/streams/myfix/` with git worktrees for the linux kernel (checked out at v6.13) and fstests, plus an `mkosi.local.conf` that tells mkosi where the sources and build artifacts for this stream live. You cd in, build, boot a VM, test — all isolated from your other work.

Meanwhile your other streams — the refactor you started last week, the performance investigation, the upstream patch review — sit untouched with their own worktrees, build caches, and configs.

## How it works

Stream does two things:

1. **Creates git worktrees** — one per source repo, bundled under `~/streams/<name>/`
2. **Generates `mkosi.local.conf`** — a per-stream mkosi config overlay with `BuildSources`, `BuildDirectory`, and `OutputDirectory` pointing to the stream

That's it. Stream stays out of the build path. Building, booting VMs, running tests — that's mkosi's job and your tools' job. Stream just sets up the context.

### What gets generated

```
~/streams/myfix/
├── kernel/           # git worktree of ~/linux at v6.13
├── fstests/          # git worktree of ~/fstests at HEAD
├── mkosi.local.conf  # generated — tells mkosi about this stream
├── mkosi.build/      # build artifacts (created on first build)
└── mkosi.output/     # output artifacts
```

The generated `mkosi.local.conf`:

```ini
[Output]
OutputDirectory=/home/user/streams/myfix/mkosi.output

[Build]
BuildDirectory=/home/user/streams/myfix/mkosi.build
BuildSources=
        /home/user/streams/myfix/kernel:kernel
        /home/user/streams/myfix/fstests:fstests
```

You pass this to mkosi with `--include=` and each stream builds independently.

### Sources

Sources use the format `name[=path][@refspec]`:

| Example | Meaning |
|---------|---------|
| `kernel` | alias lookup from config, HEAD |
| `kernel@v6.13` | alias lookup, checkout v6.13 |
| `kernel=~/linux` | explicit path, HEAD |
| `kernel=~/linux@v6.13` | explicit path, checkout v6.13 |

The **name** becomes the worktree directory name and the mkosi `BuildSources` mount name. This matters because mkosi-kernel build scripts check for specific names (`kernel/Makefile`, `fstests/Makefile`, etc.).

Aliases are defined in config so you don't have to type paths every time:

```toml
[sources]
kernel = "~/linux"
fstests = "~/fstests"
```

## Install

```bash
uv tool install -e ~/stream
```

This makes the `stream` command available globally.

## Setup

Create `~/.config/stream/config.toml`:

```toml
streams_dir = "~/streams"
mkosi_kernel_dir = "~/mkosi-kernel"

[sources]
kernel = "~/linux"
fstests = "~/fstests"
btrfs-progs = "~/btrfs-progs"
```

## Commands

```bash
stream new myfix -s kernel@v6.13 -s fstests   # create a stream
stream new myfix -s kernel -b my-branch        # create with new branch
stream new myfix -s kernel -i                  # interactive mode

stream list                # list all streams (most recently modified first)
stream status              # show current stream info
stream add btrfs-progs     # add a source to current stream
stream regen               # regenerate configs after manual changes
stream delete -y           # delete current stream
stream dir                 # print current stream directory path
```

All commands that target a stream accept `-n <name>` to specify one explicitly, otherwise they detect it from your working directory.

## Hooks

Hooks are the primary way to extend stream for your workflow. They let you generate per-stream config files, set up tooling, or run any custom logic when streams are created or destroyed.

### How they work

Stream looks for executables in `~/.config/stream/hooks/`. A hook is any file with a shebang and execute permission — bash, python, a compiled binary, whatever.

| Hook | When it runs | Arguments |
|------|-------------|-----------|
| `post-create` | After `stream new` and `stream regen` | `<stream_dir> <stream_name> <source1> [source2] ...` |
| `post-delete` | Before `stream delete` tears down worktrees | `<stream_dir> <stream_name>` |

If a hook doesn't exist, stream silently skips it. If it exits non-zero, stream prints a warning but continues.

### What you can do with hooks

The `post-create` hook knows the stream directory and which sources are present. This is where you wire up your tools.

**Generate config files for your tools:**

```bash
#!/bin/bash
STREAM_DIR="$1"; STREAM_NAME="$2"; shift 2; SOURCES=("$@")

for src in "${SOURCES[@]}"; do
    if [[ "$src" == "fstests" ]]; then
        cat > "$STREAM_DIR/my-test-runner.toml" << EOF
include = "$STREAM_DIR/mkosi.local.conf"
results_dir = "$STREAM_DIR/results"
EOF
    fi
done
```

**Set up direnv for per-stream environment:**

```bash
cat > "$STREAM_DIR/.envrc" << EOF
export STREAM_NAME="$STREAM_NAME"
export STREAM_DIR="$STREAM_DIR"
PATH_add .direnv/bin
EOF
direnv allow "$STREAM_DIR" 2>/dev/null || true
```

**Generate per-stream wrapper scripts:**

```bash
mkdir -p "$STREAM_DIR/.direnv/bin"
cat > "$STREAM_DIR/.direnv/bin/my-build" << SCRIPT
#!/bin/bash
exec my-build-tool --config "$STREAM_DIR/build.conf" "\$@"
SCRIPT
chmod +x "$STREAM_DIR/.direnv/bin/my-build"
```

**Conditionally configure based on sources:**

```python
#!/usr/bin/env python3
import sys
from pathlib import Path

stream_dir = Path(sys.argv[1])
stream_name = sys.argv[2]
sources = sys.argv[3:]

if "kernel" in sources:
    # set up kernel-specific tooling
    pass

if "fstests" in sources and "btrfs-progs" in sources:
    # set up integrated test environment
    pass
```

**Clean up on delete** (`post-delete` runs before worktrees are removed):

```bash
#!/bin/bash
STREAM_DIR="$1"; STREAM_NAME="$2"
rm -rf "/tmp/my-tool-cache/$STREAM_NAME"
```

### Shell functions

For tools that should work across all streams, add global shell functions to your `.zshrc` that detect the current stream at runtime:

```bash
my-tool() {
    local stream_dir
    stream_dir="$(stream dir 2>/dev/null)" || {
        echo "Not in a stream directory." >&2
        return 1
    }
    my-tool-bin --config "$stream_dir/my-tool.toml" "$@"
}
```

## How I use stream

This repo ships with a starting point for a btrfs kernel development workflow. These are meant to be customized — they show one way to use stream, not the only way.

### `hooks/post-create`

Generates `fast-fstests.toml` when a stream includes an fstests source. Symlink it:

```bash
ln -s ~/stream/hooks ~/.config/stream/hooks
```

### `shell-integration.sh`

Source it in your `.zshrc`:

```bash
source ~/stream/shell-integration.sh
```

Provides two functions:

- **`m`** — wraps mkosi with `-C ~/mkosi-kernel --include=<stream>/mkosi.local.conf`
- **`ff`** — wraps fast-fstests with the stream's generated config

Usage:

```bash
cd ~/streams/myfix
m -f build                    # build
m qemu                        # boot VM
m ssh -- -- dmesg              # run command in VM
ff -n 10 -g btrfs/auto        # run fstests across 10 VMs
```

Both detect the current stream from your working directory. Copy `shell-integration.sh` and add your own functions, or use it as-is.
