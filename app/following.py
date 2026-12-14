"""Private watchlists. Player IDs identify preferences, labels are display-only."""

from typing import Any

from fastapi import HTTPException
from pydantic import Field, field_validator

from app.saved_library import InputModel, PlayerName, owner_document

MAX_PLAYERS = 8


class FollowInput(InputModel):
    player_id: int = Field(gt=0, le=2_147_483_647)
    player_name: PlayerName
    following: bool

    @field_validator("player_name")
    @classmethod
    def plain_name(cls, value: str) -> str:
        if not value.isprintable() or "<" in value or ">" in value:
            raise ValueError("Expected a plain player name.")
        return value


def _watchlist(client: Any, uid: str) -> Any:
    return owner_document(client, uid).collection("preferences").document("following")


def list_players(client: Any, uid: str) -> dict:
    return _watchlist(client, uid).get().to_dict() or {"players": []}


def set_following(client: Any, uid: str, change: FollowInput) -> dict:
    from google.cloud import firestore

    ref = _watchlist(client, uid)

    # Read and change one bounded list atomically. A retry sets the desired
    # membership instead of toggling it or overwriting other devices' changes.
    @firestore.transactional
    def update(transaction):
        data = ref.get(transaction=transaction).to_dict() or {"players": []}
        players = data["players"]
        others = [p for p in players if p["player_id"] != change.player_id]
        if (len(others) != len(players)) == change.following:
            return data
        if change.following:
            if len(others) >= MAX_PLAYERS:
                raise HTTPException(422, f"You can follow up to {MAX_PLAYERS} players.")
            others.append(change.model_dump(exclude={"following"}))
        result = {"players": others}
        transaction.set(ref, result)
        return result

    return update(client.transaction())
