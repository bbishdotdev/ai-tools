# Dispatch through the current host

The PR and review helpers keep their calls alive while the host invokes MCP tools or uploads an asset. There is one outstanding request. The bridge has no daemon, saved replay queue, provider credentials, or automatic route fallback.

Start the helper through a host process tool that keeps stdin open. A PTY is supported. Pass the consumer's absolute `--project` path, even when the helper itself lives in another checkout. The bridge disables terminal echo and canonical input while active and restores them on exit. `--bridge-timeout` bounds each response wait, defaults to 180 seconds, and accepts 1–1800 seconds. A timed-out write can still have reached GitHub; preserve the publication state.

## Handle one request

1. Read the short stdout frame. Its `file` points to a private JSON request under the consumer's `.bstack/publication/bridges/` directory. Read that file without printing the full body or raw responses into logs.
2. For an MCP request, discover the exact named tool and check its actual schema. A `verify_writer` request is a required read through the selected writer connection, even when other reads use a separate transport. Preserve its pinned commit and return the actual commit metadata. The supported profiles use the official GitHub MCP tools or the Codex GitHub connector. Invoke that exact tool with the complete `arguments` object unchanged. Never strip fields, substitute another tool, or send the request through another route after a denial. Let ordinary host approval run.
3. Save the actual tool result to the specified `response_file` in a private JSON envelope. Preserve the provider's result object, including `isError`, `structuredContent` and text content. Do not synthesize a successful receipt from a guessed PR URL.
4. Send only the response control frame to the still-running helper's stdin. Continue until the helper emits a `result` frame, then read its file and report that result.

A request frame has this shape:

```json
{"kind":"request","id":"RUN-SEQUENCE","file":"/private/request-1.json","response_file":"/private/response-1.json"}
```

The response file must contain exactly these keys. Copy `id`, `tool` and `arguments` from the request. Use the actual native tool-call ID when exposed; otherwise use `null`, never an invented ID.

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
