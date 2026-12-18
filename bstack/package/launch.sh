bstack_project=$1
bstack_script=$2
shift 2
bstack_runtime_error() {
    bstack_message="$1"
    bstack_repair="Install Python 3.11 or newer if needed. From the project root run python3.11 -B .bstack/package/scripts/bstack.py setup using your installed Python in place of python3.11."
    shift
    if [ "$bstack_script" = shared/github/pr_guard.py ] && [ "$#" = 3 ]; then
        case "$*" in
            "--host claude --relay"|"--host codex --relay") exit 0 ;;
        esac
    fi
    case "$*" in
        "hook --host claude "*|"--host claude"|"--host claude "*)
            bstack_message="$bstack_message The BStack PR guard may block Bash and MCP until Python works. Open a terminal outside Claude Code. $bstack_repair Restart Claude Code."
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
bstack_limited_guard() {
    [ "$bstack_script" = shared/github/pr_guard.py ] && [ "$#" = 2 ] && [ "$1" = --host ] || return 1
    case "$2" in claude|codex) ;; *) return 1 ;; esac
    name='[a-z0-9]+([_-][a-z0-9]+)*'
    read_tool='(get|read|search|list|find|fetch|describe|lookup|query-docs|resolve-library-id)'
    unrelated="mcp__(?!.*github)(${name}__|codex_apps__${name}_)${read_tool}([_-]${name})?"
    build='go +(test|build|vet|fmt|list)|cargo +(build|check|clippy|fmt|test)|(python3 +-m +)?pytest'
    scripts='(npm|pnpm|yarn|bun) +(run +)?(build|check|lint|test|typecheck)(:[A-Za-z0-9_-]+)*'
    argument='(?!--?(exec|toolexec|eval|ext-diff|textconv|output|script-shell|config|c)([ =]|$))[A-Za-z0-9_.:/@+-]+(=[0-9]+)?'
    local_task="(git +(status|diff|log|show)|$build|$scripts)( +$argument)*"
    rules='{
        "Bash": ["command", "pwd", "ls( +-[al]+)?", "git branch --show-current", "git rev-parse --show-toplevel",
                 "python3([.]11)? --version", "make( +(-j[0-9]*|[A-Za-z0-9_./][A-Za-z0-9_./:-]*))*", "'"$local_task"'"],
        "mcp__github__get_me": [],
        "mcp__github__list_pull_requests": [],
        "mcp__github__get_file_contents": [],
        "mcp__codex_apps__github_get_user_login": [],
        "mcp__codex_apps__github_get_pr": [],
        "mcp__github__pull_request_read": ["method", "get", "get_diff", "get_files", "get_reviews",
                                           "get_review_comments", "get_comments", "get_status"]
    }'
    for parser in python3 python3.10 python3.9 python3.8; do
        "$parser" -I -S -B -c 'import sys; sys.exit(sys.version_info < (3, 8))' </dev/null >/dev/null 2>&1 || continue
        decision=$("$parser" -I -S -B -c '
import json, re, sys
def unique(pairs):
    result = dict(pairs)
    if len(result) != len(pairs):
        sys.exit(1)
    return result

event = json.load(sys.stdin, object_pairs_hook=unique, parse_constant=lambda _: sys.exit(1))
if not isinstance(event, dict) or any(k in event for k in ("toolName", "toolArgs", "toolInput", "command")):
    sys.exit(1)
tool, args = event.get("tool_name"), event.get("tool_input")
if not isinstance(tool, str) or not isinstance(args, dict):
    sys.exit(1)
rule = json.loads(sys.argv[1]).get(tool)
if rule is None:
    allowed = not {"cmd", "command"}.intersection(args) and re.fullmatch(sys.argv[2], tool.lower())
else:
    allowed = not rule or (isinstance(args.get(rule[0]), str)
                           and any(re.fullmatch(pattern, args[rule[0]]) for pattern in rule[1:]))
if allowed:
    print("allow")
' "$rules" "$unrelated" 2>/dev/null) && [ "$decision" = allow ] || return 1
        printf '{}\n'
        exit 0
    done
    decision=$(NODE_OPTIONS= NODE_PATH= node -e '
const raw = require("node:fs").readFileSync(0, "utf8")
const event = JSON.parse(raw)
const compact = text => text.replace(/\s/g, "")
if (compact(JSON.stringify(event)) !== compact(raw)) process.exit(1)
if (["toolName", "toolArgs", "toolInput", "command"].some(k => k in event)) process.exit(1)
const {tool_name: tool, tool_input: args} = event
if (typeof tool !== "string" || !args || typeof args !== "object" || Array.isArray(args)) process.exit(1)
const matches = (pattern, value) => typeof value === "string" && new RegExp("^(?:" + pattern + ")$").test(value)
const rule = JSON.parse(process.argv[1])[tool]
const allowed = Array.isArray(rule)
    ? !rule.length || rule.slice(1).some(pattern => matches(pattern, args[rule[0]]))
    : !("cmd" in args || "command" in args) && matches(process.argv[2], tool.toLowerCase())
if (allowed) console.log("allow")
' "$rules" "$unrelated" 2>/dev/null) && [ "$decision" = allow ] || return 1
    printf '{}\n'
    exit 0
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
        bstack_limited_guard "$@"
        bstack_runtime_error 'BStack could not find a supported Python on PATH.' "$@"
    fi
fi
exec "$bstack_python" -B "$bstack_project/.bstack/package/$bstack_script" "$@"
