# Stream shell integration
#
# Add to your .zshrc or .bashrc:
#   source ~/stream/shell-integration.sh
#
# This provides global functions that detect the current stream from cwd
# and run tools with the correct per-stream configuration.

# Set this to your mkosi-kernel directory
: "${MKOSI_KERNEL_DIR:=$HOME/mkosi-kernel}"

# m - mkosi wrapper with stream context
#
# Usage:
#   m build -- -k          # build kernel
#   m qemu                 # boot VM
#   m ssh                  # SSH into running VM
#   m -f build -- -k       # force rebuild
m() {
    local stream_dir
    stream_dir="$(stream dir 2>/dev/null)" || {
        echo "Not in a stream directory." >&2
        return 1
    }
    mkosi -C "$MKOSI_KERNEL_DIR" --include="$stream_dir/mkosi.local.conf" "$@"
}

# ff - fast-fstests wrapper with stream context
#
# Usage:
#   ff -n 10 -g btrfs/auto          # run tests
#   ff -n 5 btrfs/001 btrfs/002     # run specific tests
#   ff compare                       # compare runs
#   ff record my-baseline            # record a run
ff() {
    local stream_dir config_path
    stream_dir="$(stream dir 2>/dev/null)" || {
        echo "Not in a stream directory." >&2
        return 1
    }
    config_path="$stream_dir/fast-fstests.toml"
    if [[ ! -f "$config_path" ]]; then
        echo "fast-fstests.toml not found in $stream_dir" >&2
        echo "Run 'stream regen' to regenerate configs." >&2
        return 1
    fi
    FAST_FSTESTS_CONFIG_PATH="$config_path" fast-fstests "$@"
}
