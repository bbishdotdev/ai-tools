bstack_project=$1
bstack_script=$2
shift 2
bstack_runtime_error() {
    bstack_message="$1"
    bstack_repair="Install Python 3.11 or newer if needed. From the project root run python3.11 -B .bstack/package/scripts/bstack.py setup using your installed Python in place of python3.11."
    shift
    case "$*" in
        "hook --host claude "*|"--host claude"|"--host claude "*)
            bstack_message="$bstack_message The BStack PR guard blocks Bash and MCP until Python works. Open a terminal outside Claude Code. $bstack_repair Restart Claude Code."
            if [ "$*" = "hook --host claude --project $bstack_project" ]; then
                printf '{"systemMessage":"%s"}\n' "$bstack_message"
                exit 0
            fi
            ;;
        "hook --host "*|"--host "*)
            bstack_message="$bstack_message The BStack PR guard cannot check tool calls until Python works. Open a terminal outside the agent. $bstack_repair Restart the agent."
            ;;
        *) bstack_message="$bstack_message $bstack_repair" ;;
    esac
    printf '%s\n' "$bstack_message" >&2
    exit 2
}
bstack_check='import sys,tomllib; sys.exit(0 if sys.version_info >= (3,11) else 1)'
if [ -e "$bstack_project/.bstack/python.path" ] || [ -L "$bstack_project/.bstack/python.path" ]; then
    if [ -L "$bstack_project/.bstack/python.path" ] || [ ! -f "$bstack_project/.bstack/python.path" ]; then
        bstack_runtime_error 'BStack requires a regular file at .bstack/python.path. Move the invalid file aside.' "$@"
    fi
    bstack_python=$(cat "$bstack_project/.bstack/python.path")
    case "$bstack_python" in
        /*) ;;
        *) bstack_runtime_error 'BStack Python selection must be one absolute path.' "$@" ;;
    esac
    case "$bstack_python" in
        *'
'*|*"$(printf '\r')"*) bstack_runtime_error 'BStack Python selection must be one absolute path.' "$@" ;;
    esac
    if ! "$bstack_python" -B -c "$bstack_check" </dev/null >/dev/null 2>&1; then
        bstack_runtime_error 'BStack saved Python runtime cannot start.' "$@"
    fi
else
    bstack_python=
    for bstack_candidate in python3 python3.14 python3.13 python3.12 python3.11 python; do
        if "$bstack_candidate" -B -c "$bstack_check" </dev/null >/dev/null 2>&1; then
            bstack_python=$bstack_candidate
            break
        fi
    done
    if [ -z "$bstack_python" ]; then
        bstack_runtime_error 'BStack could not find a supported Python on PATH.' "$@"
    fi
fi
exec "$bstack_python" -B "$bstack_project/.bstack/package/$bstack_script" "$@"
