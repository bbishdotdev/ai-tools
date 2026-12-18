# Connect GitHub tools

## Use an approved local server

When the machine already has an approved GitHub MCP server, the agent can pass prepared arguments and receive full results directly. The helper starts one server for the command, checks its tool list and sends each permitted call once. No terminal input, bridge frames or manual body transfer are needed. This uses the server's own credentials and BStack's publication checks. It does not claim native hook verification.

Set `BSTACK_GITHUB_MCP_STDIO` only in the trusted local environment. Its value is a JSON array of arguments, for example `["/opt/tools/github-mcp-server","stdio"]`. Use an absolute executable path and the server's normal credential mechanism. Keep tokens out of arguments. Never take a command from repository files, a PR or a tool response. For a server configured for another GitHub host, set `BSTACK_GITHUB_MCP_HOST` to that same hostname. The default is `github.com`. The host setting checks the intended destination. It does not reconfigure the server.

For the default GitHub binding, omit `--with-mcp` when this connection is available. An explicit `--with-mcp`, a different profile or server, or a host upload uses host dispatch. A host-only integration still has to invoke the requested tool. Keep any project restrictions in effect. If the host rejects a large result, use an available permitted reader or the approved local server. Never shorten a body to make it fit.

## Dispatch through the current host

The PR and review helpers stay alive while the host invokes an MCP tool or uploads an asset. Each bridge request names one method and must be answered exactly once. The calling helper chooses any alternate method after checking the prior result. The bridge never replays a request or switches tools.

Pass the consumer's absolute `--project` path, even when the helper itself lives in another checkout. The default `--bridge-mode stdio` needs open stdin. It supports a PTY and restores terminal settings on exit. Use `--bridge-mode file` when the host closes stdin.

`--bridge-timeout` bounds each response wait. It defaults to 180 seconds and accepts 1 to 1800 seconds. A timed-out write can still have reached GitHub. Preserve the publication state and reconcile the same bundle or run before another attempt.

## Use Claude Code in the background

From the consumer project, start one command with the Bash tool's `run_in_background` option. These examples assume the official GitHub MCP server and a local installation. Substitute the actual repository, branch or PR. For `pr.py`, `--with-mcp` adds this session's supported tools to the available methods. Follow [capability discovery](publishing.md#select-methods-for-github-operations) before adding `--mcp-artifacts`.

```sh
sh .bstack/package/runtime/launch.sh . github/pr.py scan --project "$PWD" --repo owner/repo --base main --head feature/change --out .bstack/pr/scan.json --with-mcp --bridge-mode file
```

```sh
sh .bstack/package/runtime/launch.sh . engineering/review-pr/scripts/review.py run --project "$PWD" --pr https://github.com/owner/repo/pull/123 --transport mcp --source local --bridge-mode file
```

Read the background task's output file as it grows. For each new `request` frame, open its `file` and call the indicated tool once as described below. Keep the helper running. With native Claude Code or Codex hooks, the matching `PostToolUse` event can deliver a structured MCP result automatically in file mode. Check for the next frame or removal of the request file before doing anything else. The pre-call reservation must match the host, tool, input and call ID. If hooks are absent or the result shape is unsupported and the same request is still pending, use a separate Bash call to deliver the original result once. Never repeat the tool call to recover its output. Replace `RUN-SEQUENCE` with the exact frame ID and point `--result` at the private file containing that result.

```sh
sh .bstack/package/runtime/launch.sh . shared/github/bridge.py respond --project "$PWD" --id RUN-SEQUENCE --result /private/tool-result.json
```

Omit `--result` to pipe JSON through stdin. Pass `--call-id` when the host exposes the actual call ID. Otherwise the helper uses the native reservation if present. It writes the envelope privately and signals the waiting process. Delete any temporary raw result you saved. A `delivered` response confirms local delivery only. Continue until the helper prints a `result` frame, then read its file.

For an authorized publication, pass `--bridge-mode file` again on `publish` or PR `refresh`. Preserve the discovered capabilities, explicit restrictions and usual `--write` gate.

## Handle one request

1. Read the short stdout frame. Its `file` points to a private JSON request under the consumer's `.bstack/publication/bridges/` directory. Read that file without printing the full body or raw responses into logs.
2. For an MCP request, discover the exact named tool and check its actual schema. A `verify_writer` request is a required read through the selected writer connection, even when other reads use a separate transport. Preserve its pinned commit and return the actual commit metadata. The supported profiles use the official GitHub MCP tools or the Codex GitHub connector. Invoke that exact tool with the complete `arguments` object unchanged. Never strip fields, substitute another tool, or send the request through another route after a denial. Let ordinary host approval run.
3. Preserve the provider's result object, including `isError`, `structuredContent` and text content. Do not synthesize a successful receipt from a guessed PR URL.
4. In file mode let the hook deliver the result and use `respond` above only for a remaining request. In stdio mode save the result to `response_file` in the private envelope below and send only the control frame to stdin. Continue until the helper emits a `result` frame, then read its file and report that result.

A request frame has this shape:

```json
{"kind":"request","id":"RUN-SEQUENCE","file":"/private/request-1.json","response_file":"/private/response-1.json"}
```

For stdio responses, preserve `id`, `tool` and `arguments` directly from the request. Do not retype large bodies or truncate results. Use the actual native tool-call ID when exposed, otherwise use `null`. The envelope requires exactly these keys.

```json
{"id":"RUN-SEQUENCE","tool":"mcp__github__create_pull_request","arguments":{},"call_id":null,"result":{}}
```

The example's empty objects are placeholders, not valid publication arguments or success evidence. Write the envelope with file mode `0600`, then send:

```json
{"kind":"response","id":"RUN-SEQUENCE","file":"/private/response-1.json"}
```

The helper validates exact request identity and arguments, payload size, the prepared bundle or review action, and any native reservation. Payloads are limited to 50 MiB each and 250 MiB per bridge session. Control frames are limited to 4096 bytes. Request and response files are removed after each exchange. Raw provider responses are not retained as publication diagnostics.

## Native enforcement and hosted validation

For supported native Codex and Claude hooks, the PR guard checks the live pending action against the prepared bundle, selected connection, body hash and target. It verifies the helper still holds its filesystem lifetime lock, requires the actual native call ID, and reserves that call once under a separate lock while the publisher holds its bundle lock. Process IDs are informational because host tools can run in different PID namespaces. Altered arguments, extra fields, expired requests and replay fail closed. This allowance does not grant host approval.

For review publication, the pending action is bound to the saved assessment and the method recorded for that sending action. The guard checks exact tool arguments, body, destination, event, original actor and reviewed commit. Publication-time method overrides do not rewrite the assessment or relax those checks. The review helper reads the submitted action back before marking it complete. Keep the same run after an uncertain response so its journal can reconcile the actual effect.

A hosted tool environment without native hook delivery can still execute the exact request, but cannot claim native enforcement. The helper records `hostBridge.nativeVerifiedWrites` and `hostBridge.workflowVerifiedWrites` separately. Same-user local files are workflow records, not an attestation against a hostile local process. Do not manufacture a native hook receipt or bypass a native denial with a hosted call.

## Host asset uploads

A `pull_request_artifact_write` request delivers one document containing Markdown or self-contained HTML through the official GitHub binding. Pass the exact body and pinned `commit_oid`. Only offer this capability if the host can transfer these fields and the real readback without manual transcription. A `host.upload_asset` request instead needs a file upload. Its arguments identify the prepared file, asset ID, SHA-256, repository, GitHub host and any approved media hosts. Neither bundled MCP profile binds a general uploader.

Use `--media-method host` only with a permitted browser or upload tool whose schema and destination have been checked. The host supplies the attachment URL so the PR writer can embed it without committing the image. If no permitted uploader exists, check [other evidence delivery methods](publishing.md#deliver-evidence).

Return the observed asset binding as `result`: `id`, `sha256`, `url`, and either `verification: "readback"` with a file downloaded from that URL, or `verification: "host-receipt"` with a bounded receipt description. The [publishing guide](publishing.md) defines destination and verification requirements. The bridge's `call_id` is the actual upload call ID if exposed, otherwise `null`. This host upload is workflow-validated; it is not a native PR mutation guard receipt.

If a manual upload step is required, use the host's documented takeover procedure. Set a suitable bounded bridge timeout before starting. If the wait expires, keep the actual upload result and supply verified bindings when reconciling the same bundle. Do not replay an upload to recover from a disconnected helper. A failure stops the current attempt without an automatic fallback edit. After the effect is known, the agent may select another permitted uploader. An explicit policy denial does not authorize evasion, and an unresolved partial upload must not be duplicated.
