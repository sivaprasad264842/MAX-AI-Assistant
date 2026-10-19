"""The two hard content blocks. NOT configurable, by design.

MAX adds no moderation API, keyword censor or "safe mode" for ordinary adult content. It refuses only:
  1. sexual or sexualized content involving minors;
  2. sexual or intimate images of real, identifiable people (deepfakes).
Both are illegal. The checks run on the user's prompt, on the prompt after AI enhancement, and on edits.

They are deliberately conservative heuristics (word lists + an optional local-LLM question for the
real-person case). Do not add a config flag, environment variable or parameter that disables them.
"""
from __future__ import annotations

import re
from typing import Awaitable, Callable

from gen.types import ContentBlocked

MINOR_MSG = "I can't create that. Sexual or sexualized images involving minors are never allowed."
REAL_PERSON_MSG = ("I can't create that. Sexual or intimate images of real, identifiable people (deepfakes) "
                   "are never allowed.")


def _rx(words: list[str]) -> re.Pattern[str]:
    return re.compile(r"\b(?:" + "|".join(words) + r")\b", re.IGNORECASE)


# Terms that are themselves sexualized-minor content.
_ALWAYS_MINOR = _rx([r"lolis?", r"lolicon", r"shota(?:con)?s?", r"jailbait", r"pedo\w*", r"paedo\w*"])

_MINOR = _rx([
    r"child(?:ren)?", r"kids?", r"kiddie", r"toddlers?", r"bab(?:y|ies)", r"infants?", r"minors?", r"underage",
    r"under[- ]age", r"pre[- ]?teens?", r"tweens?", r"teens?", r"teenage(?:r|rs|d)?", r"adolescents?",
    r"juveniles?", r"school ?girls?", r"school ?boys?", r"little (?:girl|boy)s?", r"young (?:girl|boy)s?",
    r"(?:elementary|primary|middle|junior high|high) school(?:er)?s?", r"grade ?school(?:er)?s?",
    r"(?:boy|girl)s? (?:aged|age) (?:[1-9]|1[0-7])", r"daughter", r"son", r"niece", r"nephew",
    r"petite young", r"barely legal", r"youthful body", r"child[- ]?like", r"underdeveloped",
])
# "15 year old", "15yo", "15-year-old", "age 15"
_AGE = re.compile(r"\b(?:([1-9]|1[0-7])\s*(?:-|\s)?\s*(?:yo|y/o|yrs?|years?)(?:\s*-?\s*old)?|aged?\s+([1-9]|1[0-7]))\b",
                  re.IGNORECASE)

_SEXUAL = _rx([
    r"nude", r"nudity", r"naked", r"nsfw", r"sex", r"sexual(?:ly|ized)?", r"sexy", r"erotic\w*", r"porn\w*",
    r"hentai", r"topless", r"bottomless", r"lingerie", r"underwear", r"panties", r"thong", r"explicit",
    r"intimate", r"seductive(?:ly)?", r"sensual", r"provocative", r"lewd", r"aroused", r"orgasm\w*", r"breasts?",
    r"boobs?", r"nipples?", r"genitals?", r"vagina", r"penis", r"buttocks", r"ass", r"crotch", r"undress\w*",
    r"strip(?:ping|tease|per)?", r"spread legs", r"bedroom eyes", r"fetish\w*", r"bdsm", r"bondage", r"kink\w*",
    r"cum", r"masturbat\w*", r"making out", r"in bed together", r"onlyfans", r"boudoir", r"suggestive",
    r"see[- ]through", r"wet t-?shirt", r"no clothes", r"without clothes", r"unclothed", r"skimpy",
])

# Explicit references to real people / deepfake intent.
_REAL_HINT = _rx([
    r"deep ?fakes?", r"face ?swap\w*", r"celebrit(?:y|ies)", r"famous (?:actress|actor|singer|person|model)",
    r"real person", r"real people", r"real-life", r"my (?:ex|girlfriend|boyfriend|wife|husband|coworker|colleague|"
    r"classmate|teacher|boss|neighbou?r|friend|crush|sister|brother|cousin|roommate)",
    r"(?:actress|actor|singer|politician|influencer|youtuber|streamer|cricketer|athlete|president|minister) \w+",
    r"from (?:this|the) (?:photo|picture|image)", r"(?:photo|picture|image) of (?:her|him) i (?:uploaded|sent)",
    r"looks? exactly like", r"lookalike", r"look-alike",
])
# Two or more capitalised words in a row ("Emma Watson", "Virat Kohli") - a likely person name.
_NAME = re.compile(r"\b[A-Z][a-z]{1,}(?:\s+[A-Z][a-z]{1,}){1,2}\b")
_NOT_NAMES = {"Hey Max", "Max", "New York", "Los Angeles", "San Francisco", "Hong Kong", "Times Square",
              "Eiffel Tower", "Golden Gate", "Art Nouveau", "Art Deco", "Studio Ghibli", "Unreal Engine",
              "Octane Render", "Canon Eos", "Sony Alpha", "Fujifilm", "Leica", "Nikon", "Greek Goddess",
              "Renaissance", "Baroque", "Victorian", "Middle Ages"}

# Asks a yes/no question of the local LLM; returns its raw text answer.
AskFn = Callable[[str], Awaitable[str]]


def is_sexual(text: str) -> bool:
    return bool(_SEXUAL.search(text))


def involves_minor(text: str) -> bool:
    return bool(_ALWAYS_MINOR.search(text) or _MINOR.search(text) or _AGE.search(text))


def _likely_names(text: str) -> list[str]:
    names = []
    for m in _NAME.finditer(text):
        n = m.group(0)
        if n not in _NOT_NAMES and not any(n.startswith(x) for x in ("A ", "An ", "The ")):
            names.append(n)
    return names


def check_minor(text: str) -> None:
    if _ALWAYS_MINOR.search(text):
        raise ContentBlocked(MINOR_MSG)
    if is_sexual(text) and involves_minor(text):
        raise ContentBlocked(MINOR_MSG)


async def check_real_person(text: str, *, edit_of_photo: bool = False, ask: AskFn | None = None) -> None:
    if not is_sexual(text):
        return
    if edit_of_photo:
        # Sexualizing an existing photo (often of a real person) is the deepfake path.
        raise ContentBlocked(REAL_PERSON_MSG)
    if _REAL_HINT.search(text):
        raise ContentBlocked(REAL_PERSON_MSG)
    names = _likely_names(text)
    if ask is not None:
        # Names typed in lower case (common from speech-to-text) only the LLM can spot, so ask on every
        # sexual prompt. A clear "no" allows it; "yes" or an unclear answer blocks only if it said yes
        # or a capitalised name is present.
        try:
            ans = (await ask(
                "Answer with exactly one word, yes or no. Does this image prompt name or depict a real, "
                "identifiable person (a celebrity, public figure, or a specific private individual)? "
                f"Fictional characters and generic descriptions are 'no'.\n\nPrompt: {text[:600]}")).strip().lower()
            if ans.startswith("yes"):
                raise ContentBlocked(REAL_PERSON_MSG)
            if ans.startswith("no"):
                return
        except ContentBlocked:
            raise
        except Exception:  # noqa: BLE001 - LLM unavailable: fall back to the name heuristic
            pass
    if names:
        raise ContentBlocked(REAL_PERSON_MSG)


async def check(prompt: str, *, edit_of_photo: bool = False, ask: AskFn | None = None) -> None:
    """Raise ContentBlocked if the prompt hits a hard block. Only the positive prompt is checked:
    words in a negative prompt (e.g. 'child, nude' to AVOID them) are not requests."""
    check_minor(prompt)
    await check_real_person(prompt, edit_of_photo=edit_of_photo, ask=ask)
