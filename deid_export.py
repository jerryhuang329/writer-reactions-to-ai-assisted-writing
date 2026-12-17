#!/usr/bin/env -S uv run --script
# /// script
# requires-python = ">=3.12,<3.14"
# dependencies = [
#   "presidio-analyzer==2.2.364",
#   "en_core_web_lg @ https://github.com/explosion/spacy-models/releases/download/en_core_web_lg-3.8.0/en_core_web_lg-3.8.0-py3-none-any.whl",
# ]
# ///
"""
deid_export.py - de-identify a Label Studio JSON export from a reviewed
replacement list. The rules are in deidentification_guide.md.

Commands:
  candidates  Propose a replacement list (CSV) with Presidio and a few rules:
              one row per distinct string per task, with a suggested label
              and action. Review it by hand: confirm, change or add rows.
  apply       Replace every listed string in the export's text with a tag
              such as [Name 1], numbered per task in timeline order, keep
              only the annotation results, and check the output for leftovers.
  show        Write an export, raw or de-identified, as a table (CSV) or plain
              text, one row per text field, regions in timeline order.
  sweep       Search a de-identified export for what may still identify someone
              and write rows to review (CSV) in the list's format. Prints counts
              only. Copy the real ones into the list and run apply again.

Usage:
  uv run deid_export.py candidates export.json -o export_list.csv
  uv run deid_export.py apply export.json export_list.csv -o export.v1.json
  uv run deid_export.py show export.v1.json -o export.v1.csv
  uv run deid_export.py sweep export.v1.json --list export_list.csv -o export_sweep.csv
  uv run deid_export.py self-test
"""

import argparse
import csv
import difflib
import json
import math
import os
import re
import sys
import tempfile
from collections import Counter, defaultdict
from itertools import pairwise

ENTITIES = [
    "PERSON",
    "EMAIL_ADDRESS",
    "PHONE_NUMBER",
    "LOCATION",
    "URL",
    "IP_ADDRESS",
    "US_SSN",
    "CREDIT_CARD",
    "ORGANIZATION",
]

LABELS = {
    "PERSON": "Name",
    "EMAIL_ADDRESS": "Email",
    "PHONE_NUMBER": "Phone",
    "LOCATION": "Location",
    "URL": "URL",
    "IP_ADDRESS": "IP Address",
    "US_SSN": "SSN",
    "CREDIT_CARD": "Card Number",
    "ORGANIZATION": "Organization",
}

LABEL_ORDER = ["Name", "Email", "Phone", "URL", "Location", "Address", "School", "Course", "Video"]

# Presidio's default spaCy setup, but with organizations detected, so schools
# can be found. Most organizations are not schools; those are proposed as kept.
NLP_CONFIG = {
    "nlp_engine_name": "spacy",
    "models": [{"lang_code": "en", "model_name": "en_core_web_lg"}],
    "ner_model_configuration": {
        "model_to_presidio_entity_mapping": {
            "PER": "PERSON", "PERSON": "PERSON", "NORP": "NRP", "FAC": "LOCATION", "LOC": "LOCATION",
            "GPE": "LOCATION", "LOCATION": "LOCATION", "ORG": "ORGANIZATION", "ORGANIZATION": "ORGANIZATION",
            "DATE": "DATE_TIME", "TIME": "DATE_TIME",
        },
        "labels_to_ignore": ["CARDINAL", "EVENT", "LANGUAGE", "LAW", "MONEY", "ORDINAL", "PERCENT",
                             "PRODUCT", "QUANTITY", "WORK_OF_ART"],
    },
}

# NOTE: Agent persona and product names, never proposed for replacement.
ALLOW = ["Sam", "Alex", "Gemini", "Canvas", "Google"]

# Bracketed markers from the annotation guide; not usable as tag labels.
RESERVED = {"truncated", "table", "latex"}

# Free-text fields of the labeling config, in the order they are read within
# one region.
TEXT_FIELDS = {
    "conversation_text": "Conversation",
    "attachment_details": "Attachment",
    "selected_canvas_context": "Selected context",
    "canvas_state": "Canvas",
}

RECOMMENDATION = "Agent recommendation"

# Keys kept in the de-identified output; everything else is dropped.
TASK_KEYS = ["id", "annotations"]
ANNOTATION_KEYS = ["id", "result"]
RESULT_KEYS = ["id", "from_name", "to_name", "type", "value"]

LIST_FIELDS = ["task", "label", "original", "group", "action", "count", "reason", "context"]
# "check" rows are reminders to look at a string; they never change the text.
ACTIONS = {"replace", "keep", "check"}

CONTEXT_CHARS = 60

# Words in a detected person that are not part of the name itself.
TITLES = {"dr", "mr", "mrs", "ms", "mx", "prof", "professor", "jr", "sr", "ii", "iii", "iv"}

SCHOOL_WORD = re.compile(r"\b(?:University|College|School|Academy|Institute|Conservatory)\b")
CAP = r"[A-Z][\w'’&.-]*"
SCHOOL = re.compile(
    rf"(?:{CAP}[ \t]+){{1,4}}(?:University|College|School|Academy|Institute|Conservatory)\b"
    rf"(?:[ \t]+of(?:[ \t]+the)?(?:[ \t]+{CAP})+)?"
    rf"|\b(?:University|College|Academy|Institute|Conservatory)[ \t]+of(?:[ \t]+the)?(?:[ \t]+{CAP})+"
)
# Course codes such as ENGL 101, also as written in file names (ENGL101_essay.pdf).
COURSE = re.compile(r"(?<![^\W_])([A-Z]{2,5})[ _-]?(\d{2,4}[A-Z]?)(?![^\W_])")

# Citations are kept as written, so names inside them are never replaced.
NAME = r"[A-Z][\w'’-]+"
AUTHORS = rf"{NAME}(?:,?\s+(?:and|&)\s+{NAME}|\s+et\.?\s+al\.?)?"
YEAR = r"(?:1[5-9]|20)\d{2}[a-z]?|n\.d\."
CITE = rf"{AUTHORS},?\s+(?:{YEAR}|\d{{1,4}}(?:[-–]\d{{1,4}})?)(?:,\s*(?:pp?\.\s*)?\d+(?:[-–]\d+)?)?"
CITATIONS = [
    re.compile(rf"{NAME}\s+et\.?\s+al\.?"),                                   # Wong et al.
    re.compile(rf"{AUTHORS},?\s*\((?:{YEAR})(?:,\s*(?:pp?\.\s*)?\d+(?:[-–]\d+)?)?\)"),  # Wong (2020)
    re.compile(rf"\((?:see\s+)?{CITE}(?:\s*;\s*{CITE})*\)"),                   # (Wong, 2020; Lee 23)
    re.compile(rf"(?m)^[ \t]*(?:[-*•]\s*)?{NAME},\s+(?:[A-Z]\.(?:\s*[A-Z]\.)*|{NAME}(?:\s+[A-Z]\.)?\.)"
               rf"(?=.*\b(?:1[5-9]|20)\d{{2}}\b).*$"),                         # reference list entry
]

# Leftovers the check after `apply` looks for.
LEFTOVERS = {
    "email": re.compile(r"[\w.+-]+@[\w-]+(?:\.[\w-]+)+"),
    "URL": re.compile(r"\bhttps?://\S+|\bwww\.\S+"
                      r"|\b[\w-]+(?:\.[\w-]+)*\.(?:com|org|net|edu|gov|io|co|us|ly|be|me|app|dev|ai)\b(?:/\S*)?"),
    "phone number": re.compile(r"(?<!\w)(?:\+?1[\s.-]?)?(?:\(\d{3}\)\s?|\d{3}[\s.-])\d{3}[\s.-]\d{4}(?!\w)"),
}


def load_analyzer():
    from presidio_analyzer import AnalyzerEngine
    from presidio_analyzer.nlp_engine import NlpEngineProvider

    nlp_engine = NlpEngineProvider(nlp_configuration=NLP_CONFIG).create_engine()
    return AnalyzerEngine(nlp_engine=nlp_engine, supported_languages=["en"])


def non_overlapping(results):
    """Keep the strongest span wherever detections overlap."""
    kept = []
    for r in sorted(results, key=lambda r: (-r.score, -(r.end - r.start), r.start)):
        if all(r.end <= k.start or r.start >= k.end for k in kept):
            kept.append(r)
    return sorted(kept, key=lambda r: r.start)


def name_words(text):
    """The name words of a detected person, without titles, initials, a
    trailing possessive or "et al"."""
    text = " ".join(text.split())
    text = re.sub(r"\s+et\.?\s+al\.?$", "", text, flags=re.IGNORECASE)
    text = re.sub(r"(?:'s|’s|'|’)$", "", text)
    words = [w.strip(".,") for w in text.split()]
    return [
        w for w in words
        if len(w) > 1 and w.casefold() not in TITLES and re.fullmatch(r"[^\W\d_]+(?:[-'’][^\W\d_]+)*", w)
    ]


def one_line(text):
    return " ".join(text.split())


def exact_case(text):
    """A single word of letters matches only as written, so that "Will" does
    not replace "will"; anything longer matches in any case."""
    return re.fullmatch(r"[^\W\d_]+(?:[-'’][^\W\d_]+)*", text) is not None


def match_key(text):
    text = one_line(text)
    return text if exact_case(text) else text.casefold()


class Row:
    """One entry of the replacement list."""

    def __init__(self, task, label, original, group="", action="replace", reason="", line=None):
        self.task, self.label, self.original = task, label, one_line(original)
        self.group, self.action, self.reason, self.line = one_line(group), action, reason, line
        self.key = match_key(self.original)
        # Words may be separated as in a file name ("Margaret_Whitfield"), or
        # not at all where letters meet digits ("ENGL 101" matches "ENGL101").
        # A match ends at any character that is not a letter or digit.
        words = self.original.split()
        body = re.escape(words[0])
        for before, word in pairwise(words):
            joined = before[-1].isalpha() != word[0].isalpha() and before[-1].isalnum() and word[0].isalnum()
            body += (r"(?:\s+|[_.-])?" if joined else r"(?:\s+|[_.-])") + re.escape(word)
        if re.match(r"[^\W_]", self.original):
            body = r"(?<![^\W_])" + body
        if re.search(r"[^\W_]$", self.original):
            body += r"(?![^\W_])"
        self.pattern = re.compile(body, 0 if exact_case(self.original) else re.IGNORECASE)

    @property
    def tag_key(self):
        """Rows with the same label and group share one tag."""
        return self.label.casefold(), one_line(self.group or self.original).casefold()


def citation_spans(text):
    return [(m.start(), m.end()) for pattern in CITATIONS for m in pattern.finditer(text)]


def find_spans(text, rows):
    """Non-overlapping (start, end, row) matches of the rows in one text, the
    longest first."""
    found = [(m.start(), m.end(), row) for row in rows for m in row.pattern.finditer(text)]
    chosen = []
    for f in sorted(found, key=lambda f: (-(f[1] - f[0]), f[0])):
        if all(f[1] <= c[0] or f[0] >= c[1] for c in chosen):
            chosen.append(f)
    return sorted(chosen, key=lambda f: f[0])


def region_start(value):
    ranges = value.get("ranges") or [{}]
    start = ranges[0].get("start") if isinstance(ranges[0], dict) else None
    return start if isinstance(start, (int, float)) else math.inf


def text_slots(task):
    """(region, value, region labels) for every result carrying free text, in
    timeline order and, within a region, in TEXT_FIELDS order."""
    field_rank = {name: i for i, name in enumerate(TEXT_FIELDS)}
    slots = []
    for a, annotation in enumerate(task.get("annotations") or []):
        results = annotation.get("result") or []
        labels = defaultdict(set)
        for region in results:
            value = region.get("value")
            if isinstance(value, dict):
                labels[region.get("id")].update(value.get("timelinelabels") or [])
        for n, region in enumerate(results):
            value = region.get("value")
            if isinstance(value, dict) and isinstance(value.get("text"), list):
                rank = field_rank.get(region.get("from_name"), len(field_rank))
                slots.append(((a, region_start(value), rank, n), region, value, labels[region.get("id")]))
    return [s[1:] for s in sorted(slots, key=lambda s: s[0])]


def task_texts(task):
    """Every non-empty text string of a task, in reading order."""
    return [t for _, value, _ in text_slots(task) for t in value["text"] if isinstance(t, str) and t.strip()]


def label_sort_key(label):
    return (LABEL_ORDER.index(label), "") if label in LABEL_ORDER else (len(LABEL_ORDER), label)


# --- candidates ---------------------------------------------------------------


def propose(task, analyzer, args):
    """Candidate rows for one task, with counts and context, in list order."""
    task_id = str(task.get("id"))
    allowed = {a.casefold() for a in args.allow}
    rows = {}

    def add(label, original, action, reason, group=""):
        original = one_line(original)
        if original and original.casefold() not in allowed:
            rows.setdefault(match_key(original), Row(task_id, label, original, group, action, reason))

    detections, attachments = [], {}
    for region, value, labels in text_slots(task):
        attachment = region.get("from_name") == "attachment_details"
        recommendation = attachment and RECOMMENDATION in labels
        for text in value["text"]:
            if not (isinstance(text, str) and text.strip()):
                continue
            results = analyzer.analyze(text=text, language="en", entities=ENTITIES, score_threshold=args.threshold)
            results = non_overlapping([r for r in results if one_line(text[r.start:r.end]).casefold() not in allowed])
            if recommendation:
                # A recommended source is replaced whole, and what identifies
                # it elsewhere in the task gets the same tag.
                add("Video", text, "replace", "agent recommendation")
                for r in results:
                    add("Video", text[r.start:r.end], "replace", "in an agent recommendation", group=text)
            else:
                if attachment:
                    # Every user attachment is listed once for review, since file
                    # names often hold names the model does not detect.
                    attachments.setdefault(match_key(text), Row(task_id, "Attachment", text, action="check",
                                                                reason="user attachment; check for names"))
                detections += [(r.entity_type, text[r.start:r.end]) for r in results]
                detections += [("SCHOOL", m.group()) for m in SCHOOL.finditer(text)]
                detections += [("COURSE", m.group()) for m in COURSE.finditer(text)]

    full_names = {}
    for entity, found in detections:
        if entity == "PERSON":
            words = name_words(found)
            if len(words) > 1:
                full = " ".join(words)
                add("Name", full, "replace", "full name")
                full_names.setdefault(full, words)
            elif words:
                add("Name", words[0], "replace", "single name")
        elif entity in ("ORGANIZATION", "SCHOOL"):
            found = re.sub(r"^the\s+", "", one_line(found), flags=re.IGNORECASE)
            if SCHOOL_WORD.search(found):
                add("School", found, "replace", "school")
            else:
                add("Organization", found, "keep", "organization; if a school, set School and replace")
        elif entity == "COURSE":
            # Every spelling of a code shares one tag, grouped under "ENGL 101".
            code = " ".join(COURSE.fullmatch(found).groups())
            add("Course", found, "replace", "course code", group="" if found == code else code)
        elif entity == "LOCATION":
            add("Location", re.sub(r"^the\s+", "", one_line(found), flags=re.IGNORECASE), "replace", "location")
        else:
            add(LABELS.get(entity, entity.title()), found, "replace", LABELS.get(entity, entity).lower())

    # A word of a full name found on its own gets the full name's tag.
    for full, words in full_names.items():
        for word in words:
            if word.casefold() in allowed:
                continue
            existing = rows.get(match_key(word))
            if existing is None:
                add("Name", word, "replace", "part of a full name", group=full)
            elif existing.reason == "single name":
                existing.group, existing.reason = full, "part of a full name"

    # Count what `apply` would replace. Rows that never match on their own
    # (only inside a longer match) are left out.
    counts, first, context = Counter(), {}, {}
    order = 0
    for text in task_texts(task):
        for start, end, row in find_spans(text, list(rows.values())):
            counts[row.key] += 1
            if row.key not in first:
                first[row.key] = order
                context[row.key] = one_line(text[max(0, start - CONTEXT_CHARS): end + CONTEXT_CHARS])
            order += 1
    kept = [row for row in rows.values() if counts[row.key]]
    for row in kept:
        row.count, row.context = counts[row.key], context[row.key]
    kept.sort(key=lambda row: (row.action == "keep", label_sort_key(row.label), first[row.key]))
    texts = task_texts(task)
    for row in attachments.values():
        row.count, row.context = sum(len(row.pattern.findall(t)) for t in texts), ""
    # Replacements first, then the attachments to check, then proposed keeps.
    split = next((i for i, row in enumerate(kept) if row.action == "keep"), len(kept))
    return kept[:split] + list(attachments.values()) + kept[split:], len(rows) - len(kept)


def candidates(args):
    if os.path.exists(args.output) and not args.force:
        sys.exit(f"error: {args.output} exists; it may hold reviewed rows. Use --force to overwrite it.")
    tasks = load_export(args.input)
    args.allow = ALLOW + args.allow
    analyzer = load_analyzer()
    rows, dropped = [], 0
    for task in tasks:
        task_rows, n = propose(task, analyzer, args)
        rows += task_rows
        dropped += n
    write_list(args.output, rows)

    print(f"tasks: {len(tasks)}  rows: {len(rows)}")
    for (label, action), n in sorted(Counter((r.label, r.action) for r in rows).items(),
                                     key=lambda kv: (label_sort_key(kv[0][0]), kv[0][1])):
        print(f"  {label} {action}: {n}")
    if dropped:
        print(f"  {dropped} detections only occur inside longer matches; not listed")
    print(f"wrote {args.output}")


def write_list(path, rows):
    # utf-8-sig so that Excel and Numbers read accents and curly quotes correctly.
    with open(path, "w", encoding="utf-8-sig", newline="") as f:
        writer = csv.writer(f)
        writer.writerow(LIST_FIELDS)
        for r in rows:
            writer.writerow([r.task, r.label, r.original, r.group, r.action,
                             getattr(r, "count", ""), r.reason, getattr(r, "context", "")])


# --- apply --------------------------------------------------------------------


def read_list(path, task_ids):
    """Rows of a reviewed list, or exit with every problem found, by
    spreadsheet row number."""
    with open(path, encoding="utf-8-sig", newline="") as f:
        reader = csv.DictReader(f)
        missing = [c for c in ("task", "label", "original", "group", "action") if c not in (reader.fieldnames or [])]
        if missing:
            sys.exit(f"error: {path} is missing the column(s) {', '.join(missing)}.")
        records = list(reader)

    rows, errors, seen, labels = [], [], {}, {}
    for line, record in enumerate(records, start=2):
        values = {k: (v or "").strip() for k, v in record.items() if k}
        if not any(values.values()):
            continue
        task, label, original = values["task"], one_line(values["label"]), values["original"]
        action = values["action"].casefold()
        problems = []
        if task != "*" and task not in task_ids:
            problems.append("task is not in the export (use a task ID or *)")
        if not original:
            problems.append("original is empty")
        if action not in ACTIONS:
            problems.append("action must be replace, keep or check")
        if action == "replace" and not re.fullmatch(r"[A-Za-z][A-Za-z ]*", label):
            problems.append("label must be letters and spaces, such as Name")
        elif action == "replace" and label.casefold() in RESERVED:
            problems.append("label is a marker from the annotation guide")
        if problems:
            errors += [f"row {line}: {p}" for p in problems]
            continue
        # One spelling per label, whatever case each row used.
        label = labels.setdefault(label.casefold(), label)
        row = Row(task, label, original, values["group"], action, line=line)
        if (task, row.key) in seen:
            errors.append(f"row {line}: same task and original as row {seen[(task, row.key)]}")
            continue
        seen[(task, row.key)] = line
        rows.append(row)
    if errors:
        sys.exit("error: fix the list and run again:\n  " + "\n  ".join(errors))
    return rows


def rows_for(task_id, rows):
    """The rows that change or protect text in one task; a row for the task
    wins over a * row. Check rows are reminders only."""
    rows = [r for r in rows if r.action != "check"]
    own = {r.key: r for r in rows if r.task == task_id}
    return list(own.values()) + [r for r in rows if r.task == "*" and r.key not in own]


def replace_task(task, rows, used):
    """Replace the rows' matches in one task's text with tags numbered per
    label in reading order. Returns the number of replacements per label."""
    tags, numbers, replaced = {}, Counter(), Counter()
    for _, value, _ in text_slots(task):
        new = []
        for text in value["text"]:
            if not isinstance(text, str):
                new.append(text)
                continue
            parts, pos = [], 0
            for start, end, row in find_spans(text, rows):
                used[row.line] += 1
                parts.append(text[pos:start])
                if row.action == "keep":
                    parts.append(text[start:end])
                else:
                    if row.tag_key not in tags:
                        numbers[row.label] += 1
                        tags[row.tag_key] = f"[{row.label} {numbers[row.label]}]"
                    parts.append(tags[row.tag_key])
                    replaced[row.label] += 1
                pos = end
            parts.append(text[pos:])
            new.append("".join(parts))
        value["text"] = new
    return replaced


def strip_metadata(task):
    return {
        "id": task.get("id"),
        "annotations": [
            {"id": a.get("id"), "result": [{k: r[k] for k in RESULT_KEYS if k in r} for r in a.get("result") or []]}
            for a in task.get("annotations") or []
        ],
    }


def check(tasks, rows):
    """Possible misses in de-identified tasks, as messages without any text."""
    messages = []
    # A replaced string that also appears in a task without its own row.
    for row in rows:
        if row.task == "*" or row.action != "replace":
            continue
        for task in tasks:
            task_id = str(task.get("id"))
            if task_id == row.task or any(r.key == row.key and r.task in (task_id, "*") for r in rows):
                continue
            n = sum(len(find_spans(text, [row])) for text in task_texts(task))
            if n:
                messages.append(f"row {row.line} ({row.label}) also occurs in task {task_id}, {n} time(s); "
                                f"add a row for that task or set its task to *")
    # Emails, URLs and phone numbers left in the text, unless listed as kept.
    for task in tasks:
        task_id = str(task.get("id"))
        kept = {r.key for r in rows_for(task_id, rows) if r.action == "keep"}
        for region, value, _ in text_slots(task):
            field = TEXT_FIELDS.get(region.get("from_name"), region.get("from_name"))
            for text in value["text"]:
                if not isinstance(text, str):
                    continue
                emails = [(m.start(), m.end()) for m in LEFTOVERS["email"].finditer(text)]
                for kind, pattern in LEFTOVERS.items():
                    n = sum(
                        1 for m in pattern.finditer(text)
                        if match_key(m.group()) not in kept
                        and (kind == "email" or all(m.end() <= s or m.start() >= e for s, e in emails))
                    )
                    if n:
                        messages.append(f"task {task_id}, region {region.get('id')}, {field}: {n} possible {kind}(s)")
    return messages


def apply(args):
    if os.path.abspath(args.output) in (os.path.abspath(args.input), os.path.abspath(args.list)):
        sys.exit("error: output would overwrite an input.")
    tasks = load_export(args.input)
    rows = read_list(args.list, {str(t.get("id")) for t in tasks})

    used, replaced = Counter(), Counter()
    for task in tasks:
        replaced += replace_task(task, rows_for(str(task.get("id")), rows), used)
    drafts = sum(len(t.get("drafts") or []) for t in tasks)
    predictions = sum(len(t.get("predictions") or []) for t in tasks)
    out = [strip_metadata(t) for t in tasks]
    with open(args.output, "w", encoding="utf-8") as f:
        json.dump(out, f, ensure_ascii=False, indent=2)

    print(f"tasks: {len(tasks)}  list rows: {len(rows)}")
    for label, n in sorted(replaced.items(), key=lambda kv: label_sort_key(kv[0])):
        print(f"  [{label} N] replacements: {n}")
    unused = [str(r.line) for r in rows if not used[r.line] and r.action != "check"]
    if unused:
        print(f"  rows that match nothing (check for typos): {', '.join(unused)}")
    if drafts or predictions:
        print(f"  dropped {drafts} draft(s) and {predictions} prediction(s); only submitted annotations are kept")
    print(f"wrote {args.output}")
    messages = check(out, rows)
    print("\ncheck: " + ("nothing found" if not messages else f"{len(messages)} possible miss(es)"))
    for m in messages:
        print("  " + m)


# --- sweep --------------------------------------------------------------------

SWEEP_TAG = re.compile(r"\[[^\[\]\n]*\]")
SWEEP_WORD = re.compile(r"[^\W\d_](?:[^\W_]|['’-](?=[^\W_]))*")
SWEEP_EXTENSIONS = r"\.(?:pdf|docx?|pptx?|xlsx?|csv|txt|rtf|md)\b"
SWEEP_FILE = re.compile(
    rf"(?<![^\s\"“(|])[^\s\"“”()|]+{SWEEP_EXTENSIONS}"  # one word
    rf"|(?<=[\"“|])[^\n\"“”|.!?]{{1,160}}{SWEEP_EXTENSIONS}"  # several words after a quote or a tag
    rf"|^[^\n|.!?]{{1,160}}{SWEEP_EXTENSIONS}[ \t]*$",  # a whole line
    re.IGNORECASE | re.MULTILINE,
)
SWEEP_TITLE = re.compile(r"[\"“]([^\"“”\n|]{4,120})[\"”]")
SWEEP_REASONS = {
    "citation": "citation",
    "link": "link",
    "file": "file name",
    "title": "title-case text in quotes",
    "variant": "other form of a listed name",
    "misspelling": "close to a listed name",
    "PERSON": "detected as a person",
    "LOCATION": "detected as a place",
}
SWEEP_LABELS = {"PERSON": "Name", "LOCATION": "Location"}
SWEEP_THRESHOLD = 0.35
TITLE_SMALL_WORDS = {"a", "an", "and", "as", "at", "but", "by", "for", "from", "in", "nor", "of", "on", "or", "the",
                     "to", "via", "vs", "with"}
SWEEP_NOTE_KEEP = "; listed as keep, change its action in the list"
MISSPELLING_MIN_LENGTH, MISSPELLING_MAX_COUNT, MISSPELLING_CUTOFF = 5, 3, 0.85


def sweep_mask(text):
    """The text with every tag or marker blanked, keeping character positions."""
    return SWEEP_TAG.sub(lambda m: "|" * len(m.group()), text)


def sweep_words(text):
    """(start, end, word) of each word, without a possessive ending."""
    for m in SWEEP_WORD.finditer(text):
        word = re.sub(r"['’]s$", "", m.group())
        yield m.start(), m.start() + len(word), word


def sweep_lowercase(tasks):
    """Every word that occurs in lowercase anywhere in the export."""
    return {word.casefold() for task in tasks for text in task_texts(task)
            for _, _, word in sweep_words(sweep_mask(text)) if word[0].islower()}


def sweep_free(span, covered):
    """Whether a span overlaps none of the covered spans."""
    return all(span[1] <= start or span[0] >= end for start, end in covered)


def sweep_is_title(text):
    """Whether every word that a title would capitalize is capitalized."""
    words = [word for _, _, word in sweep_words(text) if word.casefold() not in TITLE_SMALL_WORDS]
    return len(words) >= 2 and all(word[0].isupper() for word in words)


def sweep_task(task, lowercase, listed, analyzer):
    """Rows to review for one task, found in its de-identified text."""
    task_id = str(task.get("id"))
    own = {r.key: r for r in rows_for(task_id, listed)}
    names = {}
    for row in own.values():
        if row.action == "replace" and row.label == "Name":
            for word in SWEEP_WORD.findall(row.original):
                if len(word) >= 3:
                    names.setdefault(word.casefold(), row.group or row.original)
    ordinary = lowercase | {word.casefold() for word in ALLOW}
    originals = task_texts(task)
    texts = [sweep_mask(t) for t in originals]
    frequency = Counter(word for text in texts for _, _, word in sweep_words(text))
    rows = {}

    def add(kind, label, original, group=""):
        original = one_line(original).strip(" \t,;:")
        if not any(c.isalpha() for c in original) or "|" in original:
            return
        row = Row(task_id, label, original, group, "replace", SWEEP_REASONS[kind])
        listing = own.get(row.key)
        if listing is not None and listing.action == "replace":
            return  # the next apply replaces it
        if listing is not None:
            row.reason += SWEEP_NOTE_KEEP
        rows.setdefault(row.key, row)

    # Forms of listed names come first, so that they keep the name's tag.
    for word, count in frequency.items():
        fold = word.casefold()
        if fold in names:
            add("variant", "Name", word, group=names[fold])
        elif names and len(word) >= MISSPELLING_MIN_LENGTH and count <= MISSPELLING_MAX_COUNT:
            close = difflib.get_close_matches(fold, list(names), n=1, cutoff=MISSPELLING_CUTOFF)
            if close:
                add("misspelling", "Name", word)

    for original in dict.fromkeys(originals):
        text = sweep_mask(original)
        covered = []
        for start, end in citation_spans(text):
            covered.append((start, end))
            add("citation", "Citation", text[start:end])
        for m in SWEEP_FILE.finditer(text):
            covered.append(m.span())
            add("file", "Reading", m.group())
        for m in LEFTOVERS["URL"].finditer(text):
            if sweep_free(m.span(), covered):
                covered.append(m.span())
                add("link", "URL", m.group().rstrip(".,;:)"))
        for m in SWEEP_TITLE.finditer(text):
            if sweep_is_title(m.group(1)):
                covered.append(m.span())
                add("title", "Reading", m.group(1))
        found = analyzer.analyze(text=original, language="en", entities=list(SWEEP_LABELS),
                                 score_threshold=SWEEP_THRESHOLD)
        for r in non_overlapping(found):
            detected = text[r.start:r.end]
            if "|" in detected or not sweep_free((r.start, r.end), covered):
                continue
            detected = (" ".join(name_words(detected)) if r.entity_type == "PERSON"
                        else re.sub(r"^the\s+", "", one_line(detected), flags=re.IGNORECASE))
            words = [word for _, _, word in sweep_words(detected)]
            if words and not all(word.casefold() in ordinary or len(word) < 2 for word in words):
                add(r.entity_type, SWEEP_LABELS[r.entity_type], detected)

    order = {reason: i for i, reason in enumerate(SWEEP_REASONS.values())}
    counted = []
    for row in rows.values():
        row.count = sum(len(row.pattern.findall(text)) for text in texts)
        row.context = ""
        for text, original in zip(texts, task_texts(task), strict=True):
            m = row.pattern.search(text)
            if m:
                row.context = one_line(original[max(0, m.start() - CONTEXT_CHARS): m.end() + CONTEXT_CHARS])
                break
        if row.count:
            counted.append(row)
    counted.sort(key=lambda r: (order[r.reason.removesuffix(SWEEP_NOTE_KEEP)], -r.count, r.original))
    return counted


def sweep(args):
    if os.path.abspath(args.output) in (os.path.abspath(args.input), os.path.abspath(args.list or args.input)):
        sys.exit("error: output would overwrite an input.")
    if os.path.exists(args.output) and not args.force:
        sys.exit(f"error: {args.output} exists; it may hold reviewed rows. Use --force to overwrite it.")
    tasks = load_export(args.input)
    listed = read_list(args.list, {str(t.get("id")) for t in tasks}) if args.list else []
    lowercase = sweep_lowercase(tasks)
    analyzer = load_analyzer()
    rows = [row for task in tasks for row in sweep_task(task, lowercase, listed, analyzer)]
    write_list(args.output, rows)

    print(f"tasks: {len(tasks)}  rows to review: {len(rows)}")
    for reason, n in Counter(r.reason for r in rows).most_common():
        print(f"  {reason}: {n}")
    print(f"wrote {args.output}")


# --- show ---------------------------------------------------------------------


def frames(value):
    ranges = value.get("ranges") or []
    if not ranges or not isinstance(ranges[0], dict):
        return "no timing"
    start, end = ranges[0].get("start"), ranges[0].get("end")
    return f"frame {start}" if start == end or end is None else f"frames {start}-{end}"


SHOW_FIELDS = ["task", "start", "end", "labels", "choices", "field", "text"]


def regions(tasks):
    """Per task and annotation, each region with its labels, choices and text
    fields, in timeline order. A text identical to an earlier one in the same
    field of the same task is replaced by a pointer to it, so that each
    distinct text is read once."""
    field_rank = {name: i for i, name in enumerate(TEXT_FIELDS)}
    for task in tasks:
        annotations = task.get("annotations") or []
        for a, annotation in enumerate(annotations):
            found = {}
            for n, result in enumerate(annotation.get("result") or []):
                value = result.get("value")
                if not isinstance(value, dict):
                    continue
                ranges = value.get("ranges") or [{}]
                timing = ranges[0] if isinstance(ranges[0], dict) else {}
                region = found.setdefault(result.get("id"), {
                    "task": task.get("id"), "annotation": (a + 1, len(annotations)), "order": (region_start(value), n),
                    "start": timing.get("start"), "end": timing.get("end"), "frames": frames(value),
                    "labels": [], "choices": [], "texts": [],
                })
                region["labels"] += value.get("timelinelabels") or []
                if value.get("choices"):
                    region["choices"].append(f"{result.get('from_name')}: {', '.join(value['choices'])}")
                if isinstance(value.get("text"), list):
                    region["texts"].append((result.get("from_name"), value["text"]))
            seen = {}
            for region in sorted(found.values(), key=lambda r: r["order"]):
                fields = []
                for name, texts in sorted(region["texts"], key=lambda t: field_rank.get(t[0], len(field_rank))):
                    for text in texts:
                        text = str(text)
                        if not text.strip():
                            continue
                        earlier = seen.setdefault((name, text), region["frames"])
                        fields.append((TEXT_FIELDS.get(name, name),
                                       text if earlier == region["frames"] else f"(same as {earlier})"))
                region["fields"] = fields
                yield region


def render(tasks):
    """An export as plain text, one region after another."""
    lines, current = [], None
    for region in regions(tasks):
        if region["task"] != current:
            current = region["task"]
            lines += [f"===== Task {current} =====", ""]
        index, total = region["annotation"]
        lines.append(f"[{region['frames']}] " + (" | ".join(region["labels"]) or "(no label)")
                     + (f"  (annotation {index} of {total})" if total > 1 else ""))
        lines += [f"  {c}" for c in region["choices"]]
        for field, text in region["fields"]:
            lines.append(f"  {field}:")
            lines += [f"    {line}" for line in text.splitlines() or [""]]
        lines.append("")
    return "\n".join(lines)


def show_rows(tasks):
    """An export as table rows: one per text field of each region, or one for
    a region without text."""
    for region in regions(tasks):
        base = {"task": region["task"], "start": region["start"], "end": region["end"],
                "labels": ", ".join(region["labels"]), "choices": "; ".join(region["choices"])}
        for field, text in region["fields"] or [("", "")]:
            yield base | {"field": field, "text": text}


def show(args):
    if args.output and os.path.abspath(args.output) == os.path.abspath(args.input):
        sys.exit("error: output would overwrite the input.")
    with open(args.input, encoding="utf-8") as f:
        tasks = json.load(f)
    if not isinstance(tasks, list):
        sys.exit("error: expected a Label Studio JSON export (a list of tasks).")
    if args.output and args.output.lower().endswith(".csv"):
        with open(args.output, "w", encoding="utf-8-sig", newline="") as f:
            writer = csv.DictWriter(f, fieldnames=SHOW_FIELDS)
            writer.writeheader()
            writer.writerows(show_rows(tasks))
        print(f"wrote {args.output}")
    elif args.output:
        with open(args.output, "w", encoding="utf-8") as f:
            f.write(render(tasks))
        print(f"wrote {args.output}")
    else:
        print(render(tasks))


def load_export(path):
    if not os.path.isfile(path):
        sys.exit(f"error: file not found: {path}")
    with open(path, encoding="utf-8") as f:
        tasks = json.load(f)
    if not isinstance(tasks, list) or not tasks or not all(isinstance(t, dict) for t in tasks):
        sys.exit("error: expected a Label Studio JSON export (a list of tasks).")
    if not any("annotations" in t for t in tasks):
        sys.exit("error: no 'annotations' key found. Export with the full 'JSON' format, not 'JSON-MIN'.")
    return tasks


# --- self-test ----------------------------------------------------------------


def synthetic_export():
    """Two invented tasks shaped like a real export. Regions are listed out of
    timeline order on purpose."""

    def region(rid, start, end, from_name, **value):
        kind = "textarea" if "text" in value else "timelinelabels"
        return {"value": {"ranges": [{"start": start, "end": end}], **value}, "id": rid,
                "from_name": from_name, "to_name": "video", "type": kind, "origin": "manual"}

    recommendation = "YouTube video: Best First Cars for Grads by AutoDaily, https://www.youtube.com/watch?v=abc123"
    canvas = ("Margaret Whitfield\nProf. Daniel Okafor\nENGL 101: Intro to College Writing\n"
              "Riverside Community College\n31 October 2026\n\n"
              "margaret whitfield's essay on cars. Toyota and Mazda make good first cars.\n\n"
              "References\nAbernathy, Q. (2019). First cars. Journal of Cars.")
    task1 = [
        region("b", 300, 310, "conversation_timeline", timelinelabels=["Agent turn"]),
        region("b", 300, 310, "conversation_text", text=[
            ("Thanks, Margaret Whitfield! Gemini can help. As Abernathy et al. (2019) argue, first cars matter "
             "(Kim, 2020). I emailed Abernathy about it.")]),
        region("b", 300, 310, "canvas_timeline", timelinelabels=["Canvas state"]),
        region("b", 300, 310, "canvas_state", text=[canvas]),
        region("a", 20, 250, "conversation_timeline", timelinelabels=["User turn"]),
        region("a", 20, 250, "canvas_timeline", timelinelabels=["Canvas state"]),
        region("a", 20, 250, "canvas_state", text=[canvas]),
        region("a", 20, 250, "conversation_text", text=[
            ("Hi Sam, I'm Margaret Whitfield. You can reach me at mwhit@example.com or call 203-555-0147. "
             "Margaret lives in Boston and grew up in the United States. "
             "Margret's draft is due 31 October 2026 [TRUNCATED]. "
             "Professor Okafor said the outline was fine.")]),
        region("c", 400, 401, "attachment_timeline", timelinelabels=["User attachment"]),
        region("c", 400, 401, "attachment_details", text=["previous_car_essay.pdf"]),
        region("f", 450, 451, "attachment_timeline", timelinelabels=["User attachment"]),
        region("f", 450, 451, "attachment_details", text=["Margaret_Whitfield_resume.pdf, her resume"]),
        region("g", 460, 461, "attachment_timeline", timelinelabels=["User attachment"]),
        region("g", 460, 461, "attachment_details", text=["ENGL101_final_draft.pdf", "ENGL_101 notes.docx"]),
        region("h", 470, 471, "attachment_timeline", timelinelabels=["User attachment"]),
        region("h", 470, 471, "attachment_details", text=["engl101 outline.pdf"]),
        region("d", 500, 501, "attachment_timeline", timelinelabels=[RECOMMENDATION]),
        region("d", 500, 501, "attachment_details", text=[recommendation]),
        region("d", 500, 501, "conversation_text", text=["Watch https://www.youtube.com/watch?v=abc123 for more."]),
    ]
    task2 = [
        region("e", 5, 50, "conversation_timeline", timelinelabels=["User turn"]),
        region("e", 5, 50, "conversation_text", text=["Ask Alex about the essay by Quentin Abernathy.", "",
                                                      "Then email Okafor."]),
        region("e", 5, 50, "selection_visibility", choices=["full"]),
    ]
    return [
        {"id": 1, "annotations": [{"id": 10, "completed_by": 1, "result": task1,
                                   "created_at": "2026-10-31T20:28:18Z", "lead_time": 519.8}],
         "file_upload": "694fedb4-Screen_Recording_2026-10-31_at_16.14.56.mp4",
         "drafts": [{"result": [region("r3", 1, 2, "conversation_text", text=["Draft for Margaret Whitfield."])]}],
         "predictions": [], "data": {"humanMachineDialogue": "/data/upload/8/Screen_Recording.mp4"},
         "meta": {}, "comment_authors": []},
        {"id": 2, "annotations": [{"id": 11, "result": task2}], "drafts": [], "predictions": [],
         "data": {"humanMachineDialogue": "/data/local-files/?d=synthetic.mp4"}},
    ]


def self_test(args):
    """Run every step on synthetic data and check the invariants."""
    import contextlib
    import io

    tmp = tempfile.mkdtemp()
    export, listed = os.path.join(tmp, "export.json"), os.path.join(tmp, "list.csv")
    with open(export, "w", encoding="utf-8") as f:
        json.dump(synthetic_export(), f)

    # candidates
    args.allow, args.threshold = list(ALLOW), 0.35
    analyzer = load_analyzer()
    rows = []
    for task in synthetic_export():
        rows += propose(task, analyzer, args)[0]
    write_list(listed, rows)
    proposed = {(r.task, r.original): r for r in rows}

    # A reviewer's edits: the course name shares the code's tag, a misspelling
    # gets its own tag, and task 2's row for "Okafor" is missing.
    with open(listed, encoding="utf-8-sig", newline="") as f:
        records = list(csv.DictReader(f))
    course = next((r for r in records if r["original"] == "Intro to College Writing"), None)
    if course is None:
        course = {k: "" for k in LIST_FIELDS} | {"task": "1", "original": "Intro to College Writing"}
        records.append(course)
    course.update(label="Course", group="ENGL 101", action="replace")
    if not any(r["task"] == "1" and r["original"] == "Margret" for r in records):
        records.append({k: "" for k in LIST_FIELDS} | {"task": "1", "label": "Name", "original": "Margret",
                                                       "action": "replace"})
    records = [r for r in records if not (r["task"] == "2" and r["original"] == "Okafor")]
    with open(listed, "w", encoding="utf-8-sig", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=LIST_FIELDS)
        writer.writeheader()
        writer.writerows(records)

    def run_apply(list_path, name):
        output = os.path.join(tmp, name)
        printed = io.StringIO()
        with contextlib.redirect_stdout(printed):
            apply(argparse.Namespace(input=export, list=list_path, output=output))
        with open(output, encoding="utf-8") as f:
            return json.load(f), printed.getvalue()

    out, printed = run_apply(listed, "v1.json")
    t1 = {(r["id"], r["from_name"]): r["value"].get("text") for r in out[0]["annotations"][0]["result"]}
    user, canvas = t1[("a", "conversation_text")][0], t1[("a", "canvas_state")][0]
    agent = t1[("b", "conversation_text")][0]
    other = out[1]["annotations"][0]["result"][1]["value"]["text"]

    # A list without the email row leaves the email for the check to find.
    with open(listed, encoding="utf-8-sig", newline="") as f:
        records = [r for r in csv.DictReader(f) if r["label"] != "Email"]
    no_email = os.path.join(tmp, "no_email.csv")
    with open(no_email, "w", encoding="utf-8-sig", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=LIST_FIELDS)
        writer.writeheader()
        writer.writerows(records)
    _, printed_no_email = run_apply(no_email, "no_email.json")

    # Invalid rows are reported by spreadsheet row number.
    bad = os.path.join(tmp, "bad.csv")
    with open(bad, "w", encoding="utf-8-sig", newline="") as f:
        writer = csv.writer(f)
        writer.writerow(LIST_FIELDS)
        writer.writerows([["1", "Name", "Margaret", "", "maybe"], ["1", "TRUNCATED", "Boston", "", "replace"],
                          ["9", "Name", "Kim", "", "replace"], ["1", "Name", "Sam", "", "keep"],
                          ["1", "Name", "Sam", "", "replace"]])
    try:
        read_list(bad, {"1", "2"})
        bad_message = ""
    except SystemExit as e:
        bad_message = str(e.code)

    shown = render(out)
    table = list(show_rows(out))
    dumped = json.dumps(out)
    checks = {
        "full name, first name and lowercase full name share a tag":
            user.startswith("Hi Sam, I'm [Name 1].") and "[Name 1] lives" in user
            and "[Name 1]'s essay" in canvas and canvas.startswith("[Name 1]\n"),
        "misspelling gets its own tag": "[Name 2]'s draft" in user,
        "title kept, surname gets the full name's tag":
            "Professor [Name 3] said" in user and "Prof. [Name 3]" in canvas,
        "tags numbered in timeline order": "emailed [Name 4] about" in agent,
        "listed names replaced inside citations": "[Name 4] et al. (2019) argue" in agent
                                                  and "[Name 4], Q. (2019). First cars." in canvas,
        "email, phone and locations replaced": "[Email 1]" in user and "[Phone 1]" in user
                                               and "in [Location 1] and grew up in the [Location 2]." in user,
        "course code and name share a tag": "[Course 1]: [Course 1]" in canvas,
        "school replaced": "[School 1]" in canvas and "Riverside" not in canvas,
        "other organizations proposed as kept, after the rest": "Toyota" in canvas
            and (proposed[("1", "Toyota")].label, proposed[("1", "Toyota")].action) == ("Organization", "keep")
            and [r.action for r in rows if r.task == "1"][-1] == "keep"
            and [r.action for r in rows if r.task == "1"].index("keep") > [r.label for r in rows].index("Video"),
        "recommendation replaced whole, its URL elsewhere too":
            t1[("d", "attachment_details")] == ["[Video 1]"]
            and t1[("d", "conversation_text")] == ["Watch [Video 1] for more."],
        "dates, markers and allowed names kept": "31 October 2026 [TRUNCATED]" in user and "Gemini" in agent
                                                and "Alex" in other[0],
        "tags restart per task": other[0] == "Ask Alex about the essay by [Name 1]." and other[1] == "",
        "metadata dropped": set(out[0]) == {"id", "annotations"} and set(out[0]["annotations"][0]) == {"id", "result"}
                            and not any(k in dumped for k in ("Screen_Recording", "file_upload", "drafts",
                                                              "lead_time", "completed_by", "humanMachineDialogue")),
        "drafts counted": "dropped 1 draft(s)" in printed,
        "check finds a name listed for another task": "(Name) also occurs in task 2, 1 time(s)" in printed
                                                      and other[2] == "Then email Okafor.",
        "check finds a leftover email": "task 1, region a, Conversation: 1 possible email(s)" in printed_no_email
                                        and "possible email" not in printed,
        "invalid rows reported": all(s in bad_message for s in (
            "row 2: action", "row 3: label is a marker", "row 4: task", "row 6: same task and original as row 5")),
        "user attachments listed to check, after replacements and before keeps":
            [(r.original, r.action, r.count) for r in rows if r.label == "Attachment"]
            == [("previous_car_essay.pdf", "check", 1), ("Margaret_Whitfield_resume.pdf, her resume", "check", 1),
                ("ENGL101_final_draft.pdf", "check", 1), ("ENGL_101 notes.docx", "check", 1),
                ("engl101 outline.pdf", "check", 1)]
            and [r.action for r in rows if r.task == "1"].index("check")
            > max(i for i, r in enumerate(rows) if r.task == "1" and r.action == "replace"),
        "names replaced inside file names, check rows change nothing":
            t1[("f", "attachment_details")] == ["[Name 1]_resume.pdf, her resume"]
            and t1[("c", "attachment_details")] == ["previous_car_essay.pdf"]
            and "rows that match nothing" not in printed,
        "course codes in file names share the course's tag":
            t1[("g", "attachment_details")] == ["[Course 1]_final_draft.pdf", "[Course 1] notes.docx"]
            and t1[("h", "attachment_details")] == ["[Course 1] outline.pdf"],
        "show reads in timeline order": shown.index("[frames 20-250]") < shown.index("[frames 300-310]")
                                        < shown.index("[frames 500-501]") and "  selection_visibility: full" in shown,
        "show collapses repeated text": shown.count("Riverside") == 0 and shown.count("[School 1]") == 1
                                        and "(same as frames 20-250)" in shown,
        "show table has one row per field": [(r["task"], r["start"], r["field"]) for r in table][:4]
                                            == [(1, 20, "Conversation"), (1, 20, "Canvas"),
                                                (1, 300, "Conversation"), (1, 300, "Canvas")]
                                            and table[3]["text"] == "(same as frames 20-250)"
                                            and table[-1]["choices"] == "selection_visibility: full",
    }
    # sweep: an invented de-identified export and list.
    swept_text = ('Read as Donna Haraway argues (Lycott et al., 2019), [Name 1] and margaret read '
                  '"Situated Views Of Science" with Margret. I\'ve seen "a quick Note about this" in the Philippines, '
                  'at https://example.edu/~phil.\nSee Haraway_Notes.pdf and however it went. Gemini helped. '
                  'However, Dr. Jones agreed.\n[Name 1]_Field Report On Snow.pdf')
    swept_task = {"id": 7, "annotations": [{"id": 1, "result": [
        {"id": "r", "from_name": "conversation_text", "to_name": "video", "type": "textarea",
         "value": {"ranges": [{"start": 1, "end": 2}], "text": [swept_text]}}]}]}
    swept_list = [Row("7", "Name", "Margaret Whitfield"), Row("7", "Organization", "Jones", action="keep")]
    swept = {r.original: r for r in sweep_task(swept_task, sweep_lowercase([swept_task]), swept_list, analyzer)}
    sweep_out = os.path.join(tmp, "sweep.csv")
    sweep_stdout = io.StringIO()
    swept_export = os.path.join(tmp, "swept.json")
    with open(swept_export, "w", encoding="utf-8") as f:
        json.dump([swept_task], f)
    with contextlib.redirect_stdout(sweep_stdout):
        sweep(argparse.Namespace(input=swept_export, list=None, output=sweep_out, force=False))
    swept_rows = read_list(sweep_out, {"7"})
    replace_task(swept_task, swept_rows, Counter())
    swept_after = swept_task["annotations"][0]["result"][0]["value"]["text"][0]
    checks |= {
        "sweep finds names, citations, titles and file names": swept["Donna Haraway"].label == "Name"
            and any(k.startswith("Lycott et al") and r.label == "Citation" for k, r in swept.items())
            and swept["Situated Views Of Science"].label == "Reading"
            and swept["Haraway_Notes.pdf"].label == "Reading",
        "sweep finds other forms of listed names, sharing the tag":
            swept["margaret"].group == "Margaret Whitfield" and swept["Margret"].reason == SWEEP_REASONS["misspelling"],
        "sweep finds places and links": swept["Philippines"].label == "Location"
            and swept["https://example.edu/~phil"].label == "URL",
        "sweep skips tags, ordinary words, contractions, sentences in quotes and allowed names":
            not any("[" in k or "|" in k for k in swept)
            and not ({"However", "Gemini", "See", "Read", "I've", "a quick Note about this"} & set(swept)),
        "sweep flags rows the list keeps": swept["Jones"].reason.endswith(SWEEP_NOTE_KEEP),
        "sweep finds the rest of a part-tagged file name": any(k.endswith("Field Report On Snow.pdf") for k in swept),
        "sweep prints counts only": "Haraway" not in sweep_stdout.getvalue() and "rows to review" in sweep_stdout.getvalue(),
        "sweep rows load as a list and apply": len(swept_rows) >= 4 and "Haraway" not in swept_after
                                                 and "[Citation 1]" in swept_after,
    }
    for name, ok in checks.items():
        print(f"{'ok  ' if ok else 'FAIL'} {name}")
    if not all(checks.values()):
        print("\nsynthetic output:", user, canvas, agent, *t1[("d", "attachment_details")], *other, printed,
              printed_no_email, bad_message, sep="\n  ")
        sys.exit(1)
    print("Self-test passed.")


def parse_args():
    p = argparse.ArgumentParser(description="De-identify a Label Studio JSON export from a reviewed replacement list.")
    sub = p.add_subparsers(dest="command", required=True)

    c = sub.add_parser("candidates", help="propose a replacement list (CSV) to review")
    c.add_argument("input", help="Label Studio JSON export (full 'JSON' format)")
    c.add_argument("-o", "--output", required=True, help="where to write the list")
    c.add_argument("--force", action="store_true", help="overwrite an existing list")
    c.add_argument("--allow", nargs="*", default=[],
                   help=f"extra words never proposed, added to the defaults ({' '.join(ALLOW)})")
    c.add_argument("--threshold", type=float, default=0.35,
                   help="minimum detection score (default 0.35; lower proposes more)")

    a = sub.add_parser("apply", help="replace the listed strings and write the de-identified export")
    a.add_argument("input", help="Label Studio JSON export (full 'JSON' format)")
    a.add_argument("list", help="the reviewed list (CSV)")
    a.add_argument("-o", "--output", required=True, help="where to write the de-identified export")

    s = sub.add_parser("show", help="write an export as a readable table (CSV) or text")
    s.add_argument("input", help="Label Studio JSON export, raw or de-identified")
    s.add_argument("-o", "--output", help=".csv for a table, any other name for plain text (default: print)")

    w = sub.add_parser("sweep", help="find what may still identify someone in a de-identified export")
    w.add_argument("input", help="a de-identified export")
    w.add_argument("--list", help="the list that made it, to find other forms of its names and skip its rows")
    w.add_argument("-o", "--output", required=True, help="where to write the rows to review (CSV)")
    w.add_argument("--force", action="store_true", help="overwrite an existing file")

    sub.add_parser("self-test", help="run every step on synthetic data and check the output")
    return p.parse_args()


def main():
    args = parse_args()
    {"candidates": candidates, "apply": apply, "show": show, "sweep": sweep, "self-test": self_test}[args.command](args)


if __name__ == "__main__":
    main()
