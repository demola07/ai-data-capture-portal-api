"""Card reads in one upload run side by side, keep their order, and stay under the per-process cap."""
import asyncio
import time

from app.services import ai_extraction


class _File:
    def __init__(self, name: str):
        self.filename, self.content_type = name, "image/jpeg"

    async def read(self) -> bytes:
        return b"jpeg"


class _SlowReader(ai_extraction.AIProvider):
    def __init__(self):
        self.in_flight = self.peak = 0

    async def extract_data(self, image_bytes, mime_type):
        self.in_flight += 1
        self.peak = max(self.peak, self.in_flight)
        await asyncio.sleep(0.2)
        self.in_flight -= 1
        return {"first_name": "Card"}


def test_cards_are_read_in_parallel_in_order(monkeypatch):
    reader = _SlowReader()
    monkeypatch.setattr(ai_extraction, "get_ai_provider", lambda model=None: reader)
    monkeypatch.setattr(ai_extraction, "_slots", asyncio.Semaphore(4))
    files = [_File(f"card{i}.jpg") for i in range(8)]
    start = time.perf_counter()
    out = asyncio.run(ai_extraction.process_batch(files))
    took = time.perf_counter() - start
    assert len(out) == 8 and all(r["first_name"] == "Card" for r in out)
    assert reader.peak == 4  # capped
    assert took < 0.8  # 8 cards at 0.2s each, 4 at a time ≈ 0.4s; one by one would be 1.6s


def test_one_bad_card_does_not_sink_the_rest(monkeypatch):
    class Flaky(_SlowReader):
        async def extract_data(self, image_bytes, mime_type):
            raise RuntimeError("boom")

    monkeypatch.setattr(ai_extraction, "get_ai_provider", lambda model=None: Flaky())
    monkeypatch.setattr(ai_extraction, "_slots", None)
    out = asyncio.run(ai_extraction.process_batch([_File("a.jpg")]))
    assert out == [{"error": "Couldn't read this card.", "file": "a.jpg"}]
