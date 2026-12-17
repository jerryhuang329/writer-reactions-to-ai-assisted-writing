# De-identifying Label Studio Exports

## Purpose

This guide describes how to turn a Label Studio JSON export into a de-identified copy that can be shared and analyzed.
Identifying details in the transcribed text are replaced with numbered tags such as `[Name 1]`, and everything other than the annotations themselves is removed.

The work is tool first, then manual.
`deid_export.py` proposes a replacement list, a person reviews and corrects it, and the tool applies the approved list to the whole export.
Most of the manual work is reading: reading the list, then reading the de-identified output and adding anything that was missed.
Automatic detection misses things and flags things it should not, so a person's review decides what is replaced.

Each export is processed on its own, from its own copy of the list, so the two annotators' exports never mix.

## 1. What Is Replaced

A transcript is one Label Studio task, which is one video.

| Label | What it covers | Example |
|---|---|---|
| `Name` | Every person's name: participants, professors, classmates, anyone else | `Margaret Whitfield` becomes `[Name 1]` |
| `Email` | Email addresses | `mwhit@example.com` becomes `[Email 1]` |
| `Phone` | Phone numbers | `203-555-0147` becomes `[Phone 1]` |
| `URL` | Links that are not a recommended source | a personal site or a shared document link |
| `Location` | Every place: cities, states, countries, regions, landmarks | `Boston` becomes `[Location 1]` |
| `Address` | Street addresses | `14 Elm Street` becomes `[Address 1]` |
| `School` | School, college and university names | `Riverside Community College` becomes `[School 1]` |
| `Course` | Course names and course codes; a course's name and code share one tag | `ENGL 101` and `Intro to College Writing` both become `[Course 1]` |
| `Video`, `Article`, ... | A source the agent recommended, labeled by its type | a recommended YouTube video becomes `[Video 1]` |
| `Citation` | A citation in any form, including reference list entries | `(Wong et al., 2020)` becomes `([Citation 1])` |
| `Reading` | Titles of readings, including in file names | `Situated Views.pdf` becomes `[Reading 1]` |
| `Class`, `Conference` | Course topics and conferences named in the text | a conference name becomes `[Conference 1]` |

Authors named in the text are replaced like any other name, including possessives (`Wong's`) and words made from a name.

For an agent recommendation, the whole Attachments field of that region is replaced by the tag.
The same source mentioned elsewhere in the transcript, for example its link in the conversation, gets the same tag.

## 2. What Is Kept

- **Dates**, including dates in essay headings.
- **Assistant and product names:** `Sam`, `Alex`, `Gemini`, `Canvas` and `Google` are never proposed for replacement.
- **Other organizations**, such as companies, unless they are a school.
- **Annotation markers** from the annotation guide: `[TRUNCATED]`, `[TABLE]` and `[LATEX]`.
- **Labels, region timing and choices**: the annotation structure itself.

Removed from the output entirely:

- **All metadata**: the video file name and path, timestamps, annotator IDs, annotation time, project IDs, comments and anything else outside the annotation results.
  Only each task's ID, each annotation's ID, and the annotation results are kept.
- **Drafts and predictions.** Only submitted annotations are kept.

## 3. Tags

- A tag is the label and a number in square brackets: `[Name 1]`, `[School 2]`.
- Numbers start at 1 in each transcript and are assigned in order of first appearance on the video timeline.
  `[Name 1]` in one transcript and `[Name 1]` in another are unrelated.
- Within a transcript, the same person, place or source gets the same tag every time it appears.
- A first name or surname on its own gets the same tag as the full name it belongs to: `Margaret` and `Margaret Whitfield` both become `[Name 1]`.
- Possessives stay readable: `Margaret's` becomes `[Name 1]'s`.
- A titled name keeps its title: `Prof. Daniel Okafor` becomes `Prof. [Name 3]`.
- A misspelled name gets its own tag for now.
  If `Margret` appears next to `Margaret`, `Margret` becomes `[Name 2]`.
  Flag a misspelling only when it is obvious or recurring; otherwise use your own judgment.

## 4. Workflow

Run each command from the repository folder.
Keep the list, the outputs and the text views next to the raw exports, not in the repository.
The list and the text view of the raw export contain the original text.

1. **Check the setup** on synthetic data:

   ```
   ./deid_export.py self-test
   ```

2. **Propose a list** from the export:

   ```
   ./deid_export.py candidates Complete_XX.json -o XX_list.csv
   ```

   This runs once per export.
   It refuses to overwrite an existing list, so reviewed rows are never lost; `--force` overrides that.

3. **Review the list** (Section 5): confirm, change or remove rows, and add anything missing.

4. **Apply the list** to make the first de-identified version:

   ```
   ./deid_export.py apply Complete_XX.json XX_list.csv -o Complete_XX.v1.json
   ```

   Only rows in the list are replaced; detection does not run again.
   The command then prints a check for likely misses (Section 7).

5. **Read the output** (Section 6):

   ```
   ./deid_export.py show Complete_XX.v1.json -o Complete_XX.v1.csv
   ```

6. **Fix and repeat.**
   Add anything missed to the list, fix any row that replaced too much, and repeat steps 4 and 5 until a full read finds nothing.
   Applying always starts again from the raw export, so it can be repeated as often as needed.

7. **Sweep for what is left:**

   ```
   ./deid_export.py sweep Complete_XX.v1.json --list XX_list.csv -o XX_sweep.csv
   ```

   This writes rows to review, in the list's columns, and prints counts only.
   It finds citations, links, file names, titles in quotes, people and places the model detects, and lowercase, all-caps or misspelled forms of listed names.
   Copy the real ones into the list with the right label, and repeat steps 4 and 5.
   A row marked as listed as keep is already in the list, so change its `action` there instead of copying it.

8. **Sign off.**
   The output counts as de-identified only after a full read finds nothing left to replace.

## 5. Reviewing the List

Open the list in Numbers, Excel or a text editor, and save it as CSV (UTF-8) when done.
Each row is one distinct string in one transcript.

| Column | Meaning | Edit it? |
|---|---|---|
| `task` | Task ID, one per video; `*` applies the row to every task in the export | yes, for added rows |
| `label` | Tag label, such as `Name` or `School` | yes |
| `original` | The exact text to replace | only for added rows |
| `group` | Rows in a task with the same label and group share one tag; empty means the row is its own group | yes |
| `action` | `replace`, `keep` or `check` | yes |
| `count` | How many times it occurs in the task | no |
| `reason` | Why it was proposed | no |
| `context` | Text around its first occurrence | no |

What to do with each row:

- **Confirm** a correct row by leaving it as it is.
- **Reject** a wrong row, such as a common word taken for a name, by setting `action` to `keep`.
  Prefer this over deleting the row: a kept row also stops a shorter row from matching inside it.
- **Relabel** a row by changing `label`, for example a school proposed as a `Location`.
- **Organizations:** names the model takes for an organization, without "University", "College" or a similar word in them, are proposed as `Organization` with `action` set to `keep`, after the other rows of their task.
  Most are companies, products, journals, or technical terms such as compound or protein names, and stay kept.
  For one that is a school, such as a school known by one word, set `label` to `School` and `action` to `replace`.
- **Sources:** a recommendation is proposed as `Video`; change the label for other source types, such as `Article`.
- **User attachments:** every user attachment entry is listed once as an `Attachment` row with `action` set to `check`, after the replacements of its task.
  A `check` row is a reminder to look at the entry and never changes the text.
  File names often contain names that the model does not detect, such as `Margaret_Whitfield_resume.pdf`.
  For a name you find, add a `Name` row for it; it is then also replaced inside file names, giving `[Name 1]_resume.pdf`.
  To replace the whole entry instead, set the row's `action` to `replace`, which gives `[Attachment 1]`.
- **Street addresses and course names** are not detected automatically; add them as rows with the `Address` or `Course` label.
  Course codes such as `ENGL 101` are proposed, including as written in file names (`ENGL101_essay.pdf`, `ENGL_101`), grouped so that every spelling shares one tag.
  A course row also matches the code written without a space or in lowercase, so an `ENGL 101` row replaces `ENGL101` and `engl101` too.
- **Link rows** that should share a tag by giving them the same `group`, for example a course name with the group `ENGL 101`.
  Rows proposed as part of a full name already have the full name as their group.
- **Add** a row for anything missed: the task ID, a label, the exact text as `original`, and `replace`.
  Use `*` as the task for a string that should be replaced in every transcript where it occurs.

How a row matches the text:

- A single word matches only with the same capitalization, so a `Will` row does not replace `will`.
  Add a separate row for a lowercase spelling of a name.
- Anything longer, such as a full name, an email or a link, matches in any capitalization and across line breaks.
- The words of a longer entry may also be joined as in a file name: `Margaret Whitfield` matches `Margaret_Whitfield`, `Margaret-Whitfield` and `Margaret.Whitfield`.
  Where letters meet digits, the separator may be missing: `ENGL 101` matches `ENGL101`.
- A row matches whole words only: `Kim` does not match inside `Kimball`.
  Underscores, dots and hyphens count as word boundaries, so `Kim` matches in `Kim_notes.pdf`.
- Where rows overlap, the longest match wins.

`apply` stops with a list of problems, by spreadsheet row number, if a row has an unknown task, an empty `original`, an action other than `replace`, `keep` or `check`, a label that is not letters and spaces, or the same `original` twice for one task.

## 6. Reading the Output

`show` writes the export as a table, one row per text field of each region, in timeline order.
The columns are `task`, `start` and `end` (frames), `labels`, `choices`, `field` (Conversation, Attachment, Selected context or Canvas) and `text`.
Open it in Numbers or Excel; filtering by `task` or `field` helps.
With an output name ending in `.txt` instead of `.csv`, `show` writes the same content as plain text.

A text identical to an earlier one in the same field of the same transcript is shown as `(same as frames X-Y)`, so each distinct text appears once.
This matters most for the canvas, which often repeats the whole document.
Read every row of every transcript.

Look for:

- names, places, schools, courses and sources that are still in plain text;
- tags in the wrong place, where a common word was replaced;
- two tags for one person or source, which need a shared `group`;
- one tag covering two different people, which need separate rows.

`show` also works on a raw export, which is easier to read than the JSON.

## 7. The Check After Applying

After writing the output, `apply` prints row numbers and locations, never the text itself, for:

- **Rows that match nothing**, usually a typo in an added row.
- **A replaced string that also occurs in another transcript** where the list has no row for it.
  Add a row for that task, or set the row's task to `*`.
- **Emails, links and phone numbers left in the text**, by task, region and field.
  A string listed with `action` set to `keep` is not reported.

The check finds patterns, not every miss.
Reading the output in full (Section 6) is still required.
