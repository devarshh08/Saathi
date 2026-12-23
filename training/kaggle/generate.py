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
    ASSETS = json.loads(zlib.decompress(base64.b64decode("__ASSETS__")).decode("utf-8"))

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
