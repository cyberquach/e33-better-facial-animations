"""Script-aware emotional overtone for every voiced dialogue line, one request per conversation, on the Qwen4 server
(--provider qwen) or DeepSeek's API (--provider deepseek).

DeepSeek: the system message (instructions + script + answer format) is byte-identical in every request, so DeepSeek's
automatic context cache serves it at the cache-hit price after the first requests. The cache only persists a shared
prefix once two requests that start with it have finished, so the run goes one conversation at a time until a request
reports the script as cached (usage.prompt_cache_hit_tokens), then sends --parallel requests at once. It stops sending
if three answers in a row come back without the cache. The key is read from e33-bfa/deepseek-key. Each answer's
token use and cost (at the peak or off-peak price of the moment) go into its _meta and the log; by default it will not
start in DeepSeek's peak hours (--allow-peak to override).

Speed: the system message (instructions + the whole ~100k-token game script + answer format) is the same for every
request. It is processed once and saved as a server slot file (needs --slot-save-path). Before each conversation the
slot is restored from that file, so the server only reads the conversation itself. (Qwen4 is a hybrid recurrent model:
llama-server cannot roll its cache back to a shared prefix, so plain prompt caching re-read the whole script.)

  python3 -I overtone_run.py --out DIR [--only REGEX] [--effort low|high|off] [--limit N]

--authored FILE (authored.py's output) adds to each line the face the game's own animators set for it, as "game";
use it with --system system_v3.txt (or system_v3_fr.txt), which tells the LLM how to read that. --authored-only
keeps the run to the conversations that have such lines.

Writes DIR/<namespace>/<conversation>.json (the model's answer plus request and timing data) and DIR/progress.log.
Rerunning skips finished conversations.
"""
import argparse
import collections
import concurrent.futures as cf
import datetime
import glob
import hashlib
import json
import pathlib
import re
import sys
import threading
import time
import urllib.error
import urllib.request

import numpy as np

HERE = pathlib.Path(__file__).resolve().parent
DATA = HERE.parents[1] / "llm"  # game-derived data: not in git
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
from keys import split_key  # noqa: E402

ap = argparse.ArgumentParser()
ap.add_argument("--out", required=True)
ap.add_argument("--only", default="", help="regex on '<namespace>/<conversation>'")
ap.add_argument("--effort", default="low", choices=["off", "low", "high", "xhigh"])
ap.add_argument("--limit", type=int, default=0)
ap.add_argument("--files", default="", help="regex: only direct baked lines whose file path matches")
ap.add_argument("--provider", default="qwen", choices=["qwen", "deepseek"])
ap.add_argument("--model", default="deepseek-flash", help="DeepSeek model")
ap.add_argument("--parallel", type=int, default=32, help="DeepSeek: requests at once once the script is cached")
ap.add_argument("--allow-peak", action="store_true", help="DeepSeek: run in peak hours (double price)")
ap.add_argument("--url", default="")
ap.add_argument("--bake", default=str(pathlib.Path.home() / "workspace/e33-bfa/bake/en"))
ap.add_argument("--lines", default=str(DATA / "lines.json"))
ap.add_argument("--locres", default=str(DATA / "en-US.json"))
ap.add_argument("--script", default=str(DATA / "script2.txt"))
ap.add_argument("--system", default=str(HERE / "system_v2.txt"),
                help="system_v3.txt with --authored: it explains the game's own direction")
ap.add_argument("--authored", default="", help="authored.py's output: lines get the face the game's animators set")
ap.add_argument("--authored-only", action="store_true",
                help="only conversations in which a directed line has such a face")
ap.add_argument("--max-tokens", type=int, default=48000)
a = ap.parse_args()

DS = a.provider == "deepseek"
a.url = a.url or ("https://api.deepseek.com" if DS else "http://127.0.0.1:3001")
KEY = (HERE.parents[1] / "deepseek-key" if DS else pathlib.Path.home() / ".config/qwen4-sister/api-key").read_text().strip()
# USD per 1M tokens, off-peak (peak is double): cache hit, cache miss, output
PRICES = {"deepseek-flash": (0.003, 0.15, 0.6), "deepseek-v4-pro": (0.022, 0.66, 1.98)}


def ds_peak(now=None):
    """DeepSeek's peak: 01:00-04:00 and 06:00-10:00 UTC, Monday to Friday (Chinese holidays aside)."""
    now = now or datetime.datetime.now(datetime.timezone.utc)
    return now.weekday() < 5 and (1 <= now.hour < 4 or 6 <= now.hour < 10)
CHANNELS = ("amazement", "anger", "cheekiness", "disgust", "fear", "grief", "joy", "outofbreath", "pain", "sadness")
A2E = ("anger", "disgust", "fear", "joy", "neutral", "sadness")


CH_OBJ = {"type": "object", "properties": {c: {"type": "number"} for c in CHANNELS}, "additionalProperties": False}
SCHEMA = {"type": "object", "required": ["conversation", "placement", "lines"], "properties": {
    "conversation": {"type": "string"}, "placement": {"type": "string"},
    "lines": {"type": "array", "items": {"type": "object", "required": [
        "id", "read", "overtone", "phrases", "after", "audio_trust", "damp", "evidence", "confidence"], "properties": {
        "id": {"type": "string"}, "read": {"type": "string"}, "overtone": CH_OBJ,
        "phrases": {"type": "array", "items": {"type": "object", "required": ["text", "overtone"],
                                               "properties": {"text": {"type": "string"}, "overtone": CH_OBJ}}},
        "after": CH_OBJ, "audio_trust": {"type": "number"},
        "damp": {"type": "array", "items": {"type": "string", "enum": list(CHANNELS)}},
        "evidence": {"type": "array", "items": {"type": "string"}}, "confidence": {"type": "number"}}}}}}


def call(path, body=None, timeout=3600):
    r = urllib.request.Request(a.url + path, data=None if body is None else json.dumps(body).encode(),
                               headers={"Content-Type": "application/json", "Authorization": "Bearer " + KEY})
    for attempt in range(6):
        try:
            return json.load(urllib.request.urlopen(r, timeout=timeout))
        except urllib.error.HTTPError as e:
            if e.code in (429, 500, 502, 503, 504) and attempt < 5:
                time.sleep(5 * 2 ** attempt)
                continue
            return {"error": f"HTTP {e.code}: " + e.read().decode(errors="replace")}
        except (urllib.error.URLError, TimeoutError, ConnectionError, json.JSONDecodeError) as e:
            if attempt < 5:
                time.sleep(5 * 2 ** attempt)
                continue
            return {"error": f"{type(e).__name__}: {e}"}


# ---------------------------------------------------------------- the shared prefix
script = pathlib.Path(a.script).read_text()
system = pathlib.Path(a.system).read_text().replace("{SCRIPT}", script)
kw = {"reasoning_effort": a.effort}
out = pathlib.Path(a.out)
out.mkdir(parents=True, exist_ok=True)
log = open(out / "progress.log", "a")
LOCK = threading.Lock()


def say(msg):
    with LOCK:
        print(msg, flush=True)
        log.write(time.strftime("%H:%M:%S ") + msg + "\n")
        log.flush()


if DS:
    if ds_peak() and not a.allow_peak:
        sys.exit("DeepSeek peak hours (01-04, 06-10 UTC weekdays) cost double: run later or pass --allow-peak")
    n_prefix, slot_file = None, None
else:
    templ = call("/apply-template", {"messages": [{"role": "system", "content": system},
                                                  {"role": "user", "content": "\x00"}], "chat_template_kwargs": kw})
    prefix = templ["prompt"].split("\x00")[0]
    assert prefix.endswith("<|im_start|>user\n"), prefix[-80:]
    slot_file = f"overtone-{hashlib.sha1(prefix.encode()).hexdigest()[:10]}.bin"
    r = call("/slots/0?action=restore", {"filename": slot_file})
    if "error" in r:
        t0 = time.time()
        p = call("/completion", {"prompt": prefix, "n_predict": 0, "cache_prompt": True, "id_slot": 0})
        if "error" in p:
            sys.exit("prime failed: " + p["error"][:500])
        s = call("/slots/0?action=save", {"filename": slot_file})
        say(f"primed and saved {slot_file}: {p.get('tokens_evaluated')} tokens, {time.time() - t0:.0f}s, {s}")
    else:
        say(f"restored {slot_file}: {r}")
    n_prefix = len(call("/tokenize", {"content": prefix, "parse_special": True})["tokens"])

# ---------------------------------------------------------------- conversations
loc = json.load(open(a.locres))
lines = [l for l in json.load(open(a.lines)) if re.search(a.files, l["file"])]
script_ids = set(re.findall(r"^\[([^\]]+)\]", script, re.M))
for cs in re.findall(r"^## Cutscene (\S+)\n((?:\d+ .*\n)+)", script, re.M):
    script_ids.update(f"{cs[0]}#{n}" for n in re.findall(r"^(\d+) ", cs[1], re.M))

files_by_key = collections.defaultdict(list)
for ln in lines:
    files_by_key[(ln["ns"], ln["key"])].append(ln["file"])
authored = json.load(open(a.authored)) if a.authored else {}
if authored and '"game"' not in system:
    sys.exit("--authored needs a system prompt that explains the lines' \"game\" entry (--system system_v3.txt)")
convs = collections.OrderedDict()
for ln in sorted(lines, key=lambda l: (l["conv"], l["nn"])):
    convs.setdefault(ln["conv"], {})[(ln["ns"], ln["key"])] = ln


def a2e_summary(rel):
    z = np.load(pathlib.Path(a.bake) / (rel + ".npz"))
    p = z["a2e"].astype(float)
    mean = p.mean(0)
    runs, prev = [], None
    for row in p:  # one reading per half second, run-length encoded
        lab = f"{A2E[row.argmax()]} {row.max():.2f}"
        if runs and runs[-1][0] == lab:
            runs[-1][1] += 1
        else:
            runs.append([lab, 1])
    return {"seconds": round(float(json.loads(str(z["meta"]))["seconds"]), 1),
            "audio_mean": {A2E[i]: round(float(mean[i]), 2) for i in np.argsort(-mean)[:3] if mean[i] >= 0.02},
            "audio_per_half_second": " | ".join(f"{l} x{n}" if n > 1 else l for l, n in runs)}


def sparse(d):
    if not isinstance(d, dict):
        return {}
    return {k: round(float(v), 2) for k, v in d.items() if k in CHANNELS and isinstance(v, (int, float)) and v > 0}


def parse(text):
    t = text[text.index("{"):text.rindex("}") + 1]
    for _ in range(30):
        try:
            return json.loads(t)
        except json.JSONDecodeError as e:  # an unescaped quote closed a string early: escape it and retry
            q = t.rindex('"', 0, e.pos)
            t = t[:q] + '\\"' + t[q + 1:]
    return json.loads(t)


CS_IDS = collections.defaultdict(set)  # "1_6_3" -> {"1_6_3_ScielTheWarrior"}
for _sid in script_ids:
    if "#" in _sid:
        _cs = _sid.split("#")[0]
        CS_IDS[re.match(r"^[\d_]*\d[A-Z]?", _cs).group(0) if re.match(r"^\d", _cs) else _cs].add(_cs)


def resolve_id(e):
    """A script id the model shortened or wrapped -> the script's own id, when only one fits."""
    if e in script_ids or "#" not in e:
        return e
    cs, n = e.rsplit("#", 1)
    cs = re.sub(r"^<?cutscene\s+|>$", "", cs.strip())
    if f"{cs}#{n}" in script_ids:
        return f"{cs}#{n}"
    fits = [c for c in CS_IDS.get(cs, ()) if f"{c}#{n}" in script_ids]
    return f"{fits[0]}#{n}" if len(fits) == 1 else e


def check(ans, directed):
    """-> list of problems; cleans channel objects in place."""
    probs = []
    got = {l.get("id"): l for l in ans.get("lines", []) if isinstance(l, dict)}
    for lid, text, _k in directed:
        l = got.get(lid)
        if l is None:
            probs.append(f"missing {lid}")
            continue
        for k in ("overtone", "after"):
            l[k] = sparse(l.get(k))
        for ph in l.get("phrases") or []:
            ph["overtone"] = sparse(ph.get("overtone"))
        joined = re.sub(r"\W+", "", "".join(ph.get("text", "") for ph in l.get("phrases") or []).lower())
        if joined and joined != re.sub(r"\W+", "", text.lower()):
            probs.append(f"{lid} phrases do not cover the line")
        l["evidence"] = [resolve_id(e) for e in l.get("evidence") or [] if isinstance(e, str)]
        l["bad_evidence"] = [e for e in l["evidence"] if e not in script_ids]
    return probs


todo = [c for c in convs if re.search(a.only, c)]
if a.authored_only:
    todo = [c for c in todo if any(k in authored.get(ns, {}) for ns, k in convs[c])]
if a.limit:
    todo = todo[:a.limit]
say(f"{len(todo)} conversations, {sum(len(convs[c]) for c in todo)} directed lines, effort {a.effort}, "
    f"{a.provider}{' ' + a.model if DS else ''}")


def request(user):
    """-> (message, usage summary, seconds)"""
    msgs = [{"role": "system", "content": system}, {"role": "user", "content": user}]
    t0 = time.time()
    if DS:
        body = {"model": a.model, "messages": msgs, "max_tokens": a.max_tokens,
                "response_format": {"type": "json_object"}}
        body["thinking"] = {"type": "disabled" if a.effort == "off" else "enabled"}
        if a.effort != "off":
            body["reasoning_effort"] = {"xhigh": "max"}.get(a.effort, a.effort)
        peak = ds_peak()
        resp = call("/chat/completions", body)
        if "error" in resp:
            return resp, None, time.time() - t0
        u = resp.get("usage", {})
        hit, miss, gen = u.get("prompt_cache_hit_tokens", 0), u.get("prompt_cache_miss_tokens", 0), u.get("completion_tokens", 0)
        pr = PRICES.get(a.model)
        cost = (hit * pr[0] + miss * pr[1] + gen * pr[2]) / 1e6 * (2 if peak else 1) if pr else None
        info = {"cache_hit": hit, "cache_miss": miss, "gen_n": gen, "peak": peak, "usd": cost,
                "reasoning_n": (u.get("completion_tokens_details") or {}).get("reasoning_tokens")}
    else:
        body = {"messages": msgs, "chat_template_kwargs": kw, "id_slot": 0, "cache_prompt": True,
                "max_tokens": a.max_tokens,
                "response_format": {"type": "json_schema", "json_schema": {"name": "overtone", "schema": SCHEMA}}}
        rr = call("/slots/0?action=restore", {"filename": slot_file})
        t0 = time.time()
        resp = call("/v1/chat/completions", body)
        if "error" in resp:
            return resp, None, time.time() - t0
        tm = resp.get("timings", {})
        info = {"cache_n": tm.get("cache_n"), "prompt_n": tm.get("prompt_n"), "gen_n": tm.get("predicted_n"),
                "restore": rr}
    return resp["choices"][0]["message"], info, time.time() - t0


def run_conv(conv):
    """-> (lines directed, usage info) or None when it failed or was done already."""
    ns, cid = conv.split("/", 1)
    dest = out / ns / f"{cid}.json"
    if dest.exists():
        return None
    # the conversation as the script has it (all speakers), with the baked lines marked to direct
    ctx = []
    for k, v in loc[ns].items():
        m = None if re.search(r"_ALT\d+$", k) else split_key(k)
        if m and m[1] == cid:
            ctx.append((m[0], k, m[2], v))
    ctx.sort()
    directed, req_lines = [], []
    shared = {nn for nn, n in collections.Counter(c[0] for c in ctx).items() if n > 1}
    for nn, k, spk, v in ctx:  # several speakers can share a number (battle barks): their ids add the speaker
        e = {"id": f"{cid}_{nn:02d}" + (f"_{spk}" if nn in shared else ""), "speaker": spk, "text": v}
        game = authored.get(ns, {}).get(k)
        if game:  # the face the game's animators gave the line, voiced or not
            e["game"] = {f: game[f] for f in ("expression", "strength", "eyes") if f in game}
        if (ns, k) in convs[conv]:
            e.update(a2e_summary(files_by_key[(ns, k)][0]))
            e["direct"] = True
            directed.append((e["id"], v, k))
        req_lines.append(e)
    user = json.dumps({"conversation": cid, "table": ns, "lines": req_lines}, ensure_ascii=False)
    ans, msg, info, dt, usage = None, {}, None, 0.0, []
    for attempt in (1, 2):
        msg, info, dt = request(user)
        if info is None:
            say(f"{conv}: request error {msg['error'][:300]}")
            msg = {}
            continue
        usage.append(info)
        try:
            ans = parse(msg.get("content") or "")
            probs = check(ans, directed)
        except Exception as e:  # noqa: BLE001
            ans, probs = None, [f"unparsed: {e}"]
        if ans is not None and not any(p.startswith(("missing", "unparsed")) for p in probs):
            break
        say(f"{conv}: attempt {attempt} problems {probs[:4]}")
    if ans is None:
        (out / ns).mkdir(parents=True, exist_ok=True)
        (out / ns / f"{cid}.failed.txt").write_text(msg.get("content") or "")
        return None
    meta = {"request": json.loads(user), "problems": probs, "thinking": msg.get("reasoning_content") or "",
            "seconds": round(dt, 1), "effort": a.effort, "provider": a.provider,
            "files": {lid: files_by_key[(ns, k)] for lid, _, k in directed}, **info}
    if DS:
        meta.update(model=a.model, attempts=usage, usd=sum(u["usd"] or 0 for u in usage))
    ans["_meta"] = meta
    dest.parent.mkdir(parents=True, exist_ok=True)
    dest.write_text(json.dumps(ans, ensure_ascii=False, indent=1))
    return len(directed), meta


done_lines, done_convs, usd = 0, 0, 0.0
t_all = time.time()


def report(conv, res):
    global done_lines, done_convs, usd
    n, m = res
    done_lines += n
    done_convs += 1
    el = time.time() - t_all
    if DS:
        usd += m["usd"] or 0
        say(f"[{done_convs}/{len(todo)}] {conv}: {n} lines, {m['seconds']:.0f}s (script cached {m['cache_hit']}, "
            f"uncached {m['cache_miss']}, wrote {m['gen_n']}), {len(m['problems'])} problems, ${m['usd']:.4f}; "
            f"{done_lines / max(el, 1) * 3600:.0f} lines/h, ${usd:.3f} so far")
    else:
        say(f"[{done_convs}/{len(todo)}] {conv}: {n} lines, {m['seconds']:.0f}s (cached {m['cache_n']}/{n_prefix} "
            f"prefix, read {m['prompt_n']}, wrote {m['gen_n']}), {len(m['problems'])} problems; "
            f"{done_lines / max(el, 1) * 3600:.0f} lines/h")


todo = [c for c in todo if not (out / c.split("/", 1)[0] / (c.split("/", 1)[1] + ".json")).exists()]
queue = list(todo)
if not DS:
    for conv in queue:
        res = run_conv(conv)
        if res:
            report(conv, res)
else:
    # one at a time until the script comes back from the cache
    warm = False
    for _ in range(4):
        if not queue:
            break
        conv = queue.pop(0)
        res = run_conv(conv)
        if res:
            report(conv, res)
            if res[1]["cache_hit"] >= 0.9 * (res[1]["cache_hit"] + res[1]["cache_miss"]) - 5000:
                warm = True
                break
    if queue and not warm:
        sys.exit("the script is not being cached after 4 requests: stopped before sending the rest")
    say(f"script cached: sending {len(queue)} conversations, {a.parallel} at a time")
    misses = 0
    with cf.ThreadPoolExecutor(a.parallel) as pool:
        futs = {pool.submit(run_conv, c): c for c in queue}
        for f in cf.as_completed(futs):
            res = f.result()
            if not res:
                continue
            report(futs[f], res)
            m = res[1]
            misses = misses + 1 if m["cache_hit"] < 0.5 * (m["cache_hit"] + m["cache_miss"]) else 0
            if misses >= 3:
                say("three answers in a row without the cache: cancelling the rest (rerun to continue)")
                for g in futs:
                    g.cancel()
                break
say(f"done: {done_convs} conversations, {done_lines} lines, {time.time() - t_all:.0f}s"
    + (f", ${usd:.3f}" if DS else ""))
