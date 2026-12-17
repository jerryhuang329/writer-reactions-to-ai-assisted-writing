# Setup

How to set up Label Studio and the OCR snip tool on your own Mac, so both halves of the corpus are transcribed the same way.

## Requirements

- A Mac with Apple Silicon (M1 or later).
- [Homebrew](https://brew.sh).
- About 5 GB of free disk space: 2.2 GB for the OCR model, plus 2.2 GB temporarily while it is patched.

## One-time setup

1. Clone the repo and put your recordings in `data/`.

2. Run the setup script from the repo folder:

   ```
   ./setup_snip_ocr.sh
   ```

   It installs the Python environment, installs Ollama and runs it as a background service, downloads the `glm-ocr` model, patches it, and runs a test on a synthetic image.
   It is safe to run again at any time.

3. Change two macOS settings by hand:
   - **Screen Recording:** System Settings > Privacy & Security > Screen Recording.
     Turn on the app you will run the snip tool from (VS Code, Terminal, or iTerm), then quit and reopen that app.
   - **Handoff off:** System Settings > General > AirDrop & Handoff.
     Turn off "Allow Handoff between this Mac and your iCloud devices".

4. Create the Label Studio project:
   start Label Studio (below), create a project, and paste the contents of `label_studio_config.xml` into Settings > Labeling Interface > Code.

## Each session

Ollama starts on its own when you log in.
Open two terminals in the repo folder:

```
./run_label_studio.sh                   # terminal 1, then open http://localhost:8080
.venv/bin/python snip_ocr.py --loop     # terminal 2
```

To transcribe a turn:

1. Pause the video on the moment you want, after the text has finished appearing.
   Make the video as large as you can first; bigger text gives more accurate OCR.
2. Click into terminal 2 and press Enter.
   This is different from pressing Cmd+Shift+4 yourself which is just a regular snip screenshot.
3. Drag a box around the text.
   Esc cancels.
4. After a few seconds the text is on your clipboard.
   Paste it into the right field in Label Studio.
5. **Proofread it against the video and fix it by hand.**
   OCR can misread or normalize characters.

The first snip of a session takes 10 to 20 seconds while the model loads.
After that, a snip takes 1 to 3 seconds.
Type `q` and Enter to quit the loop.

## What the OCR does and doesn't do

- It reads one still image: whatever is inside the box you drag.
  It never opens the video file.
- It copies the text exactly as recognized.
  It does not fix spelling or grammar.
- It writes math and symbols as LaTeX, for example `500 $ ^{\circ} $ C` for 500°C.
  Follow the annotation guide's convention when you correct it.
- It usually joins lines that were only wrapped by the width of the chat pane.
  If it doesn't, `--unwrap` joins them.
- `--escape-newlines` copies the text as one line, with each line break written as the two characters `\n` (a paragraph break becomes `\n\n`).
- A long response that scrolls needs one snip per screen.

## De-identifying an export

`deid_export.py` replaces names, emails, places, schools, courses, recommended sources and similar details in a Label Studio JSON export with tags like `[Name 1]`, from a replacement list that a person reviews.
It runs locally with [Presidio](https://microsoft.github.io/presidio/) and a spaCy model.
The rules and the review steps are in [deidentification_guide.md](deidentification_guide.md).

The first run downloads about 400 MB into uv's cache, separate from `.venv`.
Check the setup on synthetic data:

```
./deid_export.py self-test
```

Then, from Label Studio, use Export > JSON (not JSON-MIN) and run:

```
./deid_export.py candidates export.json -o list.csv            # propose a list, then review it
./deid_export.py apply export.json list.csv -o export.v1.json   # replace, then check for misses
./deid_export.py show export.v1.json -o export.v1.csv           # read the result as a table
```

- The list and the text view of a raw export contain the original text, so keep them next to the raw export.
- The output keeps only the annotation results; file names, timestamps and other metadata are dropped.
- Automatic detection misses things and proposes some ordinary words.
  Read the output in full before treating it as de-identified.

## Affinity diagram in Miro

`affinity/` puts the de-identified conversations on a Miro board as sticky notes, each linking to a page on your own computer with the full turn and the conversation before it.
The Miro token, the three sticky note views, and the step-by-step commands are in [affinity_guide.md](affinity_guide.md).

## Codebook

The turn categories are in [codebook.md](codebook.md), and the reaction labels for agent turns are in [jerry_huang_thesis_reaction_labels.md](jerry_huang_thesis_reaction_labels.md).
Use them as references for future work, not as fixed schemes.

## Troubleshooting

| Symptom | Fix |
|---|---|
| "Can't reach Ollama on localhost" | `brew services restart ollama` |
| "Output hit the 8192-token limit" | The model isn't patched, usually because `ollama pull glm-ocr` was run. Re-run `./setup_snip_ocr.sh`. |
| The snip is just your desktop wallpaper or an empty window | Screen Recording is off for the app running the script. Turn it on, then quit and reopen the app. |
| A very long snip hits the token limit | Snip less text at once, or raise the limit with `--max-tokens 16384`. |

Never run `ollama pull glm-ocr`.
It replaces the patched model with the stock one, which repeats its output until it hits the limit.
The patch works around [ollama/ollama PR #17195](https://github.com/ollama/ollama/pull/17195), which is not merged as of Ollama 0.34.4.
