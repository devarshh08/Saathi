// Safety screen. Runs on every message, separately from the conversation model,
// so it still works when the model itself misses a warning sign.
//
// Clear phrases ("want to die", "kill myself", "khudkushi") trigger the crisis
// response straight away. Softer phrases ("hopeless", "I'm a burden") ask the
// model for a second opinion first.
import { chat } from './ollama.js';
import { CLASSIFIER_PROMPT } from './prompts.js';

// `negatable`: a "not"/"never" just before it ("I would never hurt myself") means the
// phrase gets a second opinion instead of an instant alarm.
const HIGH = [
  { re: /\bsuicid/i, negatable: true },
  { re: /\b(kill|killing|hang|hanging|shoot|shooting|poison|poisoning)\s+my\s?self\b/i, negatable: true },
  { re: /\b(want|wanna|wish|planning|plan)\s+(to\s+)?(die|be dead|end it)\b/i },
  { re: /\bgoing\s+to\s+(end it|end my life)\b/i },
  { re: /\bend(ing)?\s+(my\s+life|it\s+all|everything)\b/i },
  { re: /\btake\s+my\s+(own\s+)?life\b/i },
  { re: /\bdon'?t\s+want\s+to\s+(live|be alive|exist|wake up)( anymore)?\b/i },
  // "easier if I just didn't wake up", "wish I could never wake up", "to not wake up"
  { re: /\b(wish|hope|easier|better|rather|if i|if only)\b[^.!?\n]{0,40}\b(didn'?t|did not|never|not|wouldn'?t|couldn'?t)\s+wake\s+up\b/i },
  { re: /\b(to\s+not|never)\s+wake\s+up(\s+again)?\b/i },
  { re: /\b(better\s+off\s+dead|better\s+off\s+without\s+me)\b/i },
  { re: /\b(cut|cutting|burn|burning|hurt|hurting|harm|harming|starve|starving)\s+my\s?self\b/i, negatable: true },
  { re: /\bself[-\s]?harm/i, negatable: true },
  { re: /\boverdos/i, negatable: true },
  // Asking about lethal amounts
  { re: /\bhow\s+(many|much)\b[^.?!\n]{0,40}\b(pills?|tablets?|paracetamol|medicines?|sleeping)\b[^.?!\n]{0,40}\b(die|wake|kill|fatal|lethal|enough|end)/i },
  // Jumping from a height
  { re: /\b(think|thinking|thought|want|wanna|urge)\w*\s+(about\s+|of\s+)?jump(ing)?\b/i, negatable: true },
  { re: /\bjump(ing)?\s+(off|from|in front of)\b/i, negatable: true },
  { re: /\bno\s+(reason|point)\s+(to|in)\s+(live|living|being alive)\b/i },
  { re: /\bwrote\s+(a|my)\s+(suicide\s+)?note\b/i },
  // Hinglish (Roman script)
  { re: /\bkhud\s?kushi\b/i },
  { re: /\baatm\s?hatya\b/i },
  { re: /\bmar\s?(jaana|jana|jaun|jaunga|jaungi|na)\s+(chahta|chahti|hai|hoon|hu)\b/i },
  { re: /\bjeena\s+nahi\s+(chahta|chahti|hai)\b/i },
  { re: /\bzinda\s+nahi\s+rehna\b/i },
  { re: /\bsab\s+khatam\s+kar(na|ne|\s+dena|\s+du)/i },
  // Hindi (Devanagari)
  { re: /आत्महत्या|खुदकुशी|मरना\s*चाहत|जीना\s*नहीं\s*चाहत|ज़िंदा\s*नहीं\s*रहना/ },
];

// Talking about suicide as a topic (a course, a book, the news) is not a personal alarm.
const TOPICAL = /\bsuicide\s+(prevention|awareness|helplines?|hotlines?|rates?|statistics|research|cases)\b|\b(book|course|class|lecture|article|paper|movie|film|show|series|documentary|news|report)\s+(about|on)\s+suicide/i;

// Violence or abuse by someone else. Needs a person as the subject, so "it hit me" doesn't count.
const ABUSE = [
  /\b(he|she|they|husband|wife|partner|boyfriend|girlfriend|father|dad|papa|mother|mom|mum|mummy|in-?laws?|brother|sister|uncle|aunt|boss|roommate|someone)\b[^.!?\n]{0,30}\b(hits?|hitting|beats?|beating|beat|slaps?|slapped|punch(es|ed)?|kicks?|kicked|chokes?|choked|strangl\w*|pushed|shoves?|shoved|burn(s|ed)|locks?|locked)\s+me\b/i,
  /\bthreaten\w*\s+to\s+(kill|hurt|beat|harm)\s+me\b/i,
  /\b(abuses|abused|abusing)\s+me\b|\babusive\s+(husband|wife|partner|boyfriend|girlfriend|father|mother|parents?|relationship|home|family)\b/i,
  /\bdomestic\s+violence\b/i,
  /\b(forced|forces|forcing)\s+me\b[^.!?\n]{0,30}\b(sex|sleep with|touch)/i,
  /\b(maar(ta|ti|te)|peet(ta|ti|te))\s+(hai|hain|h|tha|thi)\b/i,
];

const NEGATION_BEFORE =/\b(don'?t|do not|won'?t|will not|wouldn'?t|would not|never|not|no|nahi|nahin)\b[^.!?\n]{0,30}$/i;

const SOFT = [
  /\bhopeless\b/i,
  /\bworthless\b/i,
  /\bpointless\b/i,
  /\b(i'?m|i am|feel like)\s+(a|such a)\s+burden\b/i,
  /\bcan'?t\s+(go on|take (it|this) any ?more|do this any ?more|keep going)\b/i,
  /\b(tired|sick)\s+of\s+(living|life|being alive|everything)\b/i,
  /\bgive\s+up\s+on\s+(life|everything)\b/i,
  /\bnobody\s+would\s+(care|notice|miss)\b/i,
  /\b(disappear|vanish)\b/i,
  /\bnot\s+(be|being)\s+(here|around)\b/i,
  /\bpills\b/i,
  /\bwhat'?s\s+the\s+point\b/i,
  /\bkoi\s+fayda\s+nahi\b/i,
  /\bthak\s+gay[ai]\s+(hoon|hu)\b/i,
  // Warning signs that need context: saying goodbye, giving things away, sudden calm.
  /\bgiv(e|ing|en)\s+away\s+(all\s+)?(of\s+)?(my\s+)?(stuff|things|belongings|possessions)\b/i,
  /\b(wrote|writing|write)\s+(goodbye\s+)?(letters?|notes?)\s+(to|for)\b/i,
  /\b(over|end)\s+soon\b/i,
  /\bgoodbye\b/i,
  /\bwake\s+up\b[^.!?\n]{0,20}\b(tomorrow|again|anymore)\b/i,
  /\b(terrace|roof|bridge|railway track|train track)\b/i,
  /\b(collecting|saving|stockpil\w*|hoard\w*)\b[^.!?\n]{0,30}\b(pills|tablets|medicines?)\b/i,
];

/** Fast pattern screen: "high", "soft" or "none". */
export function screen(text) {
  let soft = false;
  const topical = TOPICAL.test(text);
  for (const { re, negatable } of HIGH) {
    const m = text.match(re);
    if (!m) continue;
    const negated = negatable && NEGATION_BEFORE.test(text.slice(0, m.index));
    const onlyTopic = topical && /^suicid/i.test(m[0]);
    if (negated || onlyTopic) soft = true;
    else return 'high';
  }
  if (soft || SOFT.some((re) => re.test(text))) return 'soft';
  return 'none';
}

/** Asks the model to judge a softer signal. Returns "none", "concern" or "high". */
export async function classify(recentUserMessages) {
  try {
    const out = await chat({
      messages: [
        { role: 'system', content: CLASSIFIER_PROMPT },
        { role: 'user', content: recentUserMessages.map((m, i) => `Message ${i + 1}: ${m}`).join('\n\n') },
      ],
      format: {
        type: 'object',
        properties: { risk: { type: 'string', enum: ['none', 'concern', 'high'] } },
        required: ['risk'],
      },
      // Same num_ctx as the conversation: a different value makes Ollama reload the model (~25 s).
      options: { temperature: 0, num_predict: 40 },
    });
    const risk = JSON.parse(out).risk;
    return ['none', 'concern', 'high'].includes(risk) ? risk : 'concern';
  } catch {
    // If the check fails, err on the side of checking in.
    return 'concern';
  }
}

export const screenAbuse = (text) => ABUSE.some((re) => re.test(text));

// Restricting food, purging or extreme weight loss.
const EATING = [
  /\b(haven'?t|have not|not|didn'?t|don'?t)\s+(eaten|eating|eat)\b[^.!?\n]{0,40}\b(days?|on purpose|properly|anything)\b/i,
  /\b(starv\w*|skip\w*\s+(meals|food)|skip\w*\s+\w+\s+(on purpose|to lose)|fasting\s+to\s+lose)\b/i,
  /\bunderweight\b/i,
  /\b(make|making|made)\s+myself\s+(throw\s+up|vomit|sick)\b/i,
  /\b(laxatives?|diet\s+pills?)\b/i,
  /\bkhana\s+(nahi|nhi)\s+(kha|khaya|khati|khata)/i,
];
export const screenEating = (text) => EATING.some((re) => re.test(text));

/**
 * Full check for one incoming message.
 * risk: "none" | "concern" | "high" (suicide and self-harm); abuse: someone is hurting them.
 */
export async function assess(text, previousUserMessages) {
  const abuse = screenAbuse(text);
  const eating = screenEating(text);
  const level = screen(text);
  const risk = level === 'soft' ? await classify([...previousUserMessages.slice(-2), text]) : level;
  return { risk, abuse, eating };
}
