# Characterizing Writer Reactions to LLM Responses in AI-Assisted Writing

CPSC 4900 - Yale University Senior Project (Department of Computer Science).

Author: Jerry Huang · Advisor: Dr. Marynel Vázquez · Annotation collaborator: Humphrey Xu

This project reconstructs Zoom screen recordings of AI-assisted writing sessions from a prior study (Mai Blaustein, Yale Senior Thesis) into turn-level records, categorizes every turn, and labels how users reacted to each agent response.
The recordings, annotations and survey data are not included.

## Repository layout

- Annotation in Label Studio: `run_label_studio.sh`, `label_studio_config.xml`, `annotation_patterns.md`
- OCR transcription helper: `snip_ocr.py`, `setup_snip_ocr.sh`
- De-identification: `deid_export.py`, `deidentification_guide.md`
- Affinity diagramming in Miro: `affinity/`, `affinity_guide.md`
- Turn categories: `codebook.md`
- Reaction labels: `jerry_huang_thesis_reaction_labels.md`
- Design notes: `SYSTEM_DESIGN.md`

## Environment

macOS on Apple Silicon with Homebrew.

```
./setup_snip_ocr.sh
```

This installs the Python environment, Ollama and the patched `glm-ocr` model.
Full steps are in `SETUP.md`.

## Running

Each step runs on the output of the step before it.

1. Annotate: `./run_label_studio.sh`, then `.venv/bin/python snip_ocr.py --loop` to transcribe on-screen text.
2. De-identify an export: `uv run deid_export.py candidates`, review the list by hand, then `uv run deid_export.py apply` (see `deidentification_guide.md`).
3. Build cards: `affinity/affinity.py cards A=<export_A.json> B=<export_B.json> --agent-turns -o cards.json`
4. View card pages: `affinity/affinity.py serve cards.json`
5. Push to Miro: `affinity/push_to_miro.sh cards.json`
6. Categorize turns with `codebook.md` and label reactions with `jerry_huang_thesis_reaction_labels.md`.

Self-tests on synthetic data: `uv run deid_export.py self-test` and `affinity/affinity.py self-test`
