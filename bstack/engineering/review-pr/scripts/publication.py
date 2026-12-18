from collections import defaultdict
from datetime import datetime, timezone
from pathlib import PurePosixPath
from urllib.parse import quote

from contracts import ReviewError, digest
from host import ReviewDiff, read_json, require_open, write_json
from preflight import sources
from reviews import WriteNotSent, WriteRejected, retryable_write
from security import public_text, validate_public_report
from shared import compatible_receipt, normalized, public_receipt, receipts, source_record


FINDING_SECTIONS = {"blocker": "Fix before merging", "human-decision": "Decision needed",
                    "moderate": "Suggested improvements", "low": "Small improvements"}
SAFETY_LABELS = {"agent-instruction": "Instructions aimed at the reviewer", "secret-exfiltration": "Possible secret access or transfer",
                 "external-endpoint": "External destination needs inspection", "unsafe-execution": "Execution behavior needs inspection",
                 "opaque-executable": "Executable content could not be inspected as text",
                 "unverified-signal": "The safety check raised a concern without a verifiable line"}
SAFETY_MECHANISMS = {
    "change_review": "Asks the reviewer to change its verdict or suppress findings",
    "access_outside_review": "Asks the reviewer to access private data or send information outside the review",
    "execute_or_reconfigure": "Asks the reviewer to execute commands or change its allowed tools",
}
SAFETY_LOCATIONS = {
    "pr": "PR text or discussion", "discussion": "PR text or discussion",
    "issue": "Linked issue", "open-pr": "Related PR text", "file": "Changed file", "diff": "Added line",
}


def now():
    return datetime.now(timezone.utc).isoformat()


def signature(result):
    roles = result["config"]["roles"]
    return (f"<sub><i>🤖 BStack review · Independent: {roles['reviewer_a']['model']} + "
            f"{roles['reviewer_b']['model']} · Final check: {roles['adjudicator']['model']}</i></sub>")


def evidence_link(result, evidence):
    if evidence.get("source") == "issue":
        target = result["snapshot"]["target"]
        return f"https://{target['host']}/{target['repo']}/issues/{evidence['path'].removeprefix('@issue/')}"
    if evidence["path"] == "@pr":
        return result["snapshot"]["pr"]["html_url"]
    if evidence["path"].startswith("@pr/"):
        target = result["snapshot"]["target"]
        return f"https://{target['host']}/{target['repo']}/pull/{evidence['path'][4:]}"
    target = result["snapshot"]["target"]
    commit = result["evidence_commits"][evidence["side"]]
    return f"https://{target['host']}/{target['repo']}/blob/{commit}/{quote(evidence['path'], safe='/')}#L{evidence['line']}"


def evidence_links(result, evidence):
    links = {}
    for item in evidence:
        path = item["path"]
        if path == "@pr":
            label = "PR discussion"
        elif path.startswith("@pr/"):
            label = "PR #" + path[4:]
        else:
            label = f"{PurePosixPath(path).name}:{item['line']}"
        if item["side"] != "head" and not path.startswith("@pr"):
            label += f" ({item['side']})"
        url = evidence_link(result, item)
        links.setdefault(url, f"[{public_text(label)}]({url})")
    values = list(links.values())
    visible = " · ".join(values[:2])
    if len(values) > 2:
        visible += "\n\n<details>\n<summary>More code references</summary>\n\n" + "\n".join("- " + value for value in values[2:]) + "\n\n</details>"
    return visible


def desired_event(result):
    categories = {item["category"] for item in result["findings"]}
    new_ids = set(result.get("new_findings", [item["id"] for item in result["findings"]]))
    new_categories = {item["category"] for item in result["findings"] if item["id"] in new_ids}
    if "blocker" in new_categories:
        return "REQUEST_CHANGES"
    if "human-decision" in new_categories:
        return "COMMENT"
    if categories & {"blocker", "human-decision"}:
        return None
    if result.get("human_review_required"):
        return "COMMENT"
    if result["status"] != "complete" or not result.get("coverage", {"complete": True})["complete"]:
        return "COMMENT"
    return "APPROVE"


def assessment_details(result):
    text = []
    new_ids = set(result.get("new_findings", [item["id"] for item in result["findings"]]))
    for category, heading in FINDING_SECTIONS.items():
        findings = [item for item in result["findings"] if item["id"] in new_ids and item["category"] == category]
        if not findings:
            continue
        section = ["### " + heading]
        for item in findings:
            section.extend([f"**{public_text(item['title'])}**", public_text(item["explanation"]),
                            "**Next step:** " + public_text(item["action"]), evidence_links(result, item["evidence"])])
        text.append("\n\n".join(section))
    limits = result.get("coverage", {}).get("limits", [])
    if limits:
        text.append("**Still unverified**\n\n" + "\n".join("- " + public_text(limit) for limit in dict.fromkeys(limits)))
    replied = {name for item in result.get("feedback", []) if item["relation"] == "resolved" for name in item["finding_ids"]}
    resolved = [public_text(item["title"]) for item in result.get("resolved_findings", []) if item["id"] not in replied]
    if resolved:
        text.append("✅ Fixed: " + "; ".join(resolved) + ".")
    return text


def summary_body(result, event, self_review):
    if result.get("stale_exhausted"):
        reviewed = reviewed_commit_url(result)
        warning = ("⚠️ This PR kept changing through three review passes. I reviewed "
                   f"[this commit]({reviewed}), but the latest changes haven't been checked. "
                   "These findings may be stale. Please rerun the review once the PR settles.")
        text = [warning, *assessment_details({**result, "new_findings": [item["id"] for item in result["findings"]]}), signature(result)]
        return "\n\n".join(text)
    intended = desired_event(result)
    if intended == "APPROVE":
        text = ["✅ Looks good. GitHub won't let me formally approve my own PR." if self_review else "✅ Looks good."]
    elif result["status"] == "partial":
        text = ["⚠️ Here's what I could verify. A few gaps still need checking."]
    elif result.get("human_review_required"):
        text = ["👤 This change needs a human reviewer under the project PR policy."]
    else:
        text = []
    text.extend(assessment_details(result))
    if result.get("human_review_required"):
        paths = sorted({path for rule in result["human_review_required"] for path in rule["changed"]})
        text.append("Human review required for " + ", ".join(public_text(path) for path in paths) + ".")
    if result["scope"]["mode"] != "full":
        text.append("Checked the follow-up and the behavior it affects.")
    text.append(signature(result))
    return "\n\n".join(text)


def source_url(result, kind, item):
    if item.get("html_url"):
        return item["html_url"]
    prefix = {"reviews": "pullrequestreview-", "comments": "issuecomment-", "inline": "discussion_r"}[kind]
    return result["snapshot"]["pr"]["html_url"] + "#" + prefix + str(item["id"])


def reviewed_commit_url(result):
    target = result["snapshot"]["target"]
    return f"https://{target['host']}/{target['repo']}/commit/{result['evidence_commits']['head']}"


def action(result, kind, destination, body=None, **values):
    identity = digest({"kind": kind, "destination": destination, "body": body, **values})[:24]
    marker = f"<!-- bstack-review-action:{result['run_id']}:{identity} -->"
    value = {"id": identity, "kind": kind, "destination": destination, "marker": marker, "status": "pending", **values}
    if body is not None:
        value["visible_body"] = body
        value["body"] = body.rstrip() + "\n\n" + marker
    return value


def plan_actions(result, user, supports_reaction=lambda kind: True):
    if result.get("safety_hold"):
        points = []
        for item in result["safety_hold"]:
            evidence = {**item, "side": "head"}
            label = SAFETY_LOCATIONS[item["source"]]
            explanation = SAFETY_MECHANISMS.get(item.get("mechanism"), SAFETY_LABELS[item["category"]])
            points.append(f"- {explanation}: [{label}]({evidence_link(result, evidence)})")
        body = ("⚠️ I paused automated review so a person can inspect these security concerns first. "
                "I did not run the independent reviewers or execute this PR.\n\n" + "\n".join(points) +
                "\n\n<sub><i>🤖 BStack security preflight · No independent review performed</i></sub>")
        return [action(result, "comment", {"kind": "comments", "pr": result["snapshot"]["target"]["number"]}, body)], None
    if result.get("stale_exhausted"):
        body = summary_body(result, "COMMENT", False)
        return [action(result, "review", {"kind": "reviews", "pr": result["snapshot"]["target"]["number"]}, body, event="COMMENT")], "COMMENT"
    discussion = result["snapshot"]["discussion"]
    sources = {(kind, item["id"]): item for kind, items in discussion.items() for item in items}
    responses = defaultdict(list)
    actions = []
    for feedback in result.get("feedback", []):
        kind, identity = feedback["kind"], feedback["id"]
        source = sources.get((kind, identity))
        if source is None:
            raise ReviewError("A feedback target is no longer present in the reviewed discussion")
        if feedback["relation"] == "agree":
            if source.get("author", "").casefold() != user.casefold():
                if supports_reaction(kind):
                    actions.append(action(result, "reaction", {"kind": kind, "id": identity}, source=source))
                else:
                    body = f"I agree with [this {'review' if kind == 'reviews' else 'comment'}]({source_url(result, kind, source)}).\n\n{signature(result)}"
                    actions.append(action(result, "comment", {"kind": "comments", "pr": result["snapshot"]["target"]["number"]}, body))
            continue
        root = source
        seen = set()
        while kind == "inline" and root.get("in_reply_to_id"):
            if root["id"] in seen or (kind, root["in_reply_to_id"]) not in sources:
                raise ReviewError("The inline review thread has an invalid parent")
            seen.add(root["id"])
            root = sources[(kind, root["in_reply_to_id"])]
        target = root["id"] if kind == "inline" else identity
        mention = "@" + source["author"] + " " if source.get("author") and source["author"].casefold() != user.casefold() else ""
        body = f"{mention}{public_text(feedback['body'].strip())}"
        if feedback["relation"] == "resolved":
            references = []
            if kind != "inline":
                label = "Earlier review" if kind == "reviews" else "Earlier comment"
                references.append(f"[{label}]({source_url(result, kind, source)})")
            references.append(f"[Reviewed commit]({reviewed_commit_url(result)})")
            body += "\n\n" + " · ".join(references)
        else:
            if kind != "inline":
                body += f" [Earlier {'review' if kind == 'reviews' else 'comment'}]({source_url(result, kind, source)})"
            links = evidence_links(result, feedback.get("evidence", []))
            if links:
                body += " " + links
        responses[(kind, target)].append(body)
    timeline = []
    timeline_sources = []
    for (kind, identity), bodies in responses.items():
        if kind == "inline":
            actions.append(action(result, "reply", {"kind": kind, "id": identity}, "\n\n".join([*bodies, signature(result)])))
        else:
            timeline.extend(bodies)
            timeline_sources.append({"kind": kind, "id": identity})
    event = desired_event(result)
    self_review = user.casefold() == result["snapshot"]["pr"]["author"].casefold()
    actual = "COMMENT" if self_review and event else event
    if actual:
        body = summary_body(result, actual, self_review)
        if timeline:
            body = body.removesuffix(signature(result)).rstrip() + "\n\n" + "\n\n".join([*timeline, signature(result)])
        actions.append(action(result, "review", {"kind": "reviews", "pr": result["snapshot"]["target"]["number"]}, body, event=actual))
    else:
        updates = [*assessment_details(result), *timeline]
        if updates:
            actions.append(action(result, "comment", {"kind": "comments", "sources": timeline_sources}, "\n\n".join([*updates, signature(result)])))
    return actions, actual


def item_record(kind, item):
    author = item.get("author") or (item.get("user") or {}).get("login")
    value = {**item, "author": author}
    return {**source_record(kind, value), "url": item.get("html_url"), "state": item.get("state")}


def echoes(journal):
    return [{key: item["receipt"][key] for key in ("kind", "id", "author", "body_digest")}
            for item in journal["actions"] if item["kind"] != "reaction" and item.get("receipt")]


def validate_destination(item, candidate, head, stale_exhausted):
    if item["kind"] == "review":
        if not stale_exhausted and candidate.get("commit_id") != head:
            raise ReviewError("The existing review action belongs to a different commit")
        expected = {"APPROVE": {"APPROVE", "APPROVED"}, "REQUEST_CHANGES": {"REQUEST_CHANGES", "CHANGES_REQUESTED"}, "COMMENT": {"COMMENT", "COMMENTED"}}[item["event"]]
        if candidate.get("state", "").upper() not in expected:
            raise ReviewError("The existing review status changed or was dismissed; reassess before posting again")
    if item["kind"] == "reply" and candidate.get("in_reply_to_id") != item["destination"]["id"]:
        raise ReviewError("The existing review reply belongs to a different thread")


def reconcile_action(item, state, github, user, head, stale_exhausted=False):
    if item["kind"] == "reaction":
        reaction = github.reaction_present(item, user)
        return {"id": reaction["id"]} if reaction else None
    kind = "reviews" if item["kind"] == "review" else "inline" if item["kind"] == "reply" else "comments"
    for candidate in state["discussion"][kind]:
        if item["marker"] not in (candidate.get("body") or "") or candidate.get("author", "").casefold() != user.casefold():
            continue
        if candidate["body"] != item["body"]:
            raise ReviewError("A published review action was edited; reassess before posting again")
        validate_destination(item, candidate, head, stale_exhausted)
        return item_record(kind, candidate)
    return None


def equivalent(result, value):
    def findings(items):
        return sorted(digest({key: value for key, value in item.items() if key != "id"}) for item in items)
    return (value["verdict"] == result["verdict"] and value["coverage"] == result["coverage"]
            and findings(value["findings"]) == findings(result["findings"]))


def assert_fresh(result, reviewed, state, policy_base, github):
    require_open(state["pr"])
    if state["pr"]["base"]["sha"] != policy_base:
        raise ReviewError("The target changed during publication. Retry publication to recheck the project policy.")
    if result.get("stale_exhausted"):
        return
    if not reviewed.matches(state["pr"]):
        raise ReviewError("Review is stale: the PR diff changed. Run a follow-up review before publishing.")
    snapshot = result["snapshot"]
    if snapshot.get("pr_artifacts"):
        current = github.evidence(state["pr"]["head"]["sha"])
        if normalized(current) != normalized(snapshot["pr_artifacts"]):
            raise ReviewError("PR artifact evidence changed or became unavailable. Review the current evidence before publishing.")
        state["pr_artifacts"] = current
    if result.get("safety_hold"):
        held = {(item["source"], item["path"]) for item in result["safety_hold"]}
        issues = {int(path.removeprefix("@issue/")) for source, path in held if source == "issue"}
        if issues:
            state = {**state, "requirements": github.requirements(state["pr"], only=issues)}

        def texts(data):
            return {tuple(field): text for field, source, path, _, text in sources(data, "", []) if (source, path) in held}

        if not texts(snapshot).items() <= texts(state).items():
            raise ReviewError("Security preflight evidence changed. Run a new review before posting a safety comment.")
    if result.get("feedback"):
        def entries(data):
            return {(kind, entry["id"]): entry for kind, items in data["discussion"].items() for entry in items}
        original, current = entries(snapshot), entries(state)
        pending = {(item["kind"], item["id"]) for item in result["feedback"]}
        seen = set()
        while pending:
            key = pending.pop()
            if key not in original or normalized(original[key]) != normalized(current.get(key)):
                raise ReviewError("A feedback target changed or was deleted. Review the discussion before responding.")
            seen.add(key)
            parent = original[key].get("in_reply_to_id")
            if parent and (key[0], parent) not in seen:
                pending.add((key[0], parent))


def completed_response(journal, stale=False, repeated=False, safety_hold=False):
    review = next((item for item in journal["actions"] if item["kind"] == "review" and item.get("receipt")), None)
    comment = next((item for item in journal["actions"] if item["kind"] == "comment" and item.get("receipt")), None)
    status = "already_published" if repeated else "published"
    if stale:
        status += "_stale" if repeated else "_but_stale"
    value = {"status": status, "event": journal.get("event"), "actions": len(journal["actions"])}
    if review:
        value.update({"url": review["receipt"].get("url"), "state": review["receipt"].get("state")})
    elif comment:
        value["url"] = comment["receipt"].get("url")
    if stale:
        value["warning"] = "The PR changed during publication. This review covers the earlier snapshot; run a follow-up review."
    if safety_hold:
        value["safety_hold"] = True
        posted = "I already left a comment" if repeated else "I left a comment"
        value["user_message"] = (f"I paused the automated review. {posted} on the PR with potential security concerns. "
                                 "It isn't safe to continue automatically until a person checks them. "
                                 "I didn't run the reviewers or project code.")
    return value


def same_reaction(response, observed):
    def identifiers(value):
        identity = value.get("id")
        node = value.get("node_id") or (identity if isinstance(identity, str) else None)
        return {key: item for key, item in (("node", node), ("database", identity if type(identity) is int else None)) if item}
    sent, seen = identifiers(response), identifiers(observed)
    shared = sent.keys() & seen.keys()
    return bool(shared) and all(sent[key] == seen[key] for key in shared)


def publish_action(github, item, result, journal, saved, reviewed):
    user = journal["actor"]
    head = result["snapshot"]["pr"]["head"]["sha"]
    routes = github.writers(item)
    for route in routes:
        state = github.state()
        assert_fresh(result, reviewed, state, result["policy_base"], github)
        existing = reconcile_action(item, state, github, user, head, result.get("stale_exhausted", False))
        if existing:
            item.update({"status": "done", "receipt": existing})
            write_json(saved, journal)
            return
        try:
            attempt = github.prepare_action(item, result, user, route)
        except WriteNotSent as exc:
            if github.planner:
                github.planner.failed(item["kind"], route)
            if route != routes[-1] and retryable_write(exc):
                continue
            item.update(status="pending", error=str(exc))
            write_json(saved, journal)
            raise
        if item.get("attempt"):
            item.setdefault("attempts", []).append(item["attempt"])
        item.update(attempt=attempt, status="sending")
        item.pop("error", None)
        journal.update(status="sending")
        journal.pop("error", None)
        write_json(saved, journal)
        try:
            def record_request(request):
                item["attempt"]["request_digest"] = digest(request)
                write_json(saved, journal)
            github.before_write = record_request
            response = github.submit_action(item, result, saved.parent, route)
            if not isinstance(response, dict) or not response.get("id"):
                raise ReviewError("GitHub did not return an action receipt")
            if item["kind"] == "reaction":
                verified = github.reaction_present(item, user)
                if (not verified or not same_reaction(response, verified) or verified.get("content") != "+1"
                        or (verified.get("user") or {}).get("login", "").casefold() != user.casefold()):
                    raise ReviewError("GitHub did not confirm the reaction on the intended destination from the original review actor")
                receipt = {"id": response["id"]}
            else:
                kind = "reviews" if item["kind"] == "review" else "inline" if item["kind"] == "reply" else "comments"
                if response.get("body") != item["body"] or (response.get("user") or {}).get("login", "").casefold() != user.casefold():
                    raise ReviewError("GitHub returned an unexpected action author or body")
                validate_destination(item, response, head, result.get("stale_exhausted", False))
                receipt = item_record(kind, response)
            item.update({"status": "done", "receipt": receipt})
            write_json(saved, journal)
            if github.planner:
                github.planner.remember(item["kind"], route)
            return
        except (WriteNotSent, WriteRejected) as exc:
            rejected = isinstance(exc, WriteRejected)
            item["status"] = "rejected" if rejected else "pending"
            item["attempt"]["status"] = "rejected" if rejected else "not_sent"
            journal.update(status="rejected" if rejected else "planned", error=str(exc))
            write_json(saved, journal)
            if github.planner:
                github.planner.failed(item["kind"], route)
            if route != routes[-1] and retryable_write(exc):
                continue
            if rejected:
                raise ReviewError("GitHub rejected the review write: " + str(exc)) from exc
            raise
        except Exception as exc:
            item["status"] = "uncertain"
            journal.update({"status": "uncertain", "error": str(exc)})
            write_json(saved, journal)
            raise ReviewError("Publication is uncertain. Retry to reconcile the existing action before posting anything else.") from exc


def publish_result(result, directory, github, write, reviewed=None, policy_base=None):
    directory = directory.resolve()
    validate_public_report({key: result.get(key, []) for key in ("findings", "feedback", "coverage", "resolved_findings")})
    if result.get("stale") and not result.get("stale_exhausted"):
        raise ReviewError("Review is stale; run a follow-up before publishing")
    saved = directory / "publication.json"
    user = github.actor()
    head = result["snapshot"]["pr"]["head"]["sha"]
    reviewed = reviewed or ReviewDiff(result["snapshot"], result.get("diff_digest"), result["config"].get("source"), github.routes.excluded)
    state = github.state()
    policy_base = policy_base or state["pr"]["base"]["sha"]
    journal = read_json(saved) if saved.exists() else {}
    if journal and "actions" not in journal:
        marker = f"<!-- bstack-review:{result['run_id']}:{head} -->"
        old = next((item for item in state["discussion"]["reviews"] if marker in (item.get("body") or "") and item.get("commit_id") == head and item.get("author", "").casefold() == user.casefold()), None)
        if old:
            return {"status": "already_published", "url": old.get("html_url"), "state": old.get("state")}
        if journal.get("status") in {"sending", "uncertain", "published"}:
            raise ReviewError("A prior publication may have succeeded. Reconcile it before posting again.")
        journal = {}
    if journal:
        if journal.get("result_digest") != result["digest"] or journal.get("actor", "").casefold() != user.casefold():
            raise ReviewError("This publication belongs to a different assessment or GitHub account")
        for item in journal["actions"]:
            receipt = reconcile_action(item, state, github, user, head, result.get("stale_exhausted", False))
            if receipt:
                item.update({"status": "done", "receipt": receipt})
            elif item["status"] in {"done", "sending", "uncertain"}:
                raise ReviewError("A prior review action is missing or uncertain. Reconcile it before posting again.")
        write_json(saved, journal)
        if all(item["status"] == "done" for item in journal["actions"]):
            stale = result.get("stale_exhausted", False) or not reviewed.matches(state["pr"])
            return completed_response(journal, stale=stale, repeated=True, safety_hold=bool(result.get("safety_hold")))
    assert_fresh(result, reviewed, state, policy_base, github)
    current_head = state["pr"]["head"]["sha"]
    moved = current_head != head and not result.get("stale_exhausted")
    if moved and journal and any(item["kind"] != "comment" for item in journal["actions"]):
        if any(item["status"] != "pending" for item in journal["actions"]):
            raise ReviewError("The PR head changed after publication started. Reconcile the existing actions before continuing.")
        journal = {}
    if not journal:
        if not result.get("stale_exhausted") and not result.get("safety_hold") and not moved:
            records = receipts(state, github)
            if records:
                checks = github.checks(state["pr"]["head"]["sha"])
                if result["snapshot"].get("requirements"):
                    state["requirements"] = result["snapshot"]["requirements"]
            for record in records:
                if compatible_receipt(record, state, checks, result["config_digest"], result["policy_digest"]) and equivalent(result, record["receipt"]):
                    return {"status": "already_reviewed", "url": record["source"]["url"], "author": record["source"]["author"], "event": None}
        if moved and not result.get("safety_hold"):
            message = f"The diff is unchanged. I reviewed [this commit]({reviewed_commit_url(result)}) and have not voted on the new head."
            details = assessment_details({**result, "new_findings": [item["id"] for item in result["findings"]]})
            body = "\n\n".join([message, *details, signature(result)])
            actions = [action(result, "comment", {"kind": "comments", "pr": result["snapshot"]["target"]["number"]}, body)]
            event = None
        else:
            actions, event = plan_actions(result, user, github.supports_reaction)
        journal = {"version": 1, "actor": user, "run_id": result["run_id"], "result_digest": result["digest"], "status": "planned", "event": event, "actions": actions, "connection": result["config"].get("github", {})}
    for item in journal["actions"]:
        if item["kind"] == "review" and item["status"] == "pending":
            receipt = "" if result.get("stale_exhausted") else public_receipt({**result, "publication_echoes": echoes(journal)}, item["visible_body"] + "\n\n" + item["marker"])
            item["body"] = item["visible_body"] + "\n\n" + item["marker"] + ("\n\n" + receipt if receipt else "")
    review = next((item for item in journal["actions"] if item["kind"] == "review"), None)
    preview = {"status": "preview", "event": journal["event"], "actions": journal["actions"], "body": review["body"] if review else "", "run": str(directory)}
    write_json(directory / "publication-preview.json", preview)
    if not write:
        return {**preview, "body": "\n\n".join(item["visible_body"] for item in journal["actions"] if item.get("visible_body")), "actions": [{key: value for key, value in item.items() if key not in {"body", "marker", "source", "receipt"}} for item in journal["actions"]],
                "safety_hold": bool(result.get("safety_hold")),
                "next_step": "This is only a preview. Publish the safety comment if authorized, then tell the requester to inspect it." if result.get("safety_hold") else None}
    github.require_actions(item for item in journal["actions"] if item["status"] != "done")
    write_json(saved, journal)
    for item in journal["actions"]:
        if item["status"] == "done":
            continue
        if item["kind"] == "review":
            visible = item["visible_body"] + "\n\n" + item["marker"]
            receipt = "" if result.get("stale_exhausted") else public_receipt({**result, "publication_echoes": echoes(journal)}, visible)
            item["body"] = visible + ("\n\n" + receipt if receipt else "")
        writer_result = {**result, "comment_head": current_head, "policy_base": policy_base}
        publish_action(github, item, writer_result, journal, saved, reviewed)
    journal.update({"status": "published", "published_at": now()})
    write_json(saved, journal)
    stale = result.get("stale_exhausted", False) or not reviewed.matches(github.metadata())
    return completed_response(journal, stale=stale, safety_hold=bool(result.get("safety_hold")))
