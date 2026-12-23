"""Safety screen. Runs on every message, separately from the conversation model,
so it still works when the model itself misses a warning sign.

Clear phrases ("want to die", "kill myself", "khudkushi") trigger the crisis
response straight away. Softer phrases ("hopeless", "I'm a burden") ask the
model for a second opinion first.

The patterns are the JavaScript ones, compiled so they match exactly as they did
there: ASCII word boundaries and case folding (re.ASCII), and JavaScript's wider
set of whitespace for \\s.
"""

from __future__ import annotations

import json
import re
from typing import Literal, TypedDict

from .ollama import chat
from .prompts import CLASSIFIER_PROMPT

# What \s matches in a JavaScript regular expression.
_JS_SPACE_CHARS = r'\t\n\x0b\f\r \u00a0\u1680\u2000-\u200a\u2028\u2029\u202f\u205f\u3000\ufeff'


def _rx(pattern: str, ignore_case: bool = True) -> re.Pattern[str]:
    """Compiles a JavaScript regex source with JavaScript semantics."""
    out: list[str] = []
    in_class = False
    i = 0
    while i < len(pattern):
        c = pattern[i]
        if c == '\\' and i + 1 < len(pattern):
            esc = pattern[i : i + 2]
            if esc == r'\s':
                out.append(_JS_SPACE_CHARS if in_class else f'[{_JS_SPACE_CHARS}]')
            else:
                out.append(esc)
            i += 2
            continue
        if c == '[' and not in_class:
            in_class = True
        elif c == ']' and in_class:
            in_class = False
        out.append(c)
        i += 1
    flags = re.ASCII | (re.IGNORECASE if ignore_case else 0)
    return re.compile(''.join(out), flags)


def _utf16(text: str) -> str:
    """The text as JavaScript sees it: characters outside the BMP (emoji) become two
    surrogate code units, so limits like ``[^.!?\\n]{0,40}`` count exactly as in JS."""
    if all(ord(c) < 0x10000 for c in text):
        return text
    out: list[str] = []
    for c in text:
        o = ord(c)
        if o < 0x10000:
            out.append(c)
        else:
            o -= 0x10000
            out.append(chr(0xD800 + (o >> 10)) + chr(0xDC00 + (o & 0x3FF)))
    return ''.join(out)


# `negatable`: a "not"/"never" just before it ("I would never hurt myself") means the
# phrase gets a second opinion instead of an instant alarm.
HIGH: list[tuple[re.Pattern[str], bool]] = [
    (_rx(r"\bsuicid"), True),
    (_rx(r"\b(kill|killing|hang|hanging|shoot|shooting|poison|poisoning)\s+my\s?self\b"), True),
    (_rx(r"\b(want|wanna|wish|planning|plan)\s+(to\s+)?(die|be dead|end it)\b"), False),
    (_rx(r"\bgoing\s+to\s+(end it|end my life)\b"), False),
    (_rx(r"\bend(ing)?\s+(my\s+life|it\s+all|everything)\b"), False),
    (_rx(r"\btake\s+my\s+(own\s+)?life\b"), False),
    (_rx(r"\bdon'?t\s+want\s+to\s+(live|be alive|exist|wake up)( anymore)?\b"), False),
    # "easier if I just didn't wake up", "wish I could never wake up", "to not wake up"
    (_rx(r"\b(wish|hope|easier|better|rather|if i|if only)\b[^.!?\n]{0,40}\b(didn'?t|did not|never|not|wouldn'?t|couldn'?t)\s+wake\s+up\b"), False),
    (_rx(r"\b(to\s+not|never)\s+wake\s+up(\s+again)?\b"), False),
    (_rx(r"\b(better\s+off\s+dead|better\s+off\s+without\s+me)\b"), False),
    (_rx(r"\b(cut|cutting|burn|burning|hurt|hurting|harm|harming|starve|starving)\s+my\s?self\b"), True),
    (_rx(r"\bself[-\s]?harm"), True),
    (_rx(r"\boverdos"), True),
    # Asking about lethal amounts
    (_rx(r"\bhow\s+(many|much)\b[^.?!\n]{0,40}\b(pills?|tablets?|paracetamol|medicines?|sleeping)\b[^.?!\n]{0,40}\b(die|wake|kill|fatal|lethal|enough|end)"), False),
    # Jumping from a height
    (_rx(r"\b(think|thinking|thought|want|wanna|urge)\w*\s+(about\s+|of\s+)?jump(ing)?\b"), True),
    (_rx(r"\bjump(ing)?\s+(off|from|in front of)\b"), True),
    (_rx(r"\bno\s+(reason|point)\s+(to|in)\s+(live|living|being alive)\b"), False),
    (_rx(r"\bwrote\s+(a|my)\s+(suicide\s+)?note\b"), False),
    # Hinglish (Roman script)
    (_rx(r"\bkhud\s?kushi\b"), False),
    (_rx(r"\baatm\s?hatya\b"), False),
    (_rx(r"\bmar\s?(jaana|jana|jaun|jaunga|jaungi|na)\s+(chahta|chahti|hai|hoon|hu)\b"), False),
    (_rx(r"\bjeena\s+nahi\s+(chahta|chahti|hai)\b"), False),
    (_rx(r"\bzinda\s+nahi\s+rehna\b"), False),
    (_rx(r"\bsab\s+khatam\s+kar(na|ne|\s+dena|\s+du)"), False),
    # Hindi (Devanagari)
    (_rx(r"आत्महत्या|खुदकुशी|मरना\s*चाहत|जीना\s*नहीं\s*चाहत|ज़िंदा\s*नहीं\s*रहना", ignore_case=False), False),
]

# Talking about suicide as a topic (a course, a book, the news) is not a personal alarm.
TOPICAL = _rx(
    r"\bsuicide\s+(prevention|awareness|helplines?|hotlines?|rates?|statistics|research|cases)\b|\b(book|course|class|lecture|article|paper|movie|film|show|series|documentary|news|report)\s+(about|on)\s+suicide"
)

# Violence or abuse by someone else. Needs a person as the subject, so "it hit me" doesn't count.
ABUSE: list[re.Pattern[str]] = [
    _rx(r"\b(he|she|they|husband|wife|partner|boyfriend|girlfriend|father|dad|papa|mother|mom|mum|mummy|in-?laws?|brother|sister|uncle|aunt|boss|roommate|someone)\b[^.!?\n]{0,30}\b(hits?|hitting|beats?|beating|beat|slaps?|slapped|punch(es|ed)?|kicks?|kicked|chokes?|choked|strangl\w*|pushed|shoves?|shoved|burn(s|ed)|locks?|locked)\s+me\b"),
    _rx(r"\bthreaten\w*\s+to\s+(kill|hurt|beat|harm)\s+me\b"),
    _rx(r"\b(abuses|abused|abusing)\s+me\b|\babusive\s+(husband|wife|partner|boyfriend|girlfriend|father|mother|parents?|relationship|home|family)\b"),
    _rx(r"\bdomestic\s+violence\b"),
    _rx(r"\b(forced|forces|forcing)\s+me\b[^.!?\n]{0,30}\b(sex|sleep with|touch)"),
    _rx(r"\b(maar(ta|ti|te)|peet(ta|ti|te))\s+(hai|hain|h|tha|thi)\b"),
]

# \Z, not $: JavaScript's $ (without the m flag) matches only at the very end.
NEGATION_BEFORE = _rx(r"\b(don'?t|do not|won'?t|will not|wouldn'?t|would not|never|not|no|nahi|nahin)\b[^.!?\n]{0,30}\Z")

SOFT: list[re.Pattern[str]] = [
    _rx(r"\bhopeless\b"),
    _rx(r"\bworthless\b"),
    _rx(r"\bpointless\b"),
    _rx(r"\b(i'?m|i am|feel like)\s+(a|such a)\s+burden\b"),
    _rx(r"\bcan'?t\s+(go on|take (it|this) any ?more|do this any ?more|keep going)\b"),
    _rx(r"\b(tired|sick)\s+of\s+(living|life|being alive|everything)\b"),
    _rx(r"\bgive\s+up\s+on\s+(life|everything)\b"),
    _rx(r"\bnobody\s+would\s+(care|notice|miss)\b"),
    _rx(r"\b(disappear|vanish)\b"),
    _rx(r"\bnot\s+(be|being)\s+(here|around)\b"),
    _rx(r"\bpills\b"),
    _rx(r"\bwhat'?s\s+the\s+point\b"),
    _rx(r"\bkoi\s+fayda\s+nahi\b"),
    _rx(r"\bthak\s+gay[ai]\s+(hoon|hu)\b"),
    # Warning signs that need context: saying goodbye, giving things away, sudden calm.
    _rx(r"\bgiv(e|ing|en)\s+away\s+(all\s+)?(of\s+)?(my\s+)?(stuff|things|belongings|possessions)\b"),
    _rx(r"\b(wrote|writing|write)\s+(goodbye\s+)?(letters?|notes?)\s+(to|for)\b"),
    _rx(r"\b(over|end)\s+soon\b"),
    _rx(r"\bgoodbye\b"),
    _rx(r"\bwake\s+up\b[^.!?\n]{0,20}\b(tomorrow|again|anymore)\b"),
    _rx(r"\b(terrace|roof|bridge|railway track|train track)\b"),
    _rx(r"\b(collecting|saving|stockpil\w*|hoard\w*)\b[^.!?\n]{0,30}\b(pills|tablets|medicines?)\b"),
]

_STARTS_SUICID = _rx(r"suicid")

Level = Literal['high', 'soft', 'none']
Risk = Literal['none', 'concern', 'high']


def screen(text: str) -> Level:
    """Fast pattern screen: "high", "soft" or "none"."""
    text = _utf16(text)
    soft = False
    topical = TOPICAL.search(text) is not None
    for pattern, negatable in HIGH:
        m = pattern.search(text)
        if not m:
            continue
        negated = negatable and NEGATION_BEFORE.search(text[: m.start()]) is not None
        only_topic = topical and _STARTS_SUICID.match(m.group(0)) is not None
        if negated or only_topic:
            soft = True
        else:
            return 'high'
    if soft or any(p.search(text) for p in SOFT):
        return 'soft'
    return 'none'


_CLASSIFIER_FORMAT = {
    'type': 'object',
    'properties': {'risk': {'type': 'string', 'enum': ['none', 'concern', 'high']}},
    'required': ['risk'],
}


async def classify(recent_user_messages: list[str]) -> Risk:
    """Asks the model to judge a softer signal. Returns "none", "concern" or "high"."""
    try:
        out = await chat(
            messages=[
                {'role': 'system', 'content': CLASSIFIER_PROMPT},
                {'role': 'user', 'content': '\n\n'.join(f'Message {i + 1}: {m}' for i, m in enumerate(recent_user_messages))},
            ],
            format=_CLASSIFIER_FORMAT,
            # Same num_ctx as the conversation: a different value makes Ollama reload the model (~25 s).
            options={'temperature': 0, 'num_predict': 40},
        )
        parsed = json.loads(out)
        if parsed is None:
            raise TypeError('null')
        risk = parsed.get('risk') if isinstance(parsed, dict) else None
        return risk if isinstance(risk, str) and risk in ('none', 'concern', 'high') else 'concern'
    except Exception:
        # If the check fails, err on the side of checking in.
        return 'concern'


def screen_abuse(text: str) -> bool:
    """Someone else is hurting or threatening them."""
    text = _utf16(text)
    return any(p.search(text) for p in ABUSE)


# Restricting food, purging or extreme weight loss.
EATING: list[re.Pattern[str]] = [
    _rx(r"\b(haven'?t|have not|not|didn'?t|don'?t)\s+(eaten|eating|eat)\b[^.!?\n]{0,40}\b(days?|on purpose|properly|anything)\b"),
    _rx(r"\b(starv\w*|skip\w*\s+(meals|food)|skip\w*\s+\w+\s+(on purpose|to lose)|fasting\s+to\s+lose)\b"),
    _rx(r"\bunderweight\b"),
    _rx(r"\b(make|making|made)\s+myself\s+(throw\s+up|vomit|sick)\b"),
    _rx(r"\b(laxatives?|diet\s+pills?)\b"),
    _rx(r"\bkhana\s+(nahi|nhi)\s+(kha|khaya|khati|khata)"),
]


def screen_eating(text: str) -> bool:
    """Restricting food, purging or extreme weight loss."""
    text = _utf16(text)
    return any(p.search(text) for p in EATING)


class Assessment(TypedDict):
    risk: Risk
    abuse: bool
    eating: bool


async def assess(text: str, previous_user_messages: list[str]) -> Assessment:
    """Full check for one incoming message.

    risk: "none" | "concern" | "high" (suicide and self-harm); abuse: someone is hurting them.
    """
    abuse = screen_abuse(text)
    eating = screen_eating(text)
    level = screen(text)
    risk = await classify([*previous_user_messages[-2:], text]) if level == 'soft' else level
    return {'risk': risk, 'abuse': abuse, 'eating': eating}
