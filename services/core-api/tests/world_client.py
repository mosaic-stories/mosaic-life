"""A minimal World API client, for tests of incremental sync.

``ClientState.apply`` does what the SDK's snapshot store does (design D4):
replace everything on a full response; on a delta, update the items it carries,
drop anything not named in ``present`` and replace the legacy header and viewer.
``missing`` records references the client could not resolve (an item named in
``present`` that it does not hold); the real client would refetch a full
snapshot, so tests assert it stays empty.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

COLLECTIONS = ("nodes", "claims", "stories", "media", "people", "users")


@dataclass
class ClientState:
    legacy: dict[str, Any] = field(default_factory=dict)
    viewer: dict[str, Any] = field(default_factory=dict)
    items: dict[str, dict[str, dict[str, Any]]] = field(
        default_factory=lambda: {name: {} for name in COLLECTIONS}
    )
    cursor: str | None = None
    missing: list[tuple[str, str]] = field(default_factory=list)

    def apply(self, body: dict[str, Any]) -> None:
        self.missing = []
        if body["mode"] == "full":
            self.items = {
                name: {item["id"]: item for item in body[name]} for name in COLLECTIONS
            }
        else:
            present = body["present"]
            for name in COLLECTIONS:
                for item in body[name]:
                    self.items[name][item["id"]] = item
                keep = set(present[name])
                self.items[name] = {
                    key: item for key, item in self.items[name].items() if key in keep
                }
                self.missing += [
                    (name, key) for key in present[name] if key not in self.items[name]
                ]
        self.legacy = body["legacy"]
        self.viewer = body["viewer"]
        self.cursor = body["cursor"]

    def collections(self) -> dict[str, Any]:
        """The held view in the response's own terms, ordered by id."""
        view: dict[str, Any] = {"legacy": self.legacy, "viewer": self.viewer}
        for name in COLLECTIONS:
            view[name] = [self.items[name][key] for key in sorted(self.items[name])]
        return view


def view_of(body: dict[str, Any]) -> dict[str, Any]:
    """A full response's view, ordered by id, without request bookkeeping."""
    view: dict[str, Any] = {"legacy": body["legacy"], "viewer": body["viewer"]}
    for name in COLLECTIONS:
        view[name] = sorted(body[name], key=lambda item: item["id"])
    return view


def unresolved_references(state: ClientState) -> list[str]:
    """References the held state cannot resolve (empty when it is consistent)."""
    problems: list[str] = []
    nodes, stories, media, people, users = (
        state.items[n] for n in ("nodes", "stories", "media", "people", "users")
    )
    for claim in state.items["claims"].values():
        for ref in (claim["subject_node_id"], claim["object_node_id"]):
            if ref and ref not in nodes:
                problems.append(f"claim {claim['id']} -> node {ref}")
        for evidence in claim["evidence"]:
            if evidence["story_id"] not in stories:
                problems.append(f"claim {claim['id']} -> story {evidence['story_id']}")
        referenced = [*claim["confirmed_by"], claim["source"]["asserted_by"]]
        problems += [
            f"claim {claim['id']} -> user {u}"
            for u in referenced
            if u and u not in users
        ]
    problems += [
        f"story {s['id']} -> user {s['author_id']}"
        for s in stories.values()
        if s["author_id"] not in users
    ]
    problems += [
        f"story {s['id']} -> media {a['media_id']}"
        for s in stories.values()
        for a in s.get("attachments", [])
        if a["media_id"] not in media
    ]
    problems += [
        f"media {m['id']} -> user {m['owner_id']}"
        for m in media.values()
        if m["owner_id"] not in users
    ]
    problems += [
        f"story {s['id']} -> person {s['teller_person_id']}"
        for s in stories.values()
        if s.get("teller_person_id") and s["teller_person_id"] not in people
    ]
    problems += [
        f"person {p['id']} -> user {p['user_id']}"
        for p in people.values()
        if p["user_id"] and p["user_id"] not in users
    ]
    return problems
