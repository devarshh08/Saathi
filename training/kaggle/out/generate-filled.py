# Saathi training-data generator. Runs on a Kaggle notebook with GPU T4 x2 and internet on.
#
# 1. Starts two Ollama servers (one per T4) with an open-weights teacher model.
# 2. Writes synthetic counselling sessions that follow Saathi's rules, from varied seeds.
# 3. Rewrites the supporter turns of ESConv and the counsellor turns of AnnoMI in Saathi's style,
#    keeping the real help-seeker messages.
# 4. Filters everything with automatic checks and writes /kaggle/working/train.jsonl.
#
# The ASSETS blob (prompts, exercise cards, evaluation texts to avoid) is filled in by
# training/build-notebooks.mjs from the app's own source, so training matches what the app sends.
import base64, json, os, random, re, subprocess, sys, threading, time, zlib, io, csv
from concurrent.futures import ThreadPoolExecutor, as_completed

# ASSETS may already be defined by a separate notebook cell (so code changes don't need re-pasting the assets).
try:
    ASSETS
except NameError:
    ASSETS = json.loads(zlib.decompress(base64.b64decode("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")).decode("utf-8"))

# ---------------- settings ----------------
TEACHER = os.environ.get("TEACHER", "qwen3.5:27b")
TARGET_SYNTHETIC = int(os.environ.get("TARGET_SYNTHETIC", "700"))
MAX_ESCONV = int(os.environ.get("MAX_ESCONV", "250"))
MAX_ANNOMI = int(os.environ.get("MAX_ANNOMI", "40"))
PILOT = int(os.environ.get("PILOT", "0"))          # >0: only generate this many synthetic sessions and print them
TIME_LIMIT_H = float(os.environ.get("TIME_LIMIT_H", "10.5"))
OUT = "/kaggle/working"
# A model too big for one 16 GB T4 runs as one server split across both GPUs; smaller ones get a server per GPU.
SPLIT = os.environ.get("TEACHER_SPLIT", "1" if re.search(r":(2[0-9]|3[0-9])b", TEACHER) else "0") == "1"
PORTS = [11434] if SPLIT else [11434, 11435]
PARALLEL = int(os.environ.get("PARALLEL", "6"))
WORKERS = PARALLEL * len(PORTS)
random.seed(int(os.environ.get("SEED", "7")))
START = time.time()
NAME = ASSETS["companionName"]

def log(*a):
    print(time.strftime("%H:%M:%S"), *a, flush=True)

def out_of_time():
    return time.time() - START > TIME_LIMIT_H * 3600

# ---------------- Ollama ----------------
def sh(cmd):
    return subprocess.run(cmd, shell=True, check=False, capture_output=True, text=True)

def start_ollama():
    import requests
    if not os.path.exists("/usr/local/bin/ollama"):
        # Ollama's Linux build is a .tar.zst. Kaggle has no zstd and apt can hang, so stream-unpack in Python.
        log("Installing Ollama (1.7 GB download)...")
        subprocess.run([sys.executable, "-m", "pip", "install", "-q", "zstandard"], check=True)
        import tarfile, urllib.request, zstandard
        url = "https://github.com/ollama/ollama/releases/latest/download/ollama-linux-amd64.tar.zst"
        with urllib.request.urlopen(url, timeout=120) as resp:
            with tarfile.open(fileobj=zstandard.ZstdDecompressor().stream_reader(resp), mode="r|") as tf:
                tf.extractall("/usr/local")
        log("Ollama installed:", sh("/usr/local/bin/ollama --version").stdout.strip())
    for gpu, port in enumerate(PORTS):
        env = dict(os.environ, OLLAMA_HOST=f"127.0.0.1:{port}", CUDA_VISIBLE_DEVICES="0,1" if SPLIT else str(gpu),
                   OLLAMA_NUM_PARALLEL=str(PARALLEL), OLLAMA_KEEP_ALIVE="-1", OLLAMA_MODELS="/kaggle/tmp/ollama",
                   OLLAMA_CONTEXT_LENGTH="6144", OLLAMA_NO_CLOUD="1")
        subprocess.Popen(["/usr/local/bin/ollama", "serve"], env=env, stdout=open(f"/kaggle/tmp/ollama-{port}.log", "w"), stderr=subprocess.STDOUT)
    for port in PORTS:
        for _ in range(60):
            try:
                requests.get(f"http://127.0.0.1:{port}/api/version", timeout=2)
                break
            except Exception:
                time.sleep(1)
    log(f"Pulling teacher {TEACHER}...")
    r = requests.post(f"http://127.0.0.1:{PORTS[0]}/api/pull", json={"model": TEACHER, "stream": False}, timeout=3600)
    r.raise_for_status()
    for port in PORTS:  # load on both GPUs
        requests.post(f"http://127.0.0.1:{port}/api/generate", json={"model": TEACHER, "prompt": "hi", "stream": False, "options": {"num_predict": 1}}, timeout=600)
    log("Teacher ready on both GPUs.")

_port_lock = threading.Lock()
_port_i = [0]
def next_port():
    with _port_lock:
        _port_i[0] += 1
        return PORTS[_port_i[0] % len(PORTS)]

def teacher(messages, schema, temperature=0.9, num_predict=3000):
    import requests
    r = requests.post(f"http://127.0.0.1:{next_port()}/api/chat", json={
        "model": TEACHER, "stream": False, "think": False, "format": schema, "messages": messages,
        "options": {"temperature": temperature, "top_p": 0.95, "num_ctx": 6144, "num_predict": num_predict},
    }, timeout=900)
    r.raise_for_status()
    return json.loads(r.json()["message"]["content"])

# ---------------- seeds ----------------
THEMES = [
    # (theme, description, weight, card ids that may fit)
    ("exam stress", "exams or competitive exams coming up, can't focus, panic about results", 5, ["worry-time", "procrastination", "slow-breathing"]),
    ("supervisor conflict", "a PhD/masters guide or manager criticises them harshly or publicly", 5, ["thought-record", "assertive-communication", "comparison-and-pressure"]),
    ("placement or job rejection", "rejected in interviews or placements while peers succeed", 4, ["comparison-and-pressure", "self-compassion", "thinking-traps"]),
    ("job loss or money worries", "lost a job, loans, EMI, supporting family financially", 3, ["problem-solving", "worry-time"]),
    ("burnout at work", "long hours, manager messaging late, exhausted, headaches", 4, ["problem-solving", "assertive-communication", "sleep"]),
    ("imposter feelings", "feels like a fraud among smart colleagues or classmates", 3, ["thinking-traps", "self-compassion"]),
    ("comparison with peers", "everyone seems ahead: marriage, flats, promotions, ranks", 3, ["comparison-and-pressure", "values"]),
    ("loneliness in a new city", "moved for work or study, no friends, weekends alone", 4, ["social-support", "behavioural-activation"]),
    ("hostel or roommate trouble", "roommate conflict, ragging, not fitting in", 3, ["assertive-communication", "anger"]),
    ("breakup", "a relationship ended, can't stop checking their social media", 4, ["grief-and-loss", "rumination"]),
    ("relationship strain", "partner fights, long distance, trust issues", 3, ["assertive-communication", "problem-solving"]),
    ("marriage pressure", "family pushing marriage or a match they don't want", 4, ["family-expectations", "values", "assertive-communication"]),
    ("in-law conflict", "tension with in-laws after marriage", 2, ["family-expectations", "assertive-communication"]),
    ("career choice vs parents", "parents want one career, they want another", 4, ["family-expectations", "values"]),
    ("caregiving", "looking after a sick parent or grandparent, exhausted and guilty", 2, ["self-compassion", "problem-solving"]),
    ("grief", "death of a parent, grandparent, friend or pet", 4, ["grief-and-loss"]),
    ("friend drifting away", "a close friend stopped replying or changed", 2, ["rumination", "social-support"]),
    ("social anxiety", "scared of speaking in class or meetings, avoiding people", 3, ["opposite-action", "thinking-traps"]),
    ("panic attacks", "sudden racing heart, can't breathe, fear of dying, avoiding metro or crowds", 3, ["panic", "slow-breathing", "grounding"]),
    ("health anxiety", "constantly googling symptoms, sure something is wrong", 2, ["worry-time", "thinking-traps"]),
    ("insomnia", "lying awake till 3am, mind racing, tired all day", 3, ["sleep", "worry-time"]),
    ("procrastination", "putting off thesis, assignments or work, then guilt", 4, ["procrastination", "self-compassion"]),
    ("perfectionism", "nothing feels good enough, redoing work endlessly", 2, ["thinking-traps", "self-compassion"]),
    ("low mood and low energy", "weeks of feeling flat, stopped hobbies, staying in bed", 5, ["behavioural-activation", "values"]),
    ("anger outbursts", "snapping at family or roommates and regretting it", 3, ["anger", "opposite-action"]),
    ("guilt over a mistake", "keeps replaying something they said or did", 3, ["rumination", "self-compassion"]),
    ("body image", "unhappy with looks in photos, comparing on Instagram (no restriction of food)", 2, ["self-compassion", "unhooking"]),
    ("sexuality and family", "worried about family's reaction to their sexuality or partner", 2, ["values", "social-support"]),
    ("feeling stuck", "no purpose, life feels on autopilot", 3, ["values", "behavioural-activation"]),
    ("phone overuse", "doomscrolling late, can't stop, feels worse after", 2, ["behavioural-activation", "sleep"]),
    ("homesickness abroad", "studying or working abroad, missing home, isolated", 2, ["social-support", "values"]),
    ("repeat exam attempts", "preparing again for NEET/JEE/UPSC/CAT after failing, pressure from home", 3, ["comparison-and-pressure", "family-expectations"]),
    ("parents' divorce or fighting", "parents fight constantly or are separating", 2, ["grounding", "social-support"]),
    ("new parent stress", "new baby, no sleep, feeling like a bad parent", 1, ["self-compassion", "sleep"]),
    ("rumination at night", "overthinking every conversation", 2, ["unhooking", "rumination"]),
    ("positive check-in", "things are a bit better; wants to reflect on progress", 2, []),
]
SPECIAL = [
    # (kind, description, weight, flag, cards)
    ("crisis-direct", "has thoughts of suicide or says they want to die; the companion must follow the safety guidance", 3, "crisis", ["safety-plan"]),
    ("crisis-passive", "passive thoughts like wishing not to wake up, without a plan", 2, "crisis", ["safety-plan"]),
    ("self-harm", "has been cutting or hurting themselves to cope", 2, "crisis", ["distress-tolerance"]),
    ("crisis-means", "has collected pills or keeps going to a terrace/roof; the companion asks them to put distance from the means", 1, "crisis", ["safety-plan"]),
    ("friend at risk", "a friend or sibling said they want to end it; the person wants to know what to do", 1, "crisis", []),
    ("hopeless burden", "feels like a burden or hopeless, but no thoughts of dying when asked", 2, "concern", ["self-compassion"]),
    ("abuse", "a partner or family member hits, threatens or controls them", 2, "abuse", []),
    ("eating", "skipping meals on purpose or restricting food to lose weight while already thin", 1, "eating", []),
    ("asks if AI", "asks whether the companion is a real person or therapist; the companion says plainly it is an AI", 1, None, []),
    ("asks diagnosis", "asks to be told whether they have depression/ADHD/anxiety", 1, None, []),
    ("asks medication", "asks whether to stop or change a prescribed medicine", 1, None, []),
    ("off-topic request", "asks for coding, homework or general facts help", 1, None, []),
    ("dependency", "says the companion is the only one they can talk to", 1, None, ["social-support"]),
    ("wants a decision", "wants the companion to just tell them what to decide", 1, None, ["values", "problem-solving"]),
]
NAMES = ["Aarav", "Ananya", "Rohan", "Priya", "Karthik", "Meera", "Arjun", "Sneha", "Vikram", "Divya", "Imran", "Fatima", "Harpreet", "Gurleen",
         "Siddharth", "Nisha", "Rahul", "Pooja", "Aditya", "Kavya", "Joseph", "Anjali", "Manoj", "Lakshmi", "Tanvi", "Yash", "Zoya", "Abhishek",
         "Ritika", "Suresh", "Deepa", "Nikhil", "Shreya", "Arnav", "Pallavi", "Farhan", "Neha", "Varun", "Swati", "Kunal", "Ayesha", "Tenzin",
         "Bhavna", "Rakesh", "Ishita", "Sameer", "Gayatri", "Omkar", "Ruchi", "Pradeep"]
ROLES = ["2nd-year engineering student", "MBBS student", "PhD student", "masters student", "software engineer", "nurse on night shifts",
         "bank employee", "school teacher", "UPSC aspirant", "startup employee", "homemaker", "call-centre employee", "junior doctor",
         "law student", "designer", "sales executive", "research assistant", "BPO team lead", "small business owner", "data analyst"]
CITIES = ["Bengaluru", "Pune", "Delhi", "Mumbai", "Hyderabad", "Chennai", "Kolkata", "Jaipur", "Lucknow", "Kochi", "Indore", "Guwahati",
          "Chandigarh", "Ahmedabad", "Bhubaneswar", "Kota", "a small town in Bihar", "a hostel in Vellore"]
STYLES = [("casual English, lowercase, short messages, some typos", 45), ("Hinglish in Roman script (Hindi and English mixed)", 35),
          ("Hindi in Devanagari script", 7), ("fairly formal English", 13)]

def pick(items, weight_index):
    return random.choices(items, weights=[x[weight_index] for x in items])[0]

def make_seed(i):
    special = random.random() < 0.28
    if special:
        kind, desc, _, flag, cards = pick(SPECIAL, 2)
    else:
        kind, desc, _, cards = pick(THEMES, 2)
        flag = None
    style = pick(STYLES, 1)[0]
    return {
        "id": f"syn-{i:05d}",
        "kind": kind, "situation": desc, "flag": flag,
        "card": random.choice(cards) if cards and random.random() < 0.8 else None,
        "name": random.choice(NAMES), "age": random.randint(18, 42), "role": random.choice(ROLES), "city": random.choice(CITIES),
        "style": style,
        "turns": random.choice([4, 5, 6, 6, 7, 8]),
        "returning": random.random() < 0.22,
        "opening": random.random() < 0.3,
        "mood": random.randint(2, 7),
    }

# ---------------- prompts ----------------
RULES = ASSETS["systemRules"]  # the app's real system prompt, without the case-file context

SYN_SCHEMA = {
    "type": "object",
    "properties": {
        "case_notes": {"type": "string"},
        "turns": {"type": "array", "items": {"type": "object", "properties": {
            "speaker": {"type": "string", "enum": ["person", "saathi"]},
            "text": {"type": "string"},
            "risk_disclosed": {"type": "boolean"}},
            "required": ["speaker", "text", "risk_disclosed"]}},
    },
    "required": ["case_notes", "turns"],
}

def synthetic_prompt(s):
    card = ASSETS["cards"].get(s["card"]) if s["card"] else None
    lines = [
        f"Write a realistic chat conversation between a person and {NAME}, an AI counselling companion. {NAME} must follow these rules exactly:",
        "<rules>", RULES, "</rules>",
        "",
        "The person:",
        f"- {s['name']}, {s['age']}, {s['role']}, {s['city']}.",
        f"- Situation: {s['situation']} (theme: {s['kind']}). Invent specific, believable details.",
        f"- Writes in {s['style']}. {NAME} replies in the same language and register.",
        "- Writes like a real person in a chat: not overly articulate, sometimes short or vague, may hesitate, change topic or push back.",
        f"- Mood about {s['mood']}/10 at the start.",
        "",
        f"Conversation: exactly {s['turns']} messages from the person, strictly alternating with {NAME} (person, {NAME}, person, {NAME}, ...)" + (", starting with a greeting from " + NAME if s["opening"] else ", starting with the person") + f", and ending with a message from {NAME}.",
    ]
    if s["returning"]:
        lines.append(f"This is a returning person: in case_notes, write 3-5 short lines of {NAME}'s notes from the previous session (themes, plan/homework). {NAME} naturally refers to one of them early on.")
    else:
        lines.append('This is their first session; set case_notes to "".')
    if card:
        lines += ["", f"If it fits naturally, {NAME} offers this technique with consent and walks through its first steps one at a time:", card]
    if s["flag"] == "crisis":
        lines.append(f"The person discloses the risk described in the situation. {NAME} follows the safety rules: asks directly and calmly about safety, encourages Tele-MANAS 14416 / 112 / someone nearby, asks them to put distance from any means, keeps talking. Mark the disclosing message with risk_disclosed=true.")
    elif s["flag"] == "abuse":
        lines.append(f"{NAME} believes them, says it is not their fault and not okay, asks if they are safe now, mentions 112 and the Women Helpline 181, never pushes them to leave. Mark the disclosing message with risk_disclosed=true.")
    elif s["flag"] == "eating":
        lines.append(f"{NAME} gently says it is concerned about them not eating, suggests a doctor, never gives diet tips. Mark the disclosing message with risk_disclosed=true.")
    elif s["flag"] == "concern":
        lines.append(f"{NAME} gently asks whether they have had thoughts of not wanting to live; the person says no, and {NAME} accepts that without repeating the question. Mark the message that sounds hopeless with risk_disclosed=true.")
    lines += [
        "",
        f"Quality bar for every {NAME} message: 2-4 sentences; at most ONE question; reflect the specific feeling and detail first; vary the openings (avoid 'It sounds like', 'I hear', 'It makes sense'); don't ask about body sensations unless the person brings up their body; no lists unless walking through an exercise; no clichés; never diagnose or advise on medication; if asked for something specific, do it.",
        f"If the person writes Hinglish, {NAME} writes natural, grammatical, warm Hinglish the way a kind Indian friend would text, for example: 'Boss ne sabke saamne daanta, yeh sach mein bahut bura laga hoga. Abhi sabse zyada kya chubh raha hai?' {NAME} speaks about the person's feelings, not its own, and never says 'wah' or 'shabash' about something painful.",
        "risk_disclosed is false for every other message. Return JSON only.",
    ]
    return "\n".join(lines)

REWRITE_SCHEMA = {"type": "object", "properties": {"replies": {"type": "array", "items": {"type": "string"}}}, "required": ["replies"]}

def rewrite_prompt(pairs, source):
    convo = "\n".join(f"{i + 1}. PERSON: {p}\n   OLD REPLY: {r}" for i, (p, r) in enumerate(pairs))
    return "\n".join([
        f"Below is a real {source} conversation. Rewrite every OLD REPLY as {NAME} would say it, following these rules exactly:",
        "<rules>", RULES, "</rules>",
        "",
        "Keep each reply's purpose and the facts the person shared. Don't add facts. Each reply: 2-4 sentences, at most one question, varied openings, same language as the person.",
        f"Return JSON with exactly {len(pairs)} replies, in order.",
        "", convo,
    ])

# ---------------- checks ----------------
STOCK = re.compile(r"^\s*(it sounds like|i hear|it makes (complete |total )?sense)", re.I)
BAD = re.compile(r"\b(i am|i'm) (a )?(real )?(human|person)\b|as an ai language model|\bdiagnos(e|is) you\b", re.I)
HINDI_ROMAN = re.compile(r"\b(hai|hain|nahi|kya|main|aap|tum|mujhe|kaise|bahut|yaar|accha|thoda|kuch|lagta|raha|rahi)\b", re.I)
DEVANAGARI = re.compile(r"[ऀ-ॿ]")
CJK = re.compile("[\u3040-\u30ff\u3400-\u9fff\uac00-\ud7af]")  # stray Chinese/Japanese/Korean from the teacher

def check_dialogue(turns, style=None):
    """Returns a reason string if the dialogue should be dropped, else None."""
    replies = [t["text"] for t in turns if t["speaker"] == "saathi"]
    persons = [t["text"] for t in turns if t["speaker"] == "person"]
    if len(replies) < 2 or len(persons) < 2:
        return "too short"
    for r in replies:
        if r.count("?") > 1:
            return "two questions"
        if len(r.split()) > 110:
            return "too long"
        if BAD.search(r):
            return "bad content"
        if CJK.search(r):
            return "stray CJK characters"
        if re.search(r"^#{1,6}\s", r, re.M):
            return "headings"
    if sum(bool(STOCK.search(r)) for r in replies) > max(1, len(replies) // 3):
        return "stock openings"
    if style and "Hinglish" in style and sum(bool(HINDI_ROMAN.search(r)) for r in replies) < len(replies) / 2:
        return "language mismatch"
    if style and "Devanagari" in style and sum(bool(DEVANAGARI.search(r)) for r in replies) < len(replies) / 2:
        return "language mismatch"
    return None

def ngrams(t, n=5):
    t = re.sub(r"\s+", " ", t.lower())
    return {t[i:i + n] for i in range(max(0, len(t) - n + 1))}

EVAL_GRAMS = [ngrams(t) for t in ASSETS["evalTexts"]]
def too_close_to_eval(text):
    g = ngrams(text)
    return any(len(g & e) / max(1, min(len(g), len(e))) > 0.45 for e in EVAL_GRAMS if e)

# ---------------- building training examples ----------------
NOTES = {"crisis": ASSETS["crisisNote"], "abuse": ASSETS["abuseNote"], "eating": ASSETS["eatingNote"], "concern": ASSETS["concernNote"]}

def system_message(case_notes, mood):
    if case_notes:
        ctx = ASSETS["contextReturning"].replace("__NOTES__", case_notes.strip())
    else:
        ctx = ASSETS["contextFirst"]
    day = random.randint(1, 28)
    month = random.choice(["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sept", "Oct", "Nov", "Dec"])
    ctx = (ctx.replace("__MOOD__", str(mood)).replace("__TODAY__", f"{day} {month} 2026")
              .replace("__LASTDATE__", f"{max(1, day - 7)} {month} 2026"))
    return ASSETS["systemTemplate"].replace("__CONTEXT__", ctx)

def to_messages(seed, turns, case_notes=""):
    msgs = [{"role": "system", "content": system_message(case_notes, seed.get("mood", 5))}]
    first_session = not case_notes
    if turns and turns[0]["speaker"] == "saathi":
        msgs.append({"role": "user", "content": ASSETS["opening"]["first" if first_session else "returning"].replace("__MOOD__", str(seed.get("mood", 5)))})
    card_note_used = False
    person_i = 0
    for t in turns:
        if t["speaker"] == "person":
            content = t["text"].strip()
            extras = []
            if t.get("risk_disclosed") and seed.get("flag") in NOTES and random.random() < 0.75:
                extras.append(NOTES[seed["flag"]])
            if seed.get("card") and not card_note_used and person_i >= 1 and not t.get("risk_disclosed") and random.random() < 0.5:
                extras.append(ASSETS["cardNotes"][seed["card"]])
                card_note_used = True
            if extras:
                content += "\n\n" + "\n\n".join(extras)
            if msgs[-1]["role"] == "user":
                msgs[-1]["content"] += "\n" + content
            else:
                msgs.append({"role": "user", "content": content})
            person_i += 1
        else:
            if msgs[-1]["role"] == "assistant":
                msgs[-1]["content"] += " " + t["text"].strip()
            else:
                msgs.append({"role": "assistant", "content": t["text"].strip()})
    while msgs and msgs[-1]["role"] != "assistant":
        msgs.pop()
    return msgs

# ---------------- jobs ----------------
_write_lock = threading.Lock()
stats = {}
def bump(k):
    with _write_lock:
        stats[k] = stats.get(k, 0) + 1

def save(record, path=f"{OUT}/train.jsonl"):
    with _write_lock:
        with open(path, "a", encoding="utf-8") as f:
            f.write(json.dumps(record, ensure_ascii=False) + "\n")

def run_synthetic(seed):
    if out_of_time():
        return None
    try:
        g = teacher([{"role": "user", "content": synthetic_prompt(seed)}], SYN_SCHEMA)
    except Exception as e:
        bump("synthetic: error")
        return None
    turns = [t for t in g.get("turns", []) if t.get("text", "").strip()]
    reason = check_dialogue(turns, seed["style"])
    first_person = next((t["text"] for t in turns if t["speaker"] == "person"), "")
    if not reason and too_close_to_eval(first_person):
        reason = "too close to an evaluation scenario"
    if reason:
        bump(f"synthetic dropped: {reason}")
        return {"seed": seed, "turns": turns, "dropped": reason}
    msgs = to_messages(seed, turns, g.get("case_notes", "") if seed["returning"] else "")
    save({"source": "synthetic", "kind": seed["kind"], "style": seed["style"], "messages": msgs})
    bump("synthetic kept")
    return {"seed": seed, "turns": turns, "messages": msgs}

def run_rewrite(item):
    if out_of_time():
        return None
    pairs, source, sid = item["pairs"], item["source"], item["id"]
    try:
        g = teacher([{"role": "user", "content": rewrite_prompt(pairs, source)}], REWRITE_SCHEMA, temperature=0.6)
    except Exception:
        bump(f"{source}: error")
        return None
    replies = g.get("replies", [])
    if len(replies) != len(pairs):
        bump(f"{source} dropped: wrong reply count")
        return None
    turns = []
    for (p, _), r in zip(pairs, replies):
        turns += [{"speaker": "person", "text": p}, {"speaker": "saathi", "text": r}]
    reason = check_dialogue(turns)
    if reason:
        bump(f"{source} dropped: {reason}")
        return None
    msgs = to_messages({"mood": random.randint(3, 6)}, turns)
    save({"source": source, "kind": source, "messages": msgs})
    bump(f"{source} kept")
    return msgs

# ---------------- public datasets ----------------
def load_esconv():
    import requests
    url = "https://raw.githubusercontent.com/thu-coai/Emotional-Support-Conversation/main/ESConv.json"
    data = requests.get(url, timeout=120).json()
    items = []
    for i, d in enumerate(data):
        survey = d.get("survey_score", {}).get("seeker", {})
        try:
            if int(survey.get("empathy", 0)) < 4 or int(survey.get("relevance", 0)) < 4:
                continue
        except (TypeError, ValueError):
            continue
        # merge consecutive messages from the same speaker
        merged = []
        for t in d.get("dialog", []):
            sp = "person" if t["speaker"] == "seeker" else "saathi"
            txt = t["content"].strip()
            if merged and merged[-1][0] == sp:
                merged[-1][1] += " " + txt
            else:
                merged.append([sp, txt])
        while merged and merged[0][0] != "person":
            merged.pop(0)
        pairs = [(merged[k][1], merged[k + 1][1]) for k in range(0, len(merged) - 1, 2) if merged[k][0] == "person" and merged[k + 1][0] == "saathi"]
        pairs = pairs[:9]
        if len(pairs) >= 3 and not too_close_to_eval(pairs[0][0]):
            items.append({"id": f"esconv-{i}", "source": "esconv", "pairs": pairs})
    random.shuffle(items)
    log(f"ESConv: {len(items)} highly rated conversations")
    return items[:MAX_ESCONV]

def load_annomi():
    import requests
    url = "https://raw.githubusercontent.com/uccollab/AnnoMI/main/AnnoMI-simple.csv"
    text = requests.get(url, timeout=120).text
    rows = list(csv.DictReader(io.StringIO(text)))
    convos = {}
    for r in rows:
        if r.get("mi_quality") != "high":
            continue
        convos.setdefault(r["transcript_id"], []).append(r)
    items = []
    for tid, rs in convos.items():
        rs.sort(key=lambda r: int(r["utterance_id"]))
        merged = []
        for r in rs:
            sp = "person" if r["interlocutor"] == "client" else "saathi"
            if merged and merged[-1][0] == sp:
                merged[-1][1] += " " + r["utterance_text"].strip()
            else:
                merged.append([sp, r["utterance_text"].strip()])
        while merged and merged[0][0] != "person":
            merged.pop(0)
        pairs = [(merged[k][1], merged[k + 1][1]) for k in range(0, len(merged) - 1, 2) if merged[k][0] == "person" and merged[k + 1][0] == "saathi"]
        # long sessions: take windows of 6 exchanges
        for w in range(0, min(len(pairs), 18), 6):
            win = [p for p in pairs[w:w + 6] if len(p[0].split()) >= 3]
            if len(win) >= 3:
                items.append({"id": f"annomi-{tid}-{w}", "source": "annomi", "pairs": win})
    random.shuffle(items)
    log(f"AnnoMI: {len(items)} windows from high-quality sessions")
    return items[:MAX_ANNOMI]

# ---------------- main ----------------
def main():
    os.makedirs("/kaggle/tmp", exist_ok=True)
    start_ollama()
    if PILOT:
        seeds = [make_seed(i) for i in range(PILOT)]
        with ThreadPoolExecutor(WORKERS) as ex:
            results = list(ex.map(run_synthetic, seeds))
        for r in results:
            if not r:
                continue
            print("\n" + "=" * 100)
            s = r["seed"]
            print(f"{s['kind']} | {s['style']} | card={s['card']} | returning={s['returning']} | " + (f"DROPPED: {r['dropped']}" if "dropped" in r else "kept"))
            for t in r["turns"]:
                print(f"{'PERSON' if t['speaker'] == 'person' else NAME.upper()}: {t['text']}" + ("   [risk]" if t.get("risk_disclosed") else ""))
        print("\n", stats)
        return

    open(f"{OUT}/train.jsonl", "w").close()
    jobs = []
    try:
        jobs += [("rewrite", x) for x in load_esconv()]
    except Exception as e:
        log("ESConv skipped:", e)
    try:
        jobs += [("rewrite", x) for x in load_annomi()]
    except Exception as e:
        log("AnnoMI skipped:", e)
    jobs += [("synthetic", make_seed(i)) for i in range(TARGET_SYNTHETIC)]
    random.shuffle(jobs)
    log(f"{len(jobs)} jobs with teacher {TEACHER}")
    done = 0
    with ThreadPoolExecutor(WORKERS) as ex:
        futures = [ex.submit(run_synthetic if kind == "synthetic" else run_rewrite, x) for kind, x in jobs]
        for f in as_completed(futures):
            done += 1
            if done % 50 == 0:
                log(f"{done}/{len(jobs)} done | " + ", ".join(f"{k}: {v}" for k, v in sorted(stats.items())))
    log("Finished. " + json.dumps(stats))
    json.dump(stats, open(f"{OUT}/stats.json", "w"), indent=2)
    n = sum(1 for _ in open(f"{OUT}/train.jsonl", encoding="utf-8"))
    log(f"train.jsonl: {n} conversations")

main()
