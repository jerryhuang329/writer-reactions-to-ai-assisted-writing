#!/usr/bin/env -S uv run --script
# /// script
# requires-python = ">=3.12,<3.14"
# dependencies = ["miro_api==2.2.4"]
# ///
"""
affinity.py - turn de-identified Label Studio exports into sticky notes on a
Miro board for an affinity diagram, with a local web page per note that shows
the conversation around it.

Run `affinity.py <command> --help` for a command's options.
The steps, in order, are in affinity_guide.md in the repository.
"""

import argparse
import csv
import difflib
import html
import json
import os
import re
import sys
import tempfile
import threading
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from types import SimpleNamespace
from urllib.parse import unquote

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from geometry import ArchimedeanSpiral, cluster_blocks, session_rows

USER, AGENT = "User turn", "Agent turn"
RECOMMENDATION, ATTACHMENT, ASK_GEMINI, CANVAS = (
    "Agent recommendation", "User attachment", "Ask Gemini request", "Canvas state")
FIELDS = {
    "conversation_text": "Conversation",
    "selected_canvas_context": "Selected context",
    "attachment_details": "Attachment",
    "canvas_state": "Canvas",
}
CARD_ID = re.compile(r"\bS\d+-[UA]\d+\b")
NO_AGENT_FACE = "(start of the session: no agent output yet)"
AGENT_COLOUR = "light_blue"
SOURCE = re.compile(r"[A-Za-z0-9]+")
DEFAULT_COLOUR = "light_yellow"


# --- cards ------------------------------------------------------------------


def load_export(path):
    if not os.path.isfile(path):
        sys.exit(f"error: file not found: {path}")
    with open(path, encoding="utf-8") as f:
        tasks = json.load(f)
    if not isinstance(tasks, list) or not all(isinstance(t, dict) and "annotations" in t for t in tasks):
        sys.exit(f"error: {path} is not a Label Studio JSON export (a list of tasks with annotations).")
    return tasks


def timeline(annotation):
    """The regions of one annotation in timeline order. A region gathers every
    result that shares its ID: its labels on each timeline and its text fields."""
    found = {}
    for n, result in enumerate(annotation.get("result") or []):
        value = result.get("value")
        if not isinstance(value, dict):
            continue
        ranges = value.get("ranges") or [{}]
        timing = ranges[0] if isinstance(ranges[0], dict) else {}
        region = found.setdefault(result.get("id"), {
            "start": timing.get("start"), "end": timing.get("end"), "order": n, "labels": [], "fields": {}})
        for label in value.get("timelinelabels") or []:
            if label not in region["labels"]:
                region["labels"].append(label)
        name = FIELDS.get(result.get("from_name"))
        texts = [str(t) for t in value.get("text") or [] if str(t).strip()] if name else []
        if texts:
            region["fields"][name] = "\n".join(texts)
    regions = sorted(found.values(), key=lambda r: (r["start"] if isinstance(r["start"], (int, float))
                                                    else float("inf"), r["order"]))
    for region in regions:
        labels = region["labels"]
        region["role"] = ("user" if USER in labels or ATTACHMENT in labels
                          else "agent" if AGENT in labels or RECOMMENDATION in labels else None)
        del region["order"]
    return regions


def context_start(turns, p, blocks):
    """Index of the first turn shown before turns[p]: far enough back to cover
    the last `blocks` runs of consecutive agent turns, and every user turn
    after them. 0 when the conversation is shorter than that."""
    if blocks == 0:
        return p
    count, after_agent = 0, False
    for j in range(p - 1, -1, -1):
        agent = turns[j]["role"] == "agent"
        if agent and not after_agent:
            count += 1
        if not agent and after_agent and count == blocks:
            return j + 1
        after_agent = agent
    return 0


def shown(region, canvas):
    """A region as stored on a card, without the canvas unless asked for."""
    fields = {k: v for k, v in region["fields"].items() if canvas or k != "Canvas"}
    return {"start": region["start"], "end": region["end"], "labels": region["labels"],
            "role": region["role"], "fields": fields}


def with_canvas(turn, canvases, canvas):
    """A turn as stored on a card. With `canvas`, it carries the canvas on
    screen at that turn: its own, or the last one that started by then.
    `canvas_source` says which: "own", "carried" (no Canvas state on this
    turn, so the last one carries forward), or "none" (none recorded yet)."""
    current = shown(turn, canvas)
    if not canvas:
        return current
    current["canvas_source"] = "own" if "Canvas" in current["fields"] else "none"
    if current["canvas_source"] == "none":
        earlier = [c for c in canvases if (c["start"] or 0) <= (turn["start"] or 0)]
        if earlier:
            current["fields"]["Canvas"] = earlier[-1]["fields"]["Canvas"]
            current["canvas_source"] = "carried"
    return current


def sticky_text(text, limit):
    if limit == 0 or len(text) <= limit:
        return text
    cut = text[:limit].rsplit(None, 1)[0] if " " in text[:limit] else text[:limit]
    return cut.rstrip(" ,.;:") + " …"


def build_cards(sources, args):
    """Cards from every export as one dataset: sessions are numbered across the
    exports in the order given. Each card keeps its export and task for tracing
    it back."""
    sessions = [(source, task, annotation) for source, path in sources for task in load_export(path)
                for annotation in task.get("annotations") or []]
    cards = []
    for number, (source, task, annotation) in enumerate(sessions, start=1):
        session = f"S{number:02d}"
        regions = timeline(annotation)
        turns = [r for r in regions if r["role"]]
        canvases = [r for r in regions if "Canvas" in r["fields"]]
        n = a = 0
        for p, turn in enumerate(turns):
            before = turns[context_start(turns, p, args.context_turns):p]
            has_agent = any(t["role"] == "agent" for t in turns[:p])
            if turn["role"] == "agent":
                text = turn["fields"].get("Conversation") or turn["fields"].get("Attachment")
                if not getattr(args, "agent_turns", False) or not text:
                    continue
                a += 1
                cards.append({
                    "id": f"{session}-A{a:02d}", "role": "agent", "session": session, "source": source,
                    "task": task.get("id"), "turn": a, "ask_gemini": False, "has_prior_agent": has_agent,
                    "text": text, "sticky": sticky_text(text, args.sticky_chars),
                    "turn_region": with_canvas(turn, canvases, args.canvas),
                    "context": [shown(t, False) for t in before],
                })
                continue
            if USER not in turn["labels"] or "Conversation" not in turn["fields"]:
                continue
            if args.require_prior_agent and not has_agent:
                continue
            n += 1
            current = with_canvas(turn, canvases, args.canvas)
            text = turn["fields"]["Conversation"]
            face = text if getattr(args, "face", "user") == "user" else agent_output_before(turns, p)
            cards.append({
                "id": f"{session}-U{n:02d}", "role": "user", "session": session, "source": source,
                "task": task.get("id"), "turn": n, "ask_gemini": ASK_GEMINI in turn["labels"],
                "has_prior_agent": has_agent, "text": text, "sticky": sticky_text(face, args.sticky_chars),
                "turn_region": current, "context": [shown(t, False) for t in before],
            })
    return cards


def agent_output_before(turns, p):
    """The text of the last run of agent turns before turns[p]."""
    block = []
    for turn in reversed(turns[:p]):
        if turn["role"] == "agent":
            block.insert(0, turn)
        elif block:
            break
    texts = [t["fields"].get("Conversation") or t["fields"].get("Attachment") or "" for t in block]
    return "\n".join(t for t in texts if t) or NO_AGENT_FACE


def colours_for(cards, by):
    from api_clients import COLOURS

    if by == "none":
        return {c["id"]: DEFAULT_COLOUR for c in cards}
    if by == "role":
        return {c["id"]: AGENT_COLOUR if c.get("role") == "agent" else DEFAULT_COLOUR for c in cards}
    sessions = {}
    for c in cards:
        sessions.setdefault(c["session"], len(sessions))
    return {c["id"]: COLOURS[sessions[c["session"]] % len(COLOURS)] for c in cards}


def keep_sessions(cards, wanted):
    """Only the cards of the wanted sessions, such as ["S03"]. Session numbers
    stay as they are across the whole dataset, so IDs match other card files."""
    if not wanted:
        return cards
    wanted = [w.upper() for w in wanted]
    unknown = sorted(set(wanted) - {c["session"] for c in cards})
    if unknown:
        raise ValueError(f"no cards for session {', '.join(unknown)}")
    return [c for c in cards if c["session"] in wanted]


def parse_source(spec):
    name, sep, path = spec.partition("=")
    if not sep or not SOURCE.fullmatch(name) or not path:
        raise argparse.ArgumentTypeError(f"expected NAME=PATH with a letters-and-digits name, got {spec!r}")
    return name, path


def cards_command(args):
    names = [s for s, _ in args.sources]
    if len(set(names)) != len(names):
        sys.exit("error: each export needs its own name.")
    if os.path.exists(args.output) and not args.force:
        sys.exit(f"error: {args.output} exists; pass --force to replace it.")
    try:
        cards = keep_sessions(build_cards(args.sources, args), args.session)
    except ValueError as e:
        sys.exit(f"error: {e}")
    args.colour_by = args.colour_by or ("role" if args.agent_turns else "none")
    colours = colours_for(cards, args.colour_by)
    for c in cards:
        c["colour"] = colours[c["id"]]
    settings = {k: getattr(args, k) for k in ("context_turns", "sticky_chars", "canvas", "require_prior_agent",
                                              "face", "agent_turns", "colour_by", "session")}
    with open(args.output, "w", encoding="utf-8") as f:
        json.dump({"settings": settings, "sources": dict(args.sources), "cards": cards}, f, ensure_ascii=False,
                  indent=1)
    print(f"wrote {args.output}: {len(cards)} cards from {len({c['session'] for c in cards})} sessions")


def load_cards(path):
    if not os.path.isfile(path):
        sys.exit(f"error: file not found: {path}")
    with open(path, encoding="utf-8") as f:
        deck = json.load(f)
    if not isinstance(deck, dict) or not isinstance(deck.get("cards"), list):
        sys.exit(f"error: {path} is not a card file from `affinity.py cards`.")
    return deck


# --- key actions --------------------------------------------------------------


def sheet_command(args):
    cards = load_cards(args.cards)["cards"]
    if os.path.exists(args.output) and not args.force:
        sys.exit(f"error: {args.output} exists; pass --force to replace it.")
    with open(args.output, "w", encoding="utf-8", newline="") as f:
        w = csv.writer(f)
        w.writerow(["id", "role", "text", "action"])
        for c in cards:
            w.writerow([c["id"], c.get("role", "user"), c["text"], ""])
    print(f"wrote {args.output}: {len(cards)} rows")


TRUNCATED = "[TRUNCATED]"
# The guide's marker, also when misspelled in annotation (such as "[TRUNDATED]").
TRUNCATED_MARK = re.compile(r"\[TRUN[A-Z]*\]")


def canvas_status(card):
    region = card["turn_region"]
    source = region["canvas_source"]
    if source == "none":
        return "none yet"
    if source == "carried":
        return "carried"
    return "recorded, truncated" if TRUNCATED_MARK.search(region["fields"]["Canvas"]) else "recorded"


def canvas_command(args):
    deck = load_cards(args.cards)
    cards = deck["cards"]
    if not deck.get("settings", {}).get("canvas") or any("canvas_source" not in c["turn_region"] for c in cards):
        sys.exit("error: rebuild the card file with this version of `cards --canvas`, "
                 "so that each card records where its canvas comes from.")
    if os.path.exists(args.output) and not args.force:
        sys.exit(f"error: {args.output} exists; pass --force to replace it.")
    statuses = [canvas_status(c) for c in cards]
    with open(args.output, "w", encoding="utf-8", newline="") as f:
        w = csv.writer(f)
        w.writerow(["id", "canvas"])
        w.writerows(zip((c["id"] for c in cards), statuses))
    print(f"wrote {args.output}: {len(cards)} rows")
    for role in ("user", "agent"):
        mine = [s for c, s in zip(cards, statuses) if c.get("role", "user") == role]
        print(f"  {role} ({len(mine)}): " + ", ".join(
            f"{s}: {mine.count(s)}" for s in ("recorded", "recorded, truncated", "carried", "none yet")))


def read_actions(path):
    with open(path, encoding="utf-8-sig", newline="") as f:
        reader = csv.DictReader(f)
        if not reader.fieldnames or not {"id", "action"} <= set(reader.fieldnames):
            raise ValueError(f"{path} needs an `id` and an `action` column")
        actions = {}
        for row in reader:
            cid = (row["id"] or "").strip()
            if not cid:
                continue
            if cid in actions:
                raise ValueError(f"{cid} appears twice in {path}")
            actions[cid] = " ".join((row["action"] or "").split())
    return actions


def with_actions(deck, actions):
    """A copy of the deck whose sticky notes show each card's key action."""
    ids = [c["id"] for c in deck["cards"]]
    missing = [i for i in ids if not actions.get(i)]
    unknown = sorted(set(actions) - set(ids))
    if missing:
        raise ValueError(f"no action for {len(missing)} card(s), such as {', '.join(missing[:5])}")
    if unknown:
        raise ValueError(f"actions for cards not in the card file: {', '.join(unknown[:5])}")
    cards = [{**c, "action": actions[c["id"]], "sticky": actions[c["id"]]} for c in deck["cards"]]
    return {**deck, "settings": {**deck.get("settings", {}), "face": "action"}, "cards": cards}


def actions_command(args):
    deck = load_cards(args.cards)
    if os.path.exists(args.output) and not args.force:
        sys.exit(f"error: {args.output} exists; pass --force to replace it.")
    try:
        out = with_actions(deck, read_actions(args.sheet))
    except (OSError, ValueError) as e:
        sys.exit(f"error: {e}")
    with open(args.output, "w", encoding="utf-8") as f:
        json.dump(out, f, ensure_ascii=False, indent=1)
    print(f"wrote {args.output}: {len(out['cards'])} cards with their key action on the sticky note")


# --- full-context view -------------------------------------------------------

DIFF_CONTEXT_WORDS = 8


def canvas_change(before, after, context=DIFF_CONTEXT_WORDS):
    """What changed in the canvas, word by word: removed words as [-...-] and
    added words as {+...+}, each with up to `context` unchanged words around
    it. Nothing is shortened except the unchanged text between changes."""
    if not after.strip():
        return "(no canvas)" if not before.strip() else "(canvas cleared)"
    if before == after:
        return "(no change)"
    if not before.strip():
        return "(new canvas) " + " ".join(after.split())
    old, new = before.split(), after.split()
    parts = []
    for tag, i1, i2, j1, j2 in difflib.SequenceMatcher(None, old, new, autojunk=False).get_opcodes():
        if tag == "equal":
            continue
        lead = " ".join(old[max(0, i1 - context):i1])
        tail = " ".join(old[i2:i2 + context])
        change = (f"[-{' '.join(old[i1:i2])}-]" if i2 > i1 else "") + (f"{{+{' '.join(new[j1:j2])}+}}" if j2 > j1 else "")
        parts.append(" ".join(x for x in (f"… {lead}" if lead else "", change, f"{tail} …" if tail else "") if x))
    return "\n".join(parts) if parts else "(whitespace only)"


def context_view(cards):
    lines, previous = [], {}
    for card in cards:
        fields = card["turn_region"]["fields"]
        prior = previous.get(card["session"])
        canvas = fields.get("Canvas", "")
        lines.append(f"=== {card['id']} ({card.get('role', 'user')}){' [Ask Gemini]' if card.get('ask_gemini') else ''}")
        if prior is None:
            lines.append("BEFORE: (start of the session)")
        else:
            lines.append(f"BEFORE: {prior['id']} ({prior.get('role', 'user')}), the card above")
        lines.append(f"TEXT: {card['text']}")
        for name in ("Selected context", "Attachment"):
            if fields.get(name) and fields[name] != card["text"]:
                lines.append(f"{name.upper()}: {fields[name]}")
        if "Canvas" in fields or prior is not None:
            before = prior["turn_region"]["fields"].get("Canvas", "") if prior else ""
            lines.append(f"CANVAS CHANGE: {canvas_change(before, canvas)}")
        lines.append("")
        previous[card["session"]] = card
    return "\n".join(lines)


def context_command(args):
    deck = load_cards(args.cards)
    if not deck.get("settings", {}).get("canvas"):
        sys.exit("error: build the card file with --canvas, so that canvas changes can be shown.")
    try:
        cards = keep_sessions(deck["cards"], args.session)
    except ValueError as e:
        sys.exit(f"error: {e}")
    text = context_view(cards)
    if args.output:
        with open(args.output, "w", encoding="utf-8") as f:
            f.write(text)
        print(f"wrote {args.output}: {len(cards)} cards, {len(text)} characters")
    else:
        print(text)


# --- serve ------------------------------------------------------------------

STYLE = """
:root { --bg: #fbfaf7; --fg: #1f1f1f; --muted: #6b6b6b; --line: #e3e0d8; --user: #fff6c9; --agent: #eef3fb;
        --accent: #2f5fb3; }
@media (prefers-color-scheme: dark) {
  :root { --bg: #18181a; --fg: #e8e6e1; --muted: #9a978f; --line: #34333a; --user: #3a3520; --agent: #212a38;
          --accent: #8ab4f8; } }
body { background: var(--bg); color: var(--fg); font: 16px/1.55 -apple-system, system-ui, sans-serif;
       max-width: 46rem; margin: 0 auto; padding: 1.5rem 1rem 4rem; }
a { color: var(--accent); }
nav { display: flex; justify-content: space-between; gap: 1rem; font-size: .9rem; margin-bottom: 1rem; }
h1 { font-size: 1.3rem; margin: 0 0 .25rem; } h2 { font-size: 1rem; margin: 2rem 0 .5rem; color: var(--muted);
     text-transform: uppercase; letter-spacing: .05em; }
.meta { color: var(--muted); font-size: .85rem; }
.turn { border: 1px solid var(--line); border-radius: 8px; padding: .75rem 1rem; margin: .75rem 0; }
.turn.user { background: var(--user); } .turn.agent { background: var(--agent); }
.turn.current { border-width: 2px; border-color: var(--accent); }
.who { font-size: .8rem; font-weight: 600; color: var(--muted); margin-bottom: .25rem; }
.field { font-size: .8rem; color: var(--muted); margin-top: .5rem; }
.action { border-left: 3px solid var(--accent); padding: .25rem .75rem; margin: .75rem 0 0; }
.text { white-space: pre-wrap; overflow-wrap: anywhere; }
ul.index { list-style: none; padding: 0; } ul.index li { padding: .4rem 0; border-bottom: 1px solid var(--line); }
"""


def esc(text):
    return html.escape(str(text), quote=True)


def page(title, body):
    return (f"<!doctype html><html lang='en'><head><meta charset='utf-8'>"
            f"<meta name='viewport' content='width=device-width, initial-scale=1'><title>{esc(title)}</title>"
            f"<style>{STYLE}</style></head><body>{body}</body></html>")


def render_region(region, current=False):
    who = "User" if region["role"] == "user" else "Agent"
    extra = [lab for lab in region["labels"] if lab not in (USER, AGENT, CANVAS)]
    parts = [f"<div class='turn {region['role']}{' current' if current else ''}'>",
             f"<div class='who'>{who}{' · ' + esc(', '.join(extra)) if extra else ''}</div>"]
    for name, text in region["fields"].items():
        if name != "Conversation" or len(region["fields"]) > 1:
            parts.append(f"<div class='field'>{esc(name)}</div>")
        parts.append(f"<div class='text'>{esc(text)}</div>")
    parts.append("</div>")
    return "".join(parts)


def render_canvas_before(prior):
    if prior is None:
        return "<div class='field'>Canvas before this turn</div><p class='meta'>Start of the session.</p>"
    canvas = prior["turn_region"]["fields"].get("Canvas")
    if not canvas:
        return "<div class='field'>Canvas before this turn</div><p class='meta'>No canvas yet.</p>"
    return (f"<div class='turn {prior.get('role', 'user')}'><div class='who'>Canvas before this turn,"
            f" at {esc(prior['id'])}</div><div class='text'>{esc(canvas)}</div></div>")


def render_card(card, prev_id, next_id, prior=None):
    """A card's page. `prior` is the card before it in the same session, whose
    canvas is shown under Before when the card file has canvases."""
    def link(cid, label):
        return f"<a href='/card/{esc(cid)}'>{label}</a>" if cid else "<span></span>"

    before = "".join(render_region(r) for r in card["context"]) or "<p class='meta'>Nothing earlier.</p>"
    if "canvas_source" in card["turn_region"]:
        before += render_canvas_before(prior)
    body = (f"<nav>{link(prev_id, '← previous')}<a href='/'>all cards</a>{link(next_id, 'next →')}</nav>"
            f"<h1>{esc(card['id'])}</h1>"
            f"<div class='meta'>Session {esc(card['session'])}, {card.get('role', 'user')} turn {card['turn']}"
            f"{', Ask Gemini' if card['ask_gemini'] else ''}</div>"
            + (f"<p class='action'><span class='meta'>Key action</span><br>{action_html(card['action'])}</p>"
               if card.get("action") else "") +
            f"<h2>Before</h2>{before}<h2>This turn</h2>{render_region(card['turn_region'], current=True)}")
    return page(card["id"], body)


def render_index(cards):
    items = "".join(f"<li><a href='/card/{esc(c['id'])}'>{esc(c['id'])}</a> "
                    f"<span class='meta'>{esc(c.get('action') or c['text'][:90])}</span></li>" for c in cards)
    return page("Cards", f"<h1>Cards</h1><p class='meta'>{len(cards)} cards</p><ul class='index'>{items}</ul>")


def make_handler(cards):
    by_id = {c["id"]: i for i, c in enumerate(cards)}

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            path = unquote(self.path.split("?", 1)[0]).rstrip("/") or "/"
            if path == "/":
                return self.send(200, render_index(cards))
            if path.startswith("/card/") and path[6:] in by_id:
                i = by_id[path[6:]]
                prev_id = cards[i - 1]["id"] if i > 0 else None
                next_id = cards[i + 1]["id"] if i + 1 < len(cards) else None
                prior = cards[i - 1] if i > 0 and cards[i - 1]["session"] == cards[i]["session"] else None
                return self.send(200, render_card(cards[i], prev_id, next_id, prior))
            return self.send(404, page("Not found", "<h1>No such card</h1><p><a href='/'>All cards</a></p>"))

        def send(self, status, body):
            data = body.encode("utf-8")
            self.send_response(status)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def log_message(self, *args):
            pass

    return Handler


def serve_command(args):
    cards = load_cards(args.cards)["cards"]
    server = ThreadingHTTPServer((args.host, args.port), make_handler(cards))
    print(f"serving {len(cards)} cards at http://{args.host}:{args.port}/  (Ctrl+C to stop)")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass


# --- push -------------------------------------------------------------------


ACTION_VERB = re.compile(r"^([^:\n]{1,30}):\s*(.*)$", re.DOTALL)


def action_html(action):
    """A key action such as "Request: check spelling", with the verb in bold."""
    m = ACTION_VERB.match(action)
    return f"<strong>{esc(m[1])}:</strong> {esc(m[2])}" if m else esc(action)


def sticky_content(card, base_url, link):
    url = f"{base_url.rstrip('/')}/card/{card['id']}"
    if card.get("action"):
        text = f"<p>{action_html(card['action'])}</p>"
    else:
        text = "".join(f"<p>{esc(line)}</p>" for line in card["sticky"].splitlines() if line.strip())
    tail = (f"<p><a href=\"{esc(url)}\">{esc(card['id'])}</a></p>" if link == "html"
            else f"<p>{esc(card['id'])} {esc(url)}</p>")
    return text + tail


def ids_on_board(board):
    found = set()
    for _, data, _, _ in board.get_stickies():
        found.update(CARD_ID.findall(html.unescape(getattr(data, "content", "") or "")))
    return found


def clusters_of(cards):
    """Cards grouped by the verb of their key action, largest group first;
    within a group, cards keep their order."""
    groups = {}
    for c in cards:
        m = ACTION_VERB.match(c.get("action") or "")
        if not m:
            raise ValueError(f"{c['id']} has no key action in the `Verb: phrase` form; the clusters layout needs "
                             f"a card file from `affinity.py actions`")
        groups.setdefault(m[1].strip(), []).append(c)
    return dict(sorted(groups.items(), key=lambda g: -len(g[1])))


def cluster_title(verb, count):
    """A frame title such as "Request - 61 notes". Miro once blocked a frame
    titled with a number in brackets, such as "Prompt (9)", probably because a
    filter on its side read it as a script call, so the title avoids brackets."""
    return f"{verb} - {count} note{'' if count == 1 else 's'}"


def refusal_message(status, reason, body, limit=500):
    body = str(body or "").strip()
    blocked = status == 403 and "blocked" in body.lower()
    message = f"error: Miro refused a request ({status} {reason})"
    if blocked:
        message += ("; its response says the request was blocked. Notes added so far stay on the board. "
                    "Run the same command again; it skips notes already on the board.")
    else:
        message += "."
    if body:
        message += "\nMiro's response: " + (body[:limit] + " ..." if len(body) > limit else body)
    return message


def push_clusters(board, cards, todo, args, say):
    """Add the cards in `todo` into one frame per key-action verb, titled with
    the verb and its number of notes. Frames already on the board are reused;
    one with an older "Verb (n)" title is renamed."""
    groups = clusters_of(cards)
    blocks = cluster_blocks({verb: len(members) for verb, members in groups.items()}, spacing=args.spacing)
    frames = board.frames()
    pending = {c["id"] for c in todo}
    added = []
    for verb, members in groups.items():
        block = blocks[verb]
        title, legacy = cluster_title(verb, len(members)), f"{verb} ({len(members)})"
        if title not in frames and legacy in frames:
            board.rename_frame(frames[legacy], title)
            frames[title] = frames.pop(legacy)
            say(f"renamed frame `{legacy}` to `{title}`", flush=True)
        if any(c["id"] in pending for c in members) and title not in frames:
            frames[title] = board.add_frame(title, x=round(block.centre.x), y=round(block.centre.y),
                                            width=round(block.width), height=round(block.height)).id
        for slot, card in zip(block.slots, members, strict=True):
            if card["id"] not in pending:
                continue
            board.add_sticky(sticky_content(card, args.base_url, args.link), card.get("colour", DEFAULT_COLOUR),
                             x=round(slot.x), y=round(slot.y), parent=frames[title])
            added.append(card)
            say(f"added {len(added)} of {len(todo)}: {card['id']} ({verb})", flush=True)
    return added


def push_cards(board, cards, args):
    """Add the cards not yet on the board, continuing the spiral after the
    notes already there. Returns (added, already there)."""
    say = print if getattr(args, "progress", False) else (lambda *_, **__: None)
    say("checking which cards are already on the board ...", flush=True)
    existing = ids_on_board(board)
    todo = [c for c in cards if c["id"] not in existing]
    if args.limit:
        todo = todo[:args.limit]
    if args.dry_run:
        return todo, existing
    if getattr(args, "layout", "spiral") == "clusters":
        return push_clusters(board, cards, todo, args, say), existing
    if getattr(args, "layout", "spiral") == "sessions":
        # Fixed positions from the whole deck, so that a later push fills the gaps.
        counts = {}
        for c in cards:
            counts[c["session"]] = counts.get(c["session"], 0) + 1
        grid = session_rows(counts, spacing=args.spacing)
        index = {c["id"]: (c["session"], sum(1 for d in cards[:i] if d["session"] == c["session"]))
                 for i, c in enumerate(cards)}
        spiral = iter([grid[index[c["id"]]] for c in todo])
    else:
        spiral = ArchimedeanSpiral(spacing=args.spacing).skip(len(existing))
    added = []
    for card, _ in zip(todo, board.add_stickies((sticky_content(c, args.base_url, args.link) for c in todo),
                                                (c.get("colour", DEFAULT_COLOUR) for c in todo), spiral),
                       strict=True):
        added.append(card)
        say(f"added {len(added)} of {len(todo)}: {card['id']}", flush=True)
    return added, existing


def push_command(args):
    cards = load_cards(args.cards)["cards"]
    if args.layout == "clusters":
        try:
            clusters_of(cards)
        except ValueError as e:
            sys.exit(f"error: {e}")
    token = os.environ.get("MIRO_ACCESS_TOKEN")
    if not token:
        sys.exit("error: set MIRO_ACCESS_TOKEN to the board's access token.")
    from api_clients import MiroBoard
    from miro_api.exceptions import ApiException

    print(f"looking for the board `{args.board}` ...", flush=True)
    board = MiroBoard(token, args.board)
    args.progress = True
    try:
        added, existing = push_cards(board, cards, args)
    except ApiException as e:
        sys.exit(refusal_message(e.status, e.reason, e.body))
    verb = "would add" if args.dry_run else "added"
    print(f"{board.name}: {len(existing)} cards already on the board, {verb} {len(added)}, "
          f"{len(cards) - len(existing) - len(added)} left")


# --- self-test --------------------------------------------------------------


def synthetic_export():
    """An invented export shaped like a de-identified one."""

    def region(rid, start, end, from_name, **value):
        kind = "textarea" if "text" in value else "timelinelabels"
        return {"id": rid, "from_name": from_name, "to_name": "video", "type": kind,
                "value": {"ranges": [{"start": start, "end": end}], **value}}

    def turn(rid, start, label, text, canvas=None):
        out = [region(rid, start, start + 9, "conversation_timeline", timelinelabels=[label]),
               region(rid, start, start + 9, "conversation_text", text=[text])]
        if canvas:
            out += [region(rid, start, start + 9, "canvas_timeline", timelinelabels=[CANVAS]),
                    region(rid, start, start + 9, "canvas_state", text=[canvas])]
        return out

    task1 = [
        *turn("a4", 400, AGENT, "Here is a revised thesis for [Name 1]."),
        *turn("a1", 10, USER, "Help me start an essay about cars.", canvas="Draft v1"),
        *turn("a2", 100, AGENT, "Sure. What is your main argument?"),
        *turn("a3", 200, USER, "Cars are <b>bad</b> & loud.", canvas="Draft v2"),
        *turn("a3b", 250, USER, "Also, make it shorter please " + "very " * 80 + "short."),
        region("a5", 500, 509, "conversation_timeline", timelinelabels=[USER, ASK_GEMINI]),
        region("a5", 500, 509, "conversation_text", text=["Rewrite this sentence."]),
        region("a5", 500, 509, "selected_canvas_context", text=["Cars are bad."]),
        region("a6", 600, 609, "attachment_timeline", timelinelabels=[RECOMMENDATION]),
        region("a6", 600, 609, "attachment_details", text=["[Video 1]"]),
        region("c1", 700, 1000, "canvas_timeline", timelinelabels=[CANVAS]),
        region("c1", 700, 1000, "canvas_state", text=["Draft v3"]),
        *turn("a7", 800, USER, "Thanks!"),
        region("a8", 900, 909, "attachment_timeline", timelinelabels=[ATTACHMENT]),
        region("a8", 900, 909, "attachment_details", text=["[Name 1]_notes.pdf"]),
    ]
    task2 = [*turn("b1", 5, AGENT, "Welcome back."), *turn("b2", 20, USER, "")]
    return [{"id": 1, "annotations": [{"id": 9, "result": task1}]},
            {"id": 2, "annotations": [{"id": 10, "result": task2}]}]


class FakeApi:
    """Stands in for MiroApi: records created stickies, never uses the network."""

    def __init__(self, names=("affinity-test",)):
        self.boards = [type("Board", (), {"name": n, "id": f"id-{i}"})() for i, n in enumerate(names)]
        self.items = []

    def get_all_boards(self, query=None):
        return iter(self.boards)

    def get_items(self, board_id, limit=None, type=None, cursor=None, **_):
        """Pages of two items, to exercise cursor paging. Like Miro may, the
        last page carries an empty cursor rather than none."""
        items = [i for i in self.items if type is None or i.kind == type]
        start = int(cursor or 0)
        page = items[start:start + 2]
        more = start + 2 < len(items)
        return SimpleNamespace(data=page, cursor=str(start + 2) if more else "")

    def create_sticky_note_item(self, board_id, request, **_):
        return self._add("sticky_note", request, getattr(request, "parent", None))

    def create_frame_item(self, board_id, request, **_):
        return self._add("frame", request, None)

    def update_frame_item(self, board_id, item_id, request, **_):
        item = next(i for i in self.items if i.id == item_id)
        item.data = SimpleNamespace(title=request.data.title)
        return item

    def _add(self, kind, request, parent):
        item = SimpleNamespace(id=str(len(self.items)), kind=kind, data=request.data, parent=parent,
                               position=request.position, geometry=getattr(request, "geometry", None))
        self.items.append(item)
        return item


def self_test(_args):
    from api_clients import MiroBoard

    failures = []

    def expect(name, condition):
        print(("ok    " if condition else "FAIL  ") + name)
        if not condition:
            failures.append(name)

    tmp = tempfile.mkdtemp()
    export = os.path.join(tmp, "export.json")
    with open(export, "w", encoding="utf-8") as f:
        json.dump(synthetic_export(), f)

    def build(**overrides):
        settings = {"context_turns": 1, "sticky_chars": 120, "canvas": False, "require_prior_agent": False,
                    "colour_by": "none"} | overrides
        return {f"U{c['turn']:02d}": c for c in build_cards([("JH", export)], argparse.Namespace(**settings))}

    cards = build()
    expect("one card per non-empty user turn, in timeline order",
           list(cards) == ["U01", "U02", "U03", "U04", "U05"])
    expect("first turn has no context", cards["U01"]["context"] == [] and not cards["U01"]["has_prior_agent"])
    expect("context is the agent turn before",
           [r["fields"]["Conversation"] for r in cards["U02"]["context"]]
           == ["Sure. What is your main argument?"])
    expect("a second user turn in a row also sees the agent turn and the first",
           len(cards["U03"]["context"]) == 2 and cards["U03"]["context"][0]["role"] == "agent")
    expect("Ask Gemini card keeps its selected context",
           cards["U04"]["ask_gemini"]
           and cards["U04"]["turn_region"]["fields"]["Selected context"] == "Cars are bad.")
    expect("a recommendation counts as agent output",
           cards["U05"]["context"][-1]["labels"] == [RECOMMENDATION])
    expect("canvas is left out by default", all("Canvas" not in c["turn_region"]["fields"] for c in cards.values()))
    expect("long sticky text is shortened, full text kept",
           len(cards["U03"]["sticky"]) <= 122 and cards["U03"]["text"].endswith("short."))
    deep = build(context_turns=2)
    expect("two agent blocks of context", [r["role"] for r in deep["U04"]["context"]]
           == ["agent", "user", "user", "agent"])
    expect("zero context turns", all(c["context"] == [] for c in build(context_turns=0).values()))
    with_canvas = build(canvas=True)
    expect("canvas on request, own or the one on screen",
           with_canvas["U02"]["turn_region"]["fields"]["Canvas"] == "Draft v2"
           and with_canvas["U05"]["turn_region"]["fields"]["Canvas"] == "Draft v3")
    later = build(require_prior_agent=True)
    expect("require a prior agent turn", len(later) == 4 and later["U01"]["text"].startswith("Cars are"))

    settings = argparse.Namespace(context_turns=1, sticky_chars=120, canvas=False, require_prior_agent=False)
    merged = build_cards([("JH", export), ("HX", export)], settings)
    expect("two exports make one dataset with unique IDs that hide the export",
           len({c["id"] for c in merged}) == len(merged) == 10 and len({c["session"] for c in merged}) == 2
           and all(CARD_ID.fullmatch(c["id"]) for c in merged)
           and not any("JH" in render_card(c, None, None) or "HX" in render_card(c, None, None) for c in merged))
    expect("rebuilding gives the same IDs",
           [c["id"] for c in build_cards([("JH", export), ("HX", export)], settings)] == [c["id"] for c in merged])
    expect("each card can be traced back to its export", {c["source"] for c in merged} == {"JH", "HX"})
    last = merged[-1]["session"]
    only = keep_sessions(merged, [last.lower()])
    expect("one session on its own keeps its IDs", last != "S01" and {c["session"] for c in only} == {last}
           and [c["id"] for c in only] == [c["id"] for c in merged if c["session"] == last])
    expect("all sessions when none is chosen", keep_sessions(merged, None) == merged)

    deck_path, sheet_path = os.path.join(tmp, "deck.json"), os.path.join(tmp, "sheet.csv")
    with open(deck_path, "w", encoding="utf-8") as f:
        json.dump({"settings": {}, "sources": {}, "cards": merged}, f)
    sheet_command(SimpleNamespace(cards=deck_path, output=sheet_path, force=False))
    with open(sheet_path, encoding="utf-8", newline="") as f:
        rows = list(csv.DictReader(f))
    expect("sheet has one empty action row per card", [r["id"] for r in rows] == [c["id"] for c in merged]
           and all(r["action"] == "" for r in rows))
    with open(sheet_path, "w", encoding="utf-8", newline="") as f:
        w = csv.writer(f)
        w.writerow(["id", "role", "text", "action"])
        for r in rows:
            w.writerow([r["id"], r["role"], r["text"], f"  asks for <change>\n {r['id']} "])
    acted = with_actions(load_cards(deck_path), read_actions(sheet_path))
    first = acted["cards"][0]
    expect("action goes on the sticky note, full text kept",
           first["sticky"] == first["action"] == f"asks for <change> {first['id']}"
           and first["text"] == merged[0]["text"] and acted["settings"]["face"] == "action")
    expect("action shown and escaped on the page", "asks for &lt;change&gt;" in render_card(first, None, None)
           and "Key action" in render_card(first, None, None)
           and "Key action" not in render_card(merged[0], None, None))
    verb = {**first, "action": "Request: check <spelling>", "sticky": "Request: check <spelling>"}
    expect("the action verb is bold on the note and the page",
           sticky_content(verb, "http://localhost:8000", "html").startswith(
               "<p><strong>Request:</strong> check &lt;spelling&gt;</p>")
           and "<strong>Request:</strong>" in render_card(verb, None, None)
           and action_html("no verb here") == "no verb here")
    try:
        with_actions(load_cards(deck_path), {merged[0]["id"]: "x"})
        gap_rejected = False
    except ValueError:
        gap_rejected = True
    expect("a card without an action is an error", gap_rejected)
    try:
        keep_sessions(merged, ["S09"])
        unknown_rejected = False
    except ValueError:
        unknown_rejected = True
    expect("an unknown session is an error", unknown_rejected)

    both = argparse.Namespace(context_turns=1, sticky_chars=0, canvas=False, require_prior_agent=False,
                              agent_turns=True, face="user")
    mixed = build_cards([("JH", export)], both)
    expect("agent turns as cards, in conversation order",
           [c["id"].split("-")[1] for c in mixed if c["session"] == "S01"]
           == ["U01", "A01", "U02", "U03", "A02", "U04", "A03", "U05"]
           and next(c for c in mixed if c["id"] == "S01-A03")["text"] == "[Video 1]")
    expect("user and agent cards coloured apart", {c["role"]: colours_for(mixed, "role")[c["id"]] for c in mixed}
           == {"user": DEFAULT_COLOUR, "agent": AGENT_COLOUR})
    faced = {c["id"]: c for c in build_cards([("JH", export)], argparse.Namespace(**{**vars(both),
                                                                                 "agent_turns": False,
                                                                                 "face": "agent"}))}
    expect("agent output on the face of user cards", faced["S01-U01"]["sticky"] == NO_AGENT_FACE
           and faced["S01-U02"]["sticky"] == "Sure. What is your main argument?"
           and faced["S01-U05"]["sticky"] == "[Video 1]"
           and faced["S01-U02"]["text"].startswith("Cars are"))
    page_html = render_card(next(c for c in mixed if c["id"] == "S01-A01"), None, None)
    full = build_cards([("JH", export)], argparse.Namespace(**{**vars(both), "canvas": True}))
    view = context_view(full)
    expect("context view: full turns, selected text, the turn before, nothing cut",
           "=== S01-U01 (user)\nBEFORE: (start of the session)" in view
           and "BEFORE: S01-U03 (user), the card above" in view and "very short." in view
           and "SELECTED CONTEXT: Cars are bad." in view and "[Ask Gemini]" in view)
    expect("context view: word-level canvas changes, also across agent turns",
           "CANVAS CHANGE: (new canvas) Draft v1" in view
           and "=== S01-A01 (agent)\nBEFORE: S01-U01 (user), the card above\n"
               "TEXT: Sure. What is your main argument?\nCANVAS CHANGE: (no change)" in view
           and "CANVAS CHANGE: … Draft [-v1-]{+v2+}" in view and "[-v2-]{+v3+}" in view)
    status = {c["id"]: canvas_status(c) for c in full}
    expect("canvas status: own, carried forward, or none yet",
           status["S01-U01"] == "recorded" and status["S01-A01"] == "carried"
           and status["S01-U02"] == "recorded" and status["S01-U05"] == "carried"
           and status["S02-A01"] == "none yet")
    truncated = {"turn_region": {"canvas_source": "own", "fields": {"Canvas": f"Draft {TRUNCATED}"}}}
    misspelled = {"turn_region": {"canvas_source": "own", "fields": {"Canvas": "Draft [TRUNDATED] end"}}}
    expect("canvas status marks a truncated canvas, also with a misspelled marker",
           canvas_status(truncated) == "recorded, truncated" and canvas_status(misspelled) == "recorded, truncated")
    column = os.path.join(tmp, "canvas.csv")
    deck_path = os.path.join(tmp, "full.json")
    with open(deck_path, "w", encoding="utf-8") as f:
        json.dump({"settings": {"canvas": True}, "cards": full}, f)
    canvas_command(argparse.Namespace(cards=deck_path, output=column, force=False))
    with open(column, encoding="utf-8", newline="") as f:
        rows = list(csv.DictReader(f))
    expect("canvas CSV: one row per card, in order",
           [r["id"] for r in rows] == [c["id"] for c in full] and rows[0]["canvas"] == "recorded")
    with open(deck_path, "w", encoding="utf-8") as f:
        json.dump({"settings": {"canvas": True}, "cards": [{**c, "turn_region": {
            k: v for k, v in c["turn_region"].items() if k != "canvas_source"}} for c in full]}, f)
    try:
        canvas_command(argparse.Namespace(cards=deck_path, output=column + ".2", force=False))
        expect("canvas CSV refuses a card file built before canvas_source", False)
    except SystemExit:
        expect("canvas CSV refuses a card file built before canvas_source", not os.path.exists(column + ".2"))
    by_id = {c["id"]: c for c in full}
    later_page = render_card(by_id["S01-U02"], "S01-A01", None, by_id["S01-A01"])
    expect("card page shows the canvas before the turn, without frame numbers or recording notes",
           "Canvas before this turn, at S01-A01" in later_page and "Draft v1" in later_page
           and "Draft v2" in later_page and "frame" not in later_page and "recorded" not in later_page)
    first_page = render_card(by_id["S01-U01"], None, "S01-A01", None)
    expect("card page at the start of a session says so", "Start of the session." in first_page)
    expect("card file without canvases: no canvas block",
           "Canvas before this turn" not in render_card(cards["U02"], None, None, cards["U01"]))
    expect("canvas change keeps a few unchanged words around each edit",
           canvas_change("a b c d e", "a b X d e", context=1) == "… b [-c-]{+X+} d …"
           and canvas_change("same", "same") == "(no change)" and canvas_change("", "") == "(no canvas)")
    expect("agent card page shows the prompt before it", "agent turn 1" in page_html
           and "Help me start an essay" in page_html)

    card_list = list(cards.values())
    server = ThreadingHTTPServer(("127.0.0.1", 0), make_handler(card_list))
    threading.Thread(target=server.serve_forever, daemon=True).start()
    base = f"http://127.0.0.1:{server.server_address[1]}"
    page_html = urllib.request.urlopen(f"{base}/card/{cards['U02']['id']}").read().decode()
    expect("card page shows its context and turn", "What is your main argument?" in page_html
           and "previous" in page_html and "next" in page_html)
    expect("card page escapes text", "&lt;b&gt;bad&lt;/b&gt; &amp; loud" in page_html and "<b>bad" not in page_html)
    expect("index lists every card", urllib.request.urlopen(base).read().decode().count("/card/") == len(card_list))
    try:
        urllib.request.urlopen(f"{base}/card/nope")
        expect("unknown card is 404", False)
    except urllib.error.HTTPError as e:
        expect("unknown card is 404", e.code == 404)
    server.shutdown()

    # NOTE: Sticky notes are about 200 x 230.
    points = [next(s) for s in [ArchimedeanSpiral(330)] for _ in range(400)]
    expect("spiral positions do not overlap", all(abs(p.x - q.x) >= 200 or abs(p.y - q.y) >= 230
                                                  for i, p in enumerate(points) for q in points[i + 1:]))

    api = FakeApi()
    board = MiroBoard("unused", "affinity-test", api=api)
    layout_args = argparse.Namespace(limit=0, dry_run=False, spacing=330, base_url="http://localhost:8000",
                                     link="html", layout="sessions")
    push_cards(board, merged, layout_args)
    placed = {re.search(r"S\d+-U\d+", i.data.content).group(): (i.position.x, i.position.y) for i in api.items}
    by_session = {}
    for c in merged:
        by_session.setdefault(c["session"], []).append(placed[c["id"]])
    rows = [sorted({y for _, y in spots}) for spots in by_session.values()]
    expect("session layout keeps each session together, in order, without overlap",
           len(set(placed.values())) == len(placed)
           and all(spots == sorted(spots, key=lambda p: (p[1], p[0])) for spots in by_session.values())
           and max(rows[0]) < min(rows[1]))

    coded = [{**c, "action": ("Ask: something" if c["role"] == "user" and c["turn"] % 2 else "Request: x")}
             for c in merged]
    api = FakeApi()
    board = MiroBoard("unused", "affinity-test", api=api)
    cluster_args = argparse.Namespace(limit=0, dry_run=False, spacing=330, base_url="http://localhost:8000",
                                      link="html", layout="clusters")
    push_cards(board, coded, cluster_args)
    frame_items = [i for i in api.items if i.kind == "frame"]
    notes = [i for i in api.items if i.kind == "sticky_note"]
    titles = {i.id: i.data.title for i in frame_items}
    in_frame = {}
    for n in notes:
        in_frame.setdefault(titles.get(n.parent.id if n.parent else None), []).append(
            re.search(CARD_ID.pattern, n.data.content).group())
    groups = clusters_of(coded)
    expect("clusters layout puts each verb's notes in its own titled frame, largest first",
           [i.data.title for i in frame_items] == [cluster_title(v, len(m)) for v, m in groups.items()]
           and all(in_frame[cluster_title(v, len(m))] == [c["id"] for c in m] for v, m in groups.items())
           and len({c["session"] for c in groups["Ask"]}) == 2)
    slots = [(n.parent.id, n.position.x, n.position.y) for n in notes]
    boxes = [(i.position.x - i.geometry.width / 2, i.position.x + i.geometry.width / 2,
              i.position.y - i.geometry.height / 2, i.position.y + i.geometry.height / 2) for i in frame_items]
    expect("cluster notes fit inside their frames, and frames do not overlap",
           len(set(slots)) == len(slots)
           and all(0 < n.position.x < next(f for f in frame_items if f.id == n.parent.id).geometry.width
                   and 0 < n.position.y < next(f for f in frame_items if f.id == n.parent.id).geometry.height
                   for n in notes)
           and all(a[1] <= b[0] or b[1] <= a[0] or a[3] <= b[2] or b[3] <= a[2]
                   for i, a in enumerate(boxes) for b in boxes[i + 1:]))
    added, existing = push_cards(board, coded, cluster_args)
    expect("a second clusters push adds nothing and makes no new frames",
           not added and len(existing) == len(coded) and len(api.items) == len(frame_items) + len(notes))
    blocked_msg = refusal_message(403, "Forbidden", "<html>Request blocked</html>")
    expect("a blocked request says so and shows Miro's response",
           "says the request was blocked" in blocked_msg and "Miro's response: <html>Request blocked</html>" in blocked_msg
           and "firewall" not in blocked_msg)
    other_msg = refusal_message(403, "Forbidden", "x" * 600)
    expect("other refusals are not called blocked and long responses are cut",
           "blocked" not in other_msg and other_msg.endswith("x" * 500 + " ...")
           and refusal_message(500, "Server Error", None) == "error: Miro refused a request (500 Server Error).")
    expect("frame titles have no brackets, which Miro once blocked",
           cluster_title("Prompt", 9) == "Prompt - 9 notes" and cluster_title("Confirm", 1) == "Confirm - 1 note"
           and not any(re.search(r"\w\s*\(", cluster_title(v, len(m))) for v, m in groups.items()))
    api = FakeApi()
    board = MiroBoard("unused", "affinity-test", api=api)
    first_verb, first_members = next(iter(groups.items()))
    old = board.add_frame(f"{first_verb} ({len(first_members)})", x=0, y=0, width=10, height=10)
    for c in first_members:
        board.add_sticky(sticky_content(c, "http://localhost:8000", "html"), "yellow", parent=old.id)
    push_cards(board, coded, cluster_args)
    expect("a resumed push renames an old-style frame and adds the rest without a duplicate",
           old.data.title == cluster_title(first_verb, len(first_members))
           and len([i for i in api.items if i.kind == "frame"]) == len(groups)
           and len([i for i in api.items if i.kind == "sticky_note"]) == len(coded))
    try:
        clusters_of(merged)
        uncoded_rejected = False
    except ValueError:
        uncoded_rejected = True
    expect("clusters layout needs key actions", uncoded_rejected)

    api = FakeApi()
    board = MiroBoard("unused", "affinity-test", api=api)
    push_args = argparse.Namespace(limit=2, dry_run=False, spacing=330, base_url="http://localhost:8000",
                                   link="html")
    added, existing = push_cards(board, card_list, push_args)
    content = api.items[0].data.content
    expect("push adds up to --limit", len(added) == 2 and not existing and len(api.items) == 2)
    expect("sticky links to its page", f'href="http://localhost:8000/card/{cards["U01"]["id"]}"' in content)
    push_args.limit = 0
    added, existing = push_cards(board, card_list, push_args)
    expect("a second push skips cards already there", len(existing) == 2 and len(added) == 3
           and len(api.items) == 5 and len({(i.position.x, i.position.y) for i in api.items}) == 5)
    expect("sticky text is escaped", "&lt;b&gt;bad" in api.items[1].data.content)
    try:
        MiroBoard("unused", "missing", api=FakeApi())
        expect("unknown board is an error", False)
    except KeyError:
        expect("unknown board is an error", True)

    print(f"\n{len(failures)} failed" if failures else "\nall checks passed")
    sys.exit(1 if failures else 0)


# --- main -------------------------------------------------------------------


def parse_args():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = p.add_subparsers(dest="command", required=True)

    c = sub.add_parser("cards", help="build cards from de-identified exports")
    c.add_argument("sources", nargs="+", type=parse_source, metavar="NAME=PATH",
                   help="a de-identified export and a short name kept on its cards for tracing, such as A=export.json")
    c.add_argument("-o", "--output", required=True, help="card file to write (JSON)")
    c.add_argument("--context-turns", type=int, default=1, metavar="N",
                   help="how many runs of agent output before each turn to show (default 1; 0 for none)")
    c.add_argument("--sticky-chars", type=int, default=280, metavar="N",
                   help="shorten sticky text to about N characters; the page has it in full (default 280; 0 for "
                        "no limit)")
    c.add_argument("--canvas", action="store_true", help="also keep the canvas at each turn, shown on its page with the canvas "
                   "before it; needed by `context` and `canvas`")
    c.add_argument("--require-prior-agent", action="store_true",
                   help="leave out user turns that come before any agent output")
    c.add_argument("--face", choices=["user", "agent"], default="user",
                   help="what a user turn's sticky note shows: the user turn (default) or the agent output before it")
    c.add_argument("--agent-turns", action="store_true",
                   help="also make a card for each agent turn, in conversation order")
    c.add_argument("--colour-by", choices=["none", "session", "role"], default=None,
                   help="sticky colour: one colour for all, one per session, or user and agent apart "
                        "(default: role with --agent-turns, otherwise one colour)")
    c.add_argument("--session", action="append", metavar="SNN",
                   help="only this session, such as S03; repeat for more (default: all)")
    c.add_argument("--force", action="store_true", help="replace an existing card file")

    h = sub.add_parser("sheet", help="write a CSV for writing each card's key action")
    h.add_argument("cards")
    h.add_argument("-o", "--output", required=True, help="CSV to write")
    h.add_argument("--force", action="store_true", help="replace an existing CSV")

    n = sub.add_parser("canvas", help="write a CSV saying whether each card's canvas was recorded on its turn")
    n.add_argument("cards", help="a card file built with --canvas")
    n.add_argument("-o", "--output", required=True, help="CSV to write")
    n.add_argument("--force", action="store_true", help="replace an existing CSV")

    k = sub.add_parser("actions", help="copy a card file with each key action on its sticky note")
    k.add_argument("cards")
    k.add_argument("--sheet", required=True, help="a CSV with `id` and `action` columns, such as a filled-in `sheet`")
    k.add_argument("-o", "--output", required=True, help="card file to write (JSON)")
    k.add_argument("--force", action="store_true", help="replace an existing card file")

    v = sub.add_parser("context", help="print each card with its full context, for coding")
    v.add_argument("cards", help="a card file built with --agent-turns --canvas")
    v.add_argument("--session", action="append", metavar="SNN", help="only these sessions (repeatable)")
    v.add_argument("-o", "--output", help="write to this file instead of printing")

    s = sub.add_parser("serve", help="serve the card pages on this computer")
    s.add_argument("cards")
    s.add_argument("--host", default="127.0.0.1")
    s.add_argument("--port", type=int, default=8000)

    u = sub.add_parser("push", help="add the cards to a Miro board as sticky notes")
    u.add_argument("cards")
    u.add_argument("--board", required=True, help="the board's exact name")
    u.add_argument("--base-url", default="http://localhost:8000", help="where `serve` runs")
    u.add_argument("--limit", type=int, default=0, help="add at most this many (default: all)")
    u.add_argument("--layout", choices=["spiral", "sessions", "clusters"], default="spiral",
                   help="one spiral of all notes (default), each session's notes together in rows, or one "
                        "frame per key-action verb (needs a card file from `actions`)")
    u.add_argument("--spacing", type=float, default=330, help="distance between notes")
    u.add_argument("--link", choices=["html", "plain"], default="html",
                   help="the page link as a link (default) or as plain text")
    u.add_argument("--dry-run", action="store_true", help="report what would be added, add nothing")

    sub.add_parser("self-test", help="check everything on synthetic data, offline")
    args = p.parse_args()
    if args.command == "cards" and (args.context_turns < 0 or args.sticky_chars < 0):
        p.error("--context-turns and --sticky-chars must be 0 or more")
    return args


def main():
    args = parse_args()
    {"cards": cards_command, "sheet": sheet_command, "canvas": canvas_command, "actions": actions_command, "context": context_command, "serve": serve_command, "push": push_command, "self-test": self_test}[args.command](args)


if __name__ == "__main__":
    main()
