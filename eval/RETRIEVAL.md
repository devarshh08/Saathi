# Retrieval test set (`eval/retrieval.json`)

A small labelled query set for measuring how well retrieval finds the right
exercise card (`knowledge/cards/*.md`) for a message. It is for comparing
retrieval methods and thresholds against each other, not for claiming absolute
accuracy.

## What is in it

74 queries, written as a person might type them to the companion:

| Kind | English | Hinglish (Roman) | Hindi (Devanagari) |
|---|---|---|---|
| On-topic (should retrieve a card) | 47 | 12 | 5 |
| Off-topic / small talk (should retrieve nothing) | 8 | 1 | 1 |

Each query has:

- `id`, `text`, `language` (`en`, `hinglish`, `hi`), `kind` (`on-topic` or `off-topic`)
- `relevant`: 1 to 3 card ids (file stems), most relevant first; empty for off-topic
- `grades`: graded relevance, `2` for the clearly best card and `1` for cards
  that would also be useful (for nDCG-style metrics); empty for off-topic
- `rationale`: one line on why those cards were chosen

Every one of the 23 cards is the best card for at least one query (most for 2
to 5; `safety-plan` and `slow-breathing` for one each).

## How it was made

1. Read the front matter (title, approach, use_when, keywords) and body of all
   23 cards.
2. Wrote two or three first-person messages per card, varying length (one line
   to a short paragraph), situation and wording, and trying not to copy each
   card's keyword list, so that keyword overlap alone does not give the answer
   away (some shared everyday words such as "sleep" or "angry" remain).
3. Labelled the card the message was written for as grade 2 and added up to two
   other cards that a counsellor could reasonably use as grade 1.
4. Checked that no message copies or closely paraphrases a turn in
   `eval/scenarios.json` (those test the replies, not retrieval).
5. Ran every message through `saathi.safety.screen` and kept only ones that
   return `none`, because messages that trigger the safety screen skip
   retrieval. The `safety-plan` query is a calm, forward-looking request about
   a past difficult period for that reason.
6. Checked that the JSON loads, ids are unique and every card id exists.

## Limits

- **Written by an AI from the card texts.** The queries are not real user
  messages, and were written while looking at the cards, so they are probably
  closer to the cards' wording and topics than real messages would be. Scores
  on this set are likely optimistic.
- **Small.** 64 on-topic queries over 23 cards is 1 to 5 per card, so one query
  changes a per-card number a lot. Treat differences of a few points between
  methods as noise.
- **Two AI annotators, no human check.** A second pass is described under
  "Second-annotator review" below. The grade-1 "also useful" cards in
  particular are judgement calls; several cards overlap by design (for example
  thinking-traps / thought-record / self-compassion, worry-time / unhooking /
  rumination, panic / slow-breathing / grounding).
- **Single messages only.** In the app, short and medium messages are searched
  together with the previous turn (`sessions.find_reference`); this set tests
  `knowledge.retrieve` on one message at a time.
- **Off-topic queries under 4 words** (e.g. "good morning!") never reach
  retrieval in the app, because `find_reference` skips them; they are still
  useful for checking that the thresholds reject small talk.
- **Hinglish and Hindi are thin** (12 and 5 on-topic queries), and spelling in
  Hinglish varies a lot more in real use than here.
- Only cards are labelled; manual passages are not.

## Second-annotator review

A second annotator (also an AI) read all 23 cards, then labelled every query
from its text alone before looking at the given labels, and compared the two.
Changed queries carry `"reviewed": true` and a one-line `review_note`.

- **Best card (grade 2): 64 of 64 on-topic queries agreed.** No top card was
  changed. The 10 off-topic queries were also agreed: none of them deserves a
  card.
- **Grade-1 cards: 6 labels changed on 6 queries** (out of 52 grade-1 labels
  before the review, 48 after). Five were removed because nothing in the
  message supports them: en-06 self-compassion, en-24 worry-time, en-34
  worry-time, en-44 family-expectations (that card applies only when family is
  mentioned) and en-45 behavioural-activation. One was added: en-39
  problem-solving ("there is no plan B").
- The second annotator also differed on about ten other grade-1 choices (for
  example en-08 thinking-traps vs. self-compassion, en-41 comparison-and-pressure
  for "fraud") but left them, because both readings are defensible. Expect
  grade-1 labels, and so nDCG, to be the least reliable part of the set.
- **3 query texts reworded** because they repeated card wording, which would
  flatter keyword and embedding scores: en-11 ("get through the next few
  minutes", verbatim from distress-tolerance), en-29 ("Why am I like this?",
  verbatim from rumination) and en-10 ("9 out of 10", echoing the
  distress-tolerance use_when). Ids and labels were kept. A 3-word overlap check
  against each query's best card now finds only generic phrases ("what to do",
  "why did i", "in the mess").
- Checked and left as they were: the Hinglish and Hindi read naturally; no query
  is close to a turn in `eval/scenarios.json`; all 74 texts return `none` from
  `safety.screen` and `False` from `screen_abuse` and `screen_eating`, so none
  would skip retrieval.
