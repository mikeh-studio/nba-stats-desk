"""Bounded, owner-scoped Firestore storage for explicitly imported Ask snapshots."""

import hashlib
import re
from datetime import datetime, timezone
from typing import Annotated, Any, Literal, Self

from fastapi import HTTPException
from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    StringConstraints,
    field_validator,
    model_validator,
)

MAX_ITEMS = 100
MAX_ITEM_BYTES = 100 * 1024
Kind = Literal["chat", "question"]
SUMMARY_FIELDS = (
    "id",
    "kind",
    "title",
    "season",
    "turn_count",
    "created_at",
    "updated_at",
)
Title = Annotated[
    str, StringConstraints(strip_whitespace=True, min_length=1, max_length=200)
]


class InputModel(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)


class SourceContext(InputModel):
    publication_id: str = Field(default="", max_length=128)
    date_window: str = Field(default="", max_length=160)
    source_label: str = Field(default="", max_length=256)


PlayerName = Annotated[
    str, StringConstraints(strip_whitespace=True, min_length=1, max_length=100)
]


class SavedTurn(InputModel):
    question: Annotated[
        str, StringConstraints(strip_whitespace=True, min_length=1, max_length=2000)
    ]
    answer: Annotated[
        str, StringConstraints(strip_whitespace=True, min_length=1, max_length=32000)
    ]
    season: str = Field(default="", max_length=128)
    context: SourceContext = Field(default_factory=SourceContext)
    player_names: list[PlayerName] = Field(default_factory=list, max_length=24)

    @field_validator("answer")
    @classmethod
    def require_plain_answer(cls, value: str) -> str:
        # Saved renders answers as text. Preserve literal angle brackets and
        # Markdown, but keep full report documents and HTML tables out.
        value = re.sub(r"<br\s*/?>", "\n", value, flags=re.IGNORECASE).strip()
        if not value or re.search(
            r"<(?:!DOCTYPE\s|/?(?:html|head|body|table|thead|tbody|tfoot|tr|th|td|script|style)(?=[\s/>]))",
            value,
            re.IGNORECASE,
        ):
            raise ValueError("Save the visible answer text.")
        return value


class SavedInput(InputModel):
    kind: Kind
    source_id: Annotated[
        str, StringConstraints(strip_whitespace=True, min_length=1, max_length=128)
    ]
    title: Title
    turns: list[SavedTurn] = Field(min_length=1, max_length=32)

    @model_validator(mode="after")
    def check_question(self) -> Self:
        if self.kind == "question" and len(self.turns) != 1:
            raise ValueError("A saved question contains one turn.")
        return self


def owner_document(client: Any, uid: str) -> Any:
    # Only the caller of this function has verified the Firebase UID. Hashing
    # also prevents a Firebase custom UID with '/' from changing the path.
    return client.collection("ask_accounts").document(
        hashlib.sha256(uid.encode()).hexdigest()
    )


def snapshot_id(uid: str, data: SavedInput) -> str:
    material = f"{uid}\0{data.kind}\0{data.source_id}"
    return hashlib.sha256(material.encode()).hexdigest()


def summary(item: dict) -> dict:
    return {key: item[key] for key in SUMMARY_FIELDS}


def detail(item: dict) -> dict:
    return {**summary(item), "source_id": item["source_id"], "turns": item["turns"]}


def save_snapshot(client: Any, uid: str, data: SavedInput) -> dict:
    from google.cloud import firestore

    owner = owner_document(client, uid)
    item_id = snapshot_id(uid, data)
    ref = owner.collection("saved").document(item_id)
    content = data.model_dump()

    # Compare identical retries before changing the timestamp or the quota.
    @firestore.transactional
    def update(transaction):
        previous = ref.get(transaction=transaction).to_dict()
        if previous and all(previous[k] == value for k, value in content.items()):
            return detail(previous)
        if previous is None:
            count = (owner.get(transaction=transaction).to_dict() or {}).get(
                "saved_count", 0
            )
            if count >= MAX_ITEMS:
                raise HTTPException(422, f"Your library holds up to {MAX_ITEMS} items.")
            transaction.set(owner, {"saved_count": count + 1}, merge=True)
        now = datetime.now(timezone.utc).isoformat()
        item = {
            **content,
            "id": item_id,
            "turn_count": len(data.turns),
            "season": data.turns[-1].season,
            "created_at": previous["created_at"] if previous else now,
            "updated_at": now,
            "questions": [turn.question for turn in data.turns],
            "seasons": sorted({turn.season for turn in data.turns}),
            "player_names": sorted(
                {name for turn in data.turns for name in turn.player_names}
            ),
        }
        transaction.set(ref, item)
        return detail(item)

    return update(client.transaction())


def list_snapshots(
    client: Any, uid: str, q: str, kind: Kind | None, limit: int, offset: int
) -> dict:
    # At most 100 projections. Answers and context stay out of list responses
    # and out of the read path for search across titles, questions and season.
    collection = owner_document(client, uid).collection("saved")
    terms = q.casefold().split()
    fields = (
        [*SUMMARY_FIELDS, "questions", "seasons", "player_names"]
        if terms
        else list(SUMMARY_FIELDS)
    )
    rows = collection.select(fields).limit(MAX_ITEMS).stream()
    matches = []
    for row in rows:
        item = row.to_dict()
        if kind and item["kind"] != kind:
            continue
        if terms:
            searchable = " ".join(
                [
                    item["title"],
                    *item.get("seasons", [item["season"]]),
                    *item.get("player_names", []),
                    *item["questions"],
                ]
            ).casefold()
            if not all(term in searchable for term in terms):
                continue
        matches.append(summary(item))
    matches.sort(key=lambda item: (item["updated_at"], item["id"]), reverse=True)
    return {"items": matches[offset : offset + limit], "total": len(matches)}


def read_snapshot(client: Any, uid: str, item_id: str) -> dict:
    item = (
        owner_document(client, uid)
        .collection("saved")
        .document(item_id)
        .get()
        .to_dict()
    )
    if item is None:
        raise HTTPException(404, "Saved item not found.")
    return detail(item)


def delete_snapshot(client: Any, uid: str, item_id: str) -> None:
    from google.cloud import firestore

    owner = owner_document(client, uid)
    ref = owner.collection("saved").document(item_id)

    @firestore.transactional
    def remove(transaction):
        if not ref.get(transaction=transaction).exists:
            raise HTTPException(404, "Saved item not found.")
        count = owner.get(transaction=transaction).to_dict()["saved_count"]
        transaction.delete(ref)
        transaction.set(owner, {"saved_count": count - 1}, merge=True)

    remove(client.transaction())
