bstack_project=$1
bstack_script=$2
shift 2
bstack_check='import sys,tomllib; sys.exit(0 if sys.version_info >= (3,11) else 1)'
if [ -e "$bstack_project/.bstack/python.path" ] || [ -L "$bstack_project/.bstack/python.path" ]; then
    if [ -L "$bstack_project/.bstack/python.path" ] || [ ! -f "$bstack_project/.bstack/python.path" ]; then
        printf '%s\n' 'BStack Python selection must be a regular file. Run bstack-setup to repair it.' >&2
        exit 2
    fi
    bstack_python=$(cat "$bstack_project/.bstack/python.path")
    case "$bstack_python" in
        /*) ;;
        *) printf '%s\n' 'BStack Python selection must be one absolute path. Run bstack-setup to repair it.' >&2; exit 2 ;;
    esac
    case "$bstack_python" in
        *'
'*|*"$(printf '\r')"*) printf '%s\n' 'BStack Python selection must be one absolute path. Run bstack-setup to repair it.' >&2; exit 2 ;;
    esac
    if ! "$bstack_python" -B -c "$bstack_check" </dev/null >/dev/null 2>&1; then
        printf '%s\n' 'BStack saved Python runtime cannot start. Run bstack-setup with Python 3.11 or newer to repair it.' >&2
        exit 2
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
        printf '%s\n' 'BStack needs Python 3.11 or newer on PATH, or a local selection through bstack-setup.' >&2
        exit 2
    fi
fi
exec "$bstack_python" -B "$bstack_project/.bstack/package/$bstack_script" "$@"
