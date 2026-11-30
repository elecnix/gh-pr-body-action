#!/usr/bin/env python3
"""Post, update, or remove the one comment that carries a run's findings.

`report: comment` makes the action an advisory voice: a finding reaches the pull
request as a comment instead of failing a check. Three rules follow from that,
and each one is a way the comment could otherwise be wrong.

**One comment, not one per run.** A marker line identifies the comment this
action owns, and a later run rewrites that comment in place, so a pull request
pushed ten times carries one comment and not ten.

**No comment when there is nothing to say.** A run with no findings deletes the
comment an earlier run wrote, because a finding that was fixed and left standing
names a defect the body no longer has, which is worse than no comment at all.

**Findings are quoted, never rendered.** The checkers echo lines of the author's
own body, and a body can carry an `@mention` or a `::error::` workflow command.
Inside a fenced code block neither is live: a mention in a code block does not
notify, and GitHub never interprets a command in a comment.

The comment is posted by whatever token the action was given, which in the
calling workflow is `GITHUB_TOKEN`. That is why the marker, and not the author,
decides which comment is ours.
"""

from __future__ import annotations

import argparse
import json
import sys
import urllib.error
import urllib.request

MARKER = "<!-- gh-pr-body-action -->"

# GitHub refuses a comment over 65536 characters. Leave room for the wrapper and
# cut each section to a budget instead, so the fence always closes.
MAX_CHARS = 60000
MAX_SECTION_CHARS = 20000

API = "https://api.github.com"


def render(sections, run_url: str) -> str | None:
    """The comment body, or None when every checker came back clean.

    `sections` is a list of `(title, returncode, output)`. A returncode of 1 is a
    finding and 2 is a checker that never ran; both belong in the comment, since
    a run that produced no verdict must not read as a clean one.
    """
    failing = [(title, text) for title, code, text in sections if code]
    if not failing:
        return None

    lines = [
        MARKER,
        "### PR body findings",
        "",
        f"From `gh-pr-body-action` in [this run]({run_url}). "
        "Editing the description does not re-run it; the next push does.",
    ]
    for title, text in failing:
        body = (text or "(no output)").strip()
        if len(body) > MAX_SECTION_CHARS:
            body = body[:MAX_SECTION_CHARS] + "\n… truncated"
        lines += ["", f"**{title}**", "", "```text", body, "```"]

    comment = "\n".join(lines)
    if len(comment) > MAX_CHARS:
        comment = comment[:MAX_CHARS] + "\n… truncated"
    return comment


def plan(existing_id: int | None, body: str | None) -> str:
    """What to do with the comment: `none`, `create`, `update` or `delete`."""
    if body is None:
        return "delete" if existing_id else "none"
    return "update" if existing_id else "create"


def owned_by_action(body: str) -> bool:
    """Whether a comment body carries this action's marker."""
    return MARKER in (body or "")


def _request(method: str, path: str, token: str, payload: dict | None = None):
    data = None if payload is None else json.dumps(payload).encode()
    request = urllib.request.Request(
        API + path,
        data=data,
        method=method,
        headers={
            "Authorization": f"Bearer {token}",
            "Accept": "application/vnd.github+json",
            "X-GitHub-Api-Version": "2022-11-28",
            "Content-Type": "application/json",
        },
    )
    try:
        with urllib.request.urlopen(request, timeout=30) as answer:
            text = answer.read().decode("utf-8", "replace")
            return answer.status, json.loads(text) if text.strip() else {}
    except urllib.error.HTTPError as exc:
        return exc.code, {"message": exc.read().decode("utf-8", "replace")[:300]}
    except OSError as exc:
        return None, {"message": f"{type(exc).__name__}: {exc}"}


def find_comment(repo: str, pr: str, token: str) -> int | None:
    """The id of the comment this action wrote on `pr`, if it wrote one."""
    for page in range(1, 4):
        code, payload = _request(
            "GET", f"/repos/{repo}/issues/{pr}/comments?per_page=100&page={page}", token
        )
        if code != 200 or not isinstance(payload, list):
            print(f"could not list comments: HTTP {code}: {payload}", file=sys.stderr)
            return None
        for comment in payload:
            if owned_by_action(comment.get("body", "")):
                return comment.get("id")
        if len(payload) < 100:
            break
    return None


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--repo", required=True, help="OWNER/REPO")
    parser.add_argument("--pr", required=True, help="pull request number")
    parser.add_argument("--token", required=True, help="token with pull-requests: write")
    parser.add_argument("--run-url", required=True)
    parser.add_argument("--format-rc", type=int, default=0)
    parser.add_argument("--format-file", default="")
    parser.add_argument("--prose-rc", type=int, default=0)
    parser.add_argument("--prose-file", default="")
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="print the comment that would be written, and write nothing",
    )
    args = parser.parse_args(argv)

    def read(path: str) -> str:
        if not path:
            return ""
        try:
            with open(path, encoding="utf-8", errors="replace") as handle:
                return handle.read()
        except OSError as exc:
            return f"(could not read {path}: {exc})"

    body = render(
        [
            ("Formatting", args.format_rc, read(args.format_file)),
            ("Prose", args.prose_rc, read(args.prose_file)),
        ],
        args.run_url,
    )

    if args.dry_run:
        print(body if body is not None else "(nothing to report)")
        return 0

    existing = find_comment(args.repo, args.pr, args.token)
    action = plan(existing, body)

    if action == "none":
        print("nothing to report")
        return 0
    if action == "delete":
        code, payload = _request(
            "DELETE", f"/repos/{args.repo}/issues/comments/{existing}", args.token
        )
        if code not in (200, 204):
            print(f"could not delete comment {existing}: {code}: {payload}", file=sys.stderr)
            return 1
        print(f"deleted comment {existing}: the body has no findings now")
        return 0

    payload = {"body": body}
    if action == "update":
        code, answer = _request(
            "PATCH", f"/repos/{args.repo}/issues/comments/{existing}", args.token, payload
        )
        printed = f"updated comment {existing}"
    else:
        code, answer = _request(
            "POST", f"/repos/{args.repo}/issues/{args.pr}/comments", args.token, payload
        )
        printed = f"created comment {answer.get('id')}"
    if code not in (200, 201):
        print(f"could not write the comment: HTTP {code}: {answer}", file=sys.stderr)
        return 1
    print(printed)
    return 0


if __name__ == "__main__":
    sys.exit(main())
