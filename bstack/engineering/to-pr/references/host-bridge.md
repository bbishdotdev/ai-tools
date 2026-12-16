# Dispatch through the current host

The PR and review helpers keep their calls alive while the host invokes MCP tools or uploads an asset. There is one outstanding request. The bridge has no daemon, saved replay queue, provider credentials, or automatic route fallback.

Pass the consumer's absolute `--project` path, even when the helper itself lives in another checkout. The default `--bridge-mode stdio` needs open stdin. It supports a PTY and restores terminal settings on exit. Use `--bridge-mode file` when the host closes stdin.

`--bridge-timeout` bounds each response wait. It defaults to 180 seconds and accepts 1 to 1800 seconds. A timed-out write can still have reached GitHub. Preserve the publication state and reconcile the same bundle or run before another attempt.

## Use Claude Code in the background

From the consumer project, start one command with the Bash tool's `run_in_background` option. These examples assume the official GitHub MCP server and a local installation. Substitute the actual repository, branch or PR.

```sh
sh .bstack/package/runtime/launch.sh . github/pr.py scan --project "$PWD" --repo owner/repo --base main --head feature/change --out .bstack/pr/scan.json --transport mcp --bridge-mode file
```

```sh
sh .bstack/package/runtime/launch.sh . engineering/review-pr/scripts/review.py run --project "$PWD" --pr https://github.com/owner/repo/pull/123 --transport mcp --source local --bridge-mode file
```

Read the background task's output file as it grows. For each new `request` frame, open its `file` and call the indicated tool once as described below. Keep the helper running. Use a separate Bash call to return the raw tool result as JSON. Replace `RUN-SEQUENCE` with the exact frame ID and point `--result` at the private file containing that result.

```sh
sh .bstack/package/runtime/launch.sh . shared/github/bridge.py respond --project "$PWD" --id RUN-SEQUENCE --result /private/tool-result.json
```

Omit `--result` to pipe JSON through stdin. Pass `--call-id` when the host exposes the actual call ID. Otherwise the helper uses the native reservation if present. It writes the envelope privately and signals the waiting process. Delete any temporary raw result you saved. A `delivered` response confirms local delivery only. Continue until the helper prints a `result` frame, then read its file.

For an authorized publication, pass `--bridge-mode file` again on `publish` or PR `refresh`. Keep the selected routes and the usual `--write` gate.

## Handle one request

1. Read the short stdout frame. Its `file` points to a private JSON request under the consumer's `.bstack/publication/bridges/` directory. Read that file without printing the full body or raw responses into logs.
2. For an MCP request, discover the exact named tool and check its actual schema. A `verify_writer` request is a required read through the selected writer connection, even when other reads use a separate transport. Preserve its pinned commit and return the actual commit metadata. The supported profiles use the official GitHub MCP tools or the Codex GitHub connector. Invoke that exact tool with the complete `arguments` object unchanged. Never strip fields, substitute another tool, or send the request through another route after a denial. Let ordinary host approval run.
3. Preserve the provider's result object, including `isError`, `structuredContent` and text content. Do not synthesize a successful receipt from a guessed PR URL.
4. In file mode use `respond` above. In stdio mode save the result to `response_file` in the private envelope below and send only the control frame to stdin. Continue until the helper emits a `result` frame, then read its file and report that result.

A request frame has this shape:

```json
{"kind":"request","id":"RUN-SEQUENCE","file":"/private/request-1.json","response_file":"/private/response-1.json"}
```

For manual stdio responses, copy `id`, `tool` and `arguments` from the request. Use the actual native tool-call ID when exposed, otherwise use `null`. The envelope requires exactly these keys.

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

A request with `tool: "host.upload_asset"` is a host operation, not an MCP tool name. Its arguments identify the prepared file, asset ID, SHA-256, target repository, GitHub host and any approved media hosts. Use a permitted browser upload or an available upload tool whose real schema and destination have been checked. Do not assume either supported GitHub MCP profile can upload files; neither currently binds an uploader.

Select `host` only when the calling host has an approved upload capability, including a browser or an actual discovered MCP tool. BStack has no attachment HTTP client or upload service. The host supplies the attachment URL for the selected PR writer to embed without committing the image. If the host has no permitted uploader, report that limitation and keep the prepared screenshot local.

Return the observed asset binding as `result`: `id`, `sha256`, `url`, and either `verification: "readback"` with a file downloaded from that URL, or `verification: "host-receipt"` with a bounded receipt description. The [publishing guide](publishing.md) defines destination and verification requirements. The bridge's `call_id` is the actual upload call ID if exposed, otherwise `null`. This host upload is workflow-validated; it is not a native PR mutation guard receipt.

If a manual upload step is required, use the host's documented takeover procedure. Set a suitable bounded bridge timeout before starting. If the wait expires, keep the actual upload result and supply verified bindings when reconciling the same bundle. Do not replay an upload to recover from a disconnected helper. A failure stops the current attempt without an automatic fallback edit. After the effect is known, the agent may select another permitted uploader. An explicit policy denial does not authorize evasion, and an unresolved partial upload must not be duplicated.
