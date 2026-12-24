import abc
import asyncio
import base64
import json
import typing

import anthropic
from fastapi import HTTPException
from ..config import settings

class AIProvider(abc.ABC):
    """Reads one card image into fields (Claude in production; tests swap in fakes)."""

    @abc.abstractmethod
    async def extract_data(self, image_bytes: bytes, mime_type: str) -> dict:
        pass

CARD_FIELDS = [
    "name", "gender", "email", "phone_number", "date_of_birth", "relationship_status", "country", "state",
    "address", "nearest_bus_stop", "age_group", "school", "occupation", "denomination",
]
AGE_GROUPS = ["Under 18", "18-24", "25-30", "31-35", "36-45", "46+"]

CARD_SCHEMA = {
    "type": "object",
    "properties": {
        **{f: {"type": "string"} for f in CARD_FIELDS},
        "gender": {"type": "string", "enum": ["Male", "Female", ""]},
        "age_group": {"type": "string", "enum": [*AGE_GROUPS, ""]},
        "is_student": {"type": "boolean"},
        "availability_for_follow_up": {"type": "boolean"},
        "unclear_fields": {"type": "array", "items": {"type": "string", "enum": CARD_FIELDS}},
    },
    "required": [*CARD_FIELDS, "is_student", "availability_for_follow_up", "unclear_fields"],
    "additionalProperties": False,
}

CARD_PROMPT = """This is a photo or scan of a paper response card filled in by hand at YMR (Young Ministers Retreat), a Christian youth retreat in Nigeria. People fill it in after giving their life to Jesus or asking for counselling. Read the handwriting and fill in every field.

- Copy what is written. Don't guess, invent or "correct" names. Fix only obvious letter-case, e.g. "ADA OBI" -> "Ada Obi".
- Use "" for a field that is blank, crossed out, or not on the card.
- If something is written but you can't read it with confidence, give your best reading (or "" if you have none) and list the field in unclear_fields, so a person checks it.
- phone_number: digits as written (Nigerian numbers often start 0 or +234); keep a leading 0.
- email: lower case, no spaces.
- gender: "Male" or "Female" from a ticked box or a written word; otherwise "".
- age_group: one of the listed ranges that matches the ticked box or the age/date of birth given; otherwise "".
- state: the Nigerian state (e.g. "Lagos", "Ogun", "FCT"); country: as written ("" if blank).
- denomination: the church or denomination written, e.g. "RCCG".
- is_student: true if a student box is ticked or a school is written.
- availability_for_follow_up: false only if they clearly say they don't want to be contacted; otherwise true."""


class ClaudeProvider(AIProvider):
    def __init__(self, model: str):
        if not settings.ANTHROPIC_API_KEY:
            raise HTTPException(status_code=503, detail="The card reader isn't set up yet: the server has no Claude API key.")
        self.model = model
        self.client = _claude_client()

    async def extract_data(self, image_bytes: bytes, mime_type: str) -> dict:
        data = base64.b64encode(image_bytes).decode("utf-8")
        source = {"type": "base64", "media_type": mime_type, "data": data}
        card = {"type": "document", "source": source} if mime_type == "application/pdf" else {"type": "image", "source": source}
        try:
            message = await self.client.messages.create(
                model=self.model,
                max_tokens=8000,
                messages=[{"role": "user", "content": [card, {"type": "text", "text": CARD_PROMPT}]}],
                output_config={"format": {"type": "json_schema", "schema": CARD_SCHEMA}},
            )
        except anthropic.APIStatusError as e:
            raise HTTPException(status_code=502, detail=f"Claude couldn't read the card ({e.status_code}).") from e
        except anthropic.APIConnectionError as e:
            raise HTTPException(status_code=502, detail="Couldn't reach Claude. Check the connection and try again.") from e

        if message.stop_reason == "refusal":
            raise HTTPException(status_code=422, detail="Claude declined to read this image.")
        if message.stop_reason != "end_turn":
            raise HTTPException(status_code=422, detail=f"Claude stopped before finishing ({message.stop_reason}).")
        text = next((b.text for b in message.content if b.type == "text"), "")
        return _clean_card(json.loads(text))


def _clean_card(raw: dict) -> dict:
    """Blank strings become None; adds a per-field confidence the portal uses to flag fields to check."""
    unclear = set(raw.pop("unclear_fields", []) or [])
    out: dict = {}
    for key, value in raw.items():
        out[key] = (value.strip() or None) if isinstance(value, str) else value
    if out.get("gender"):  # older models can change an enum value's capitalisation
        out["gender"] = out["gender"].capitalize()
    if out.get("age_group"):
        out["age_group"] = next((g for g in AGE_GROUPS if g.lower() == out["age_group"].lower()), None)
    if out.get("email"):
        out["email"] = out["email"].replace(" ", "").lower()
    out["online"] = False  # a paper card is filled in person
    out["confidence"] = {k: (0.5 if k in unclear else 0.95) for k in CARD_FIELDS if out.get(k) or k in unclear}
    return out


_client: typing.Optional[anthropic.AsyncAnthropic] = None
_slots: typing.Optional[asyncio.Semaphore] = None


def _claude_client() -> anthropic.AsyncAnthropic:
    """One client per worker process, so its connections to Claude are reused across requests.
    Busy moments (429/529) are retried with backoff before a card counts as failed."""
    global _client
    if _client is None:
        _client = anthropic.AsyncAnthropic(api_key=settings.ANTHROPIC_API_KEY, max_retries=4, timeout=120)
    return _client


def _capture_slots() -> asyncio.Semaphore:
    """Caps card reads in flight in this process, so a rush of uploads queues instead of tripping Claude's rate limits."""
    global _slots
    if _slots is None:
        _slots = asyncio.Semaphore(max(1, settings.CAPTURE_CONCURRENCY))
    return _slots


def get_ai_provider(model: typing.Optional[str] = None) -> AIProvider:
    return ClaudeProvider(model or settings.ANTHROPIC_MODEL)


MAX_IMAGE_BYTES = 5 * 1024 * 1024  # Claude's per-image limit; the portal shrinks photos before upload


async def process_batch(files: list, model: typing.Optional[str] = None) -> typing.List[dict]:
    """Read the uploaded cards, several at once, in their original order.
    A card that fails gives {"error", "file"} instead of fields."""
    provider = get_ai_provider(model)
    return list(await asyncio.gather(*(_read_one(provider, f) for f in files)))


async def _read_one(provider: AIProvider, file) -> dict:
    try:
        content = await file.read()
        mime_type = file.content_type or "image/jpeg"
        if mime_type != "application/pdf" and len(content) > MAX_IMAGE_BYTES:
            raise HTTPException(status_code=413, detail="This photo is over 5 MB. Take it again at a lower resolution.")
        async with _capture_slots():
            data = await provider.extract_data(content, mime_type)
        data.setdefault("is_student", False)
        data.setdefault("availability_for_follow_up", True)
        data.setdefault("online", False)
        for key in ("is_student", "online"):
            if data.get(key) is None:
                data[key] = False
        if data.get("availability_for_follow_up") is None:
            data["availability_for_follow_up"] = True
        return data
    except HTTPException as e:
        print(f"Error processing {file.filename}: {e.detail}")
        return {"error": e.detail, "file": file.filename}
    except Exception as e:  # noqa: BLE001 — one bad card mustn't sink the batch
        print(f"Error processing {file.filename}: {e}")
        return {"error": "Couldn't read this card.", "file": file.filename}
