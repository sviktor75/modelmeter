"""Deterministic, versioned benchmark corpus.

The bank is fixed prose written for this project (no third-party text).
Prompts are built by seeded sentence selection so that a given target size
always yields the exact same prompt across machines and runs.
"""
from __future__ import annotations

import random

CORPUS_VERSION = "v1"
# Rough characters-per-token heuristic, only for sizing; the server-reported
# prompt_tokens value (when available) is what we actually record.
CHARS_PER_TOKEN = 4.2

_BANK = [
    "The quiet harbor held forty boats, each one tied to a different story of weather and work.",
    "A bench press counts repetitions, but it never counts the early mornings behind them.",
    "Libraries organize memory the way gardens organize seasons: slowly, and by patient rules.",
    "The train crossed three time zones without the passengers agreeing on what time it was.",
    "Engineers measure trust in small margins, and then build the next bridge on those margins.",
    "A map drawn from memory always stretches the places that mattered and shrinks the waits.",
    "The orchard keeper pruned each branch as if the tree had a firm opinion about its future.",
    "Radio static carries voices from rooms that no longer exist, which is its own archive.",
    "Some roads are paved for speed and others for scenery; the map should admit both exist.",
    "A kettle reaches the same boiling point whether or not anyone is listening for it.",
    "The cartographer labeled the blank spaces honestly, and the next expedition started there.",
    "Carpenters say wood keeps moving after it becomes furniture, remembering the weather it grew in.",
    "The lighthouse keeper logged storms in one column and visitors in a much thinner one.",
    "A city bus route is a novel told daily to different readers who each get a few pages.",
    "The clock tower was repaired by people whose names were never carved into it.",
    "Fields rotate their crops and classrooms rotate their questions; both rest something tired.",
    "The ferry captain knew the fog by smell, a skill no instrument panel ever fully replaced.",
    "Archivists digitize the fragile copies first, the way triage treats the wounded.",
    "A bakery opens before dawn so that the day can smell like something worth waking for.",
    "The telescope aims at light that left home long before the observer was born.",
    "Bridges are polite arguments between a river and a road, settled by geometry.",
    "The gardener planted shade for a street the city had not drawn yet.",
    "Every ladder is a promise about the wall it leans against, said nothing about.",
    "The ferryman counted cars, dogs, and moods, in that order, twice per crossing.",
    "A river delta is what happens when water stops arguing with the land and starts teaching it.",
    "The sign painter lettered caution slowly, so that rushing would at least read clearly.",
    "Wolves adjust their pace to the weakest hunter, a strategy most offices would fail.",
    "The observatory kept two clocks: one for the stars and one for the town's excuses.",
    "A well-dug garden fails loudly in drought, which is a kind of honest feedback.",
    "The mill wheel turned whatever the river carried, and learned to call it opportunity.",
    "Checklists are apologies to memory, and the best ones are read out loud.",
    "The tailor measured twice because fabric forgives less than people do.",
    "Rooftops are a city's quiet second floor, used mostly by pigeons and weather.",
    "The lock keeper raised paddles all day, trading water for time in small, careful loans.",
    "Hay barns smell like summers that survived long enough to be stored.",
    "The tram driver greeted the same platform every morning like a recurring question.",
    "Stone walls argue for patience; the mason argues for mortar; the field argues for drainage.",
    "The ferry schedule is a treaty between tide and commuters, broken by neither often.",
    "A print shop hums with ink decisions, most of which outlive the meetings that made them.",
    "The beekeeper inspected frames the way an editor reads: looking for what is missing.",
]


def estimate_tokens(text: str) -> int:
    return max(1, int(len(text) / CHARS_PER_TOKEN))


def build_prompt(target_tokens: int, purpose: str = "prefill") -> tuple[str, int]:
    """Return (prompt_text, estimated_tokens), deterministic per (target, purpose)."""
    seed = hash((CORPUS_VERSION, purpose, target_tokens)) & 0xFFFFFFFF
    rng = random.Random(seed)
    parts: list[str] = []
    est = 0
    while est < target_tokens:
        block = _BANK[:]
        rng.shuffle(block)
        parts.append(" ".join(block))
        est = estimate_tokens(" ".join(parts))
    text = " ".join(parts)
    # trim to a sentence boundary near the target
    approx_chars = int(target_tokens * CHARS_PER_TOKEN)
    cut = text.rfind(". ", 0, approx_chars)
    if cut > approx_chars // 2:
        text = text[: cut + 1]
    return text, estimate_tokens(text)


DECODE_SEED = (
    "Write a short, plain paragraph describing what a benchmark measures. "
    "Be factual and concise."
)
