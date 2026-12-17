# Affinity Diagram Setup in Miro

## Purpose

This guide describes how to put the annotated conversations on a Miro board as sticky notes for affinity diagramming.
Each sticky note is one turn of a conversation.
A note shows either the turn itself or a short description of the turn's key action.
Its ID is a link to a page on your own computer with the full turn and the conversation before it, for when you want more context.

The tools are in `affinity/`:

- `affinity.py cards` builds the cards from the de-identified exports.
- `affinity.py context` and `affinity.py canvas` write a full-context view and a canvas column for coding the cards.
- `affinity.py serve` shows each card's page in your browser.
- `push_to_miro.sh` puts the cards on a Miro board.

Use only de-identified exports.

## 1. One-Time Setup

### Miro access token

1. In Miro, open your profile settings, then **Your apps**, and create a new app.
2. Under **Permissions**, tick only `boards:read` and `boards:write`.
   No other permission is needed.
3. Click **Install app and get OAuth token** and pick the team the boards will live in.
4. Copy the token.
   This is the access token the script asks for.

Keep the token private:

- Never save it in a file in the repository or paste it into a chat.
- Paste it only when `push_to_miro.sh` asks for it; the script does not show it or save it.
- If it leaks, revoke it and install the app again from the same page to get a new one.

Creating an app sets up a separate **Dev team** in Miro.
The token only works on boards in the team the app was installed to, so make your boards there.
To share boards with a partner, install the app to your normal team instead.

## 2. Choose What the Sticky Notes Show

There are three views.
Each one is its own card file and goes on its own board.

| Sticky notes show | Cards | Build with |
|---|---|---|
| The user turn | One per user turn | (default) |
| The agent output before each user turn | One per user turn | `--face agent` |
| Both user and agent turns, as separate notes | One per user turn and one per agent turn | `--agent-turns` |

- With `--agent-turns`, user notes are yellow and agent notes are light blue, in conversation order.
- Whatever a note shows, its page always has both the agent output before the turn and the full turn.
- A user note's ID looks like `S03-U07` (session 3, user turn 7) and an agent note's like `S03-A04`.

Other options:

| Option | Effect | Default |
|---|---|---|
| `--context-turns N` | How many runs of agent output to show on the page before a turn | 1 |
| `--sticky-chars N` | Shorten the sticky note text to about N characters; the page always has it in full (0 for no limit) | 280 |
| `--canvas` | Also show the canvas at that turn, and the canvas at the card before it, on its page | off |
| `--require-prior-agent` | Leave out user turns that come before any agent output | off |
| `--colour-by none\|session\|role` | One colour, one per session, or user and agent apart | role with `--agent-turns`, otherwise one colour |
| `--session SNN` | Only this session, such as `S03`; repeat for more. IDs stay the same as in the full set | all sessions |
| `--force` | Replace an existing card file | off |

## 3. Build the Cards

Run every command in this guide from inside your copy of the repository (the `senior-project-f26` folder), wherever it is on your computer.

`cards` takes one or more de-identified exports, each written as `NAME=PATH`:

- `NAME` is a short name made of letters and digits, such as the annotator's initials.
  It is kept on each card so you can trace a card back to its export, and each export needs its own name.
- `PATH` is where that export is on your computer.

The commands below use two exports named `A` and `B` at `../export_A.json` and `../export_B.json`.
Replace those with your own names and paths, and list as many exports as you have.
`../` is the folder that contains the repository; the commands write the card files there too.
Keep card files outside the repository either way.

User turns only:

```
affinity/affinity.py cards A=../export_A.json B=../export_B.json -o ../cards.json
```

Agent output on the user turn notes:

```
affinity/affinity.py cards A=../export_A.json B=../export_B.json --face agent -o ../cards_agentface.json
```

Both user and agent turns:

```
affinity/affinity.py cards A=../export_A.json B=../export_B.json --agent-turns -o ../cards_both.json
```

Both user and agent turns, one session only (here `S01`), for a board of its own:

```
affinity/affinity.py cards A=../export_A.json B=../export_B.json --agent-turns --session S01 -o ../cards_S01.json
```

Both exports are treated as one dataset.
Sessions are numbered `S01` onwards across both, in the order given.
The command prints only the number of cards and sessions.

### Key action on the sticky notes

To put a short description of each turn's key action on the notes instead of the turn text, make a copy of a card file in three steps.
The original card file is left as it is, and each note's page still shows the full turn, with the key action above it.

1. Write a sheet with one row per card:

   ```
   affinity/affinity.py sheet ../cards_S01.json -o ../actions_S01.csv
   ```

2. Open the sheet in a spreadsheet app and fill in the `action` column for every row.
   Leave the `id` column as it is.
   An action written as a verb, a colon and a short phrase, such as `Request: check spelling mistakes`, shows the verb in bold.
   Write each action from the full turn and its context, as shown by `affinity.py context` (below), not from the sticky note text.
3. Make the copy:

   ```
   affinity/affinity.py actions ../cards_S01.json --sheet ../actions_S01.csv -o ../cards_S01_actions.json
   ```

   It stops with an error if a card has no action.

`actions` takes any CSV with an `id` and an `action` column, so a sheet of codes made another way, such as a codes CSV with `Code: description` in its `action` column, works the same way.

Serve and push the copy like any other card file, onto a new board.
For every session at once, build the cards without `--session`, write one sheet for all of them, and push the copy with the `clusters` layout to group the notes by key action.

### Full-context view for coding

Code each turn from everything around it, never from a shortened view.
Build the cards with every turn and the canvas, then write the view:

```
affinity/affinity.py cards A=../export_A.json B=../export_B.json --agent-turns --canvas -o ../cards_full.json
affinity/affinity.py context ../cards_full.json -o ../context_full.txt
```

Each card appears in conversation order with:

- the card it follows, which is printed just above it;
- the turn in full;
- the selected text of an Ask Gemini request and any attachment;
- what changed in the canvas across the turn, word by word: removed words as `[-...-]` and added words as `{+...+}`, each with a few unchanged words around it.

The diff compares each card's canvas with the card before it.
The annotation guide records the full canvas on a user turn but only the visible new or changed part on an agent turn, so a diff between a user card and an agent card can show text as removed or added back when it was not.
Check any change that matters against the two canvases on the card's page from `serve`.

Add `--session S03` (repeatable) to write only some sessions.

### Canvas column

To give each card's canvas state as a column, for example next to a sheet of descriptions:

```
affinity/affinity.py canvas ../cards_full.json -o ../canvas.csv
```

It writes `id` and `canvas`, one row per card, and prints the counts for user and agent cards:

| `canvas` | Meaning |
|---|---|
| `recorded` | The turn has its own Canvas state |
| `recorded, truncated` | The same, with a `[TRUNCATED]` marker, so part of the canvas was not visible |
| `carried` | No Canvas state was recorded on this turn, so the last recorded one carries forward |
| `none yet` | No canvas has been recorded so far in the session |

The card file must be built with `--canvas` by the current `cards`, which records on each card whether its canvas is its own or carried forward.
A card file built before that stops with an error; build it again with the same command.

## 4. Start the Card Pages

In a first terminal, go to your copy of the repository, start the pages for the card file you are using, and leave it running.
Replace `path/to/senior-project-f26` with where the repository is on your computer.

```
cd path/to/senior-project-f26
affinity/affinity.py serve ../cards_both.json
```

- Open `http://localhost:8000/` to see every card, with previous and next links on each page.
- With a card file built with `--canvas`, each page shows the canvas before the turn (at the card before it) and at the turn.
  An agent turn's canvas holds only the visible new or changed part, as the annotation guide asks.
- The links on the sticky notes open only while this runs, and only on the computer running it.
  A partner who wants working links runs `serve` with the same card file.
- One `serve` shows one card file.
  Stop it with Ctrl+C and start it with another file to switch.

## 5. Make the Board and Add the Cards

1. In Miro, in the team the app was installed to, make a new private board and name it, for example `test`.
   The script never creates a board, so it has to exist first.
2. In a second terminal, run the script with the card file to add:

   ```
   cd path/to/senior-project-f26
   affinity/push_to_miro.sh ../cards_both.json
   ```

   Without a file name, it uses `cards.json` in the folder that contains the repository.
3. Answer its questions one at a time, pressing Enter after each:
   - **Board name [affinity-test]:** type your board's exact name, such as `test`.
     Pressing Enter uses `affinity-test`.
   - **How many cards to add (Enter for all):** press Enter for all.
     A number such as `10` adds only the first cards, which is useful for testing a new board or setting.
   - **Layout, sessions, spiral or clusters [sessions]:** press Enter for `sessions`, or type `spiral` or `clusters`.
   - **Paste the Miro access token:** paste it and press Enter.
     Nothing shows while you paste.

Run the script by itself and answer each question separately.
Pasting several lines at once sends them as answers to the token question.

The script prints its progress:

```
looking for the board `test` ...
checking which cards are already on the board ...
added 1 of 120: S01-U01
...
```

### Layouts

| Layout | Arrangement | Good for |
|---|---|---|
| `sessions` | Each session in its own block of rows, in conversation order, up to 10 notes per row | Reading each conversation in order |
| `spiral` | All notes on one spiral from the centre | Seeing the whole set at once before grouping |
| `clusters` | One frame per code (the part of the key action before the colon), largest first, titled with the code and its number of notes; notes from every session mix inside a frame | Grouping by key action; needs a card file from `affinity.py actions` |

To move a session as one unit, select its block in Miro and wrap it in a frame named after the session.

### Adding more cards after an initial board has been populated

- Cards already on the board are skipped, so the script can be run again to add the rest.
- Each note's position comes from the whole card file, so later notes fill their own places.
- After rebuilding a card file with different options, use a new board: the IDs and positions can change, and notes already on a board are not updated.

## 6. Troubleshooting

| Symptom | Fix |
|---|---|
| `No board with name ...` | The board name does not match exactly, or the board is in a different team from the app. |
| The script waits with no output | It is waiting for an answer; type it and press Enter. The first run may also take up to 30 seconds while it installs the Miro package. |
| It stops after `checking which cards are already on the board` | Press Ctrl+C and note the last message printed; each request gives up after 30 seconds. |
| A sticky note's link does not open | Start `serve` with the same card file the board was made from. |
| The link on a sticky note is not clickable | Add the cards to a new board with `affinity/affinity.py push <card file> --board <name> --link plain`. |
| Text sizes differ a lot between notes | Miro shrinks text to fit each note. Zoom in, or rebuild with a smaller `--sticky-chars` and use a new board. |
| `<card file> exists` | Add `--force` to the `cards` command to replace it. |
| `Miro (403 Forbidden); response says the request was blocked` | Miro refused the request. Notes added so far stay on the board. Run the same command again; it skips notes already on the board. If it stops again, note the last line printed and the `Miro's response` line below the error. |

## 7. Running Tool tests

The self-test runs everything on invented data and never contacts Miro:

```
affinity/affinity.py self-test
```
