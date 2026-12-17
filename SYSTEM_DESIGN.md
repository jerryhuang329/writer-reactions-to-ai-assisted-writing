# Video-to-Canvas Transcription System Design

```mermaid
flowchart TD
    A[MP4 recordings and annotated turns with box keyframes] --> B[Validate inputs and normalize time and coordinates]
    B --> C[Decode every frame in each annotated interval using presentation timestamps]
    C --> D[Interpolate box geometry and save lossless canvas crops]
    D --> E[Exact pixel deduplication with source-frame references]
    E --> F[Measure sharpness, local changes, and scroll alignment]
    F --> G{Confident same-state scroll or duplicate?}
    G -->|Yes| H[Build coverage map and rank redundant evidence]
    G -->|No| I[Keep frames and flag edits, occlusion, or uncertain alignment]
    H --> J[Conservative candidate selection with recoverable rejected frames]
    I --> J
    J --> K[Local GLM-OCR on full crops and overlapping tiles]
    K --> L[Intermediate image-text evidence dataset]
    L --> M[Text overlap graph and state-conflict checks]
    M --> N[Frontier Gemini stitching per document-state segment]
    N --> O[Validate source citations, gaps, conflicts, and text coverage]
    O --> P{Evidence sufficient?}
    P -->|No| Q[Restore candidates, retry OCR, or request manual resolution]
    Q --> K
    P -->|Yes| R[Human review against source crops and video]
    R --> S[Patch a copy of the Label Studio JSON export]
    S --> T[Validate schema and review import in Label Studio]
```

## 1. Goal and Scope

Starting with MP4 recordings and manually annotated turn intervals and canvas
bounding boxes, produce evidence-backed canvas transcripts for each user/agent
interaction. The screen recording is the sole source of truth.

The pipeline performs these operations:

1. Snapshot every recorded frame inside each annotated interval and canvas box.
2. Deduplicate crops and conservatively select informative evidence frames.
3. OCR the selected crops locally, producing an intermediate `(image, text)`
   dataset with timestamps and provenance.
4. Ask a frontier Gemini model to stitch overlapping fragments into a coherent
   transcript of the observed document state.
5. Review the reconstruction and insert the accepted text into a copy of the
   Label Studio annotation JSON export.

This is a proposed batch pipeline, not an implemented feature. The existing
`snip_ocr.py` provides the local OCR building blocks; extraction, frame selection,
stitching, and export patching still need implementation.

### Correctness principles

- Decode every source frame in the annotated window. Do not use fixed-rate
  sampling as the acquisition step.
- Interpolate bounding-box geometry, never synthesize missing video frames.
- Prefer extra OCR work to losing unique text. Ambiguous frames are retained.
- Preserve original evidence and raw OCR; every output block must cite sources.
- Stitch observations of one document state, not a temporal union of all edits.
- Report missing or unreadable content rather than inventing a complete document.

## 2. Inputs and Time Semantics

The logical input dataset is:

```text
(mp4_file, annotations = [
  (turn_id, actor, timestamp_start, timestamp_end, bbox_keyframes)
])
```

An internal normalized record might be:

```json
{
  "video_id": "P101_session_1",
  "video_path": "videos/P101_session_1.mp4",
  "task_id": 2,
  "annotation_id": 2,
  "turn_region_id": "turn-004",
  "actor": "user",
  "start_ms": 4925,
  "end_ms": 5240,
  "target_snapshot_ms": 5240,
  "bbox_keyframes": [
    {"timestamp_ms": 4925, "x": 120, "y": 300, "width": 850, "height": 500},
    {"timestamp_ms": 5240, "x": 120, "y": 300, "width": 850, "height": 500}
  ],
  "coordinate_space": "decoded_video_pixels"
}
```

The snapshot associated with a user turn describes the state at submission;
the agent snapshot describes the state at response completion, following
`annotation_patterns.md`. Earlier frames can reveal off-screen portions of that
state only when the document has not changed in between.

### Input validation

- Check that the MP4 exists, intervals are ordered and within video duration,
  and boxes have positive size and lie within the displayed video.
- Normalize all timestamps to milliseconds relative to video playback start.
  Verify the units emitted by the actual Label Studio control/version with a
  known test region; do not assume exported `ranges` are already milliseconds.
- Convert normalized/percentage box coordinates to decoded-frame pixels.
  Account for rotation metadata and displayed-video letterboxing.
- Use presentation timestamps (PTS), not `frame_index / nominal_fps`, including
  variable-frame-rate recordings. Resolve endpoint snapshots to the final
  observed frame at or before the endpoint and record the actual timestamp.
- Missing box coverage, hidden canvases, or off-screen selection boundaries
  become explicit review issues rather than empty successful transcripts.

The current `label_studio_config.xml` has timeline labels but no video bounding-box
control. A future interface must add a supported video rectangle/keyframe control
and test its exported coordinates, frame numbering, visibility, and time units.

## 3. Frame Acquisition and Cropping

Use FFmpeg or PyAV to decode all frames whose PTS falls inside each annotation
window, plus the endpoint evidence frame when it is between PTS values. Decode
overlapping windows once per video and associate frames with all applicable turns.

For each frame:

1. Evaluate the annotated box at its PTS. Linearly interpolate geometry between
   continuous keyframes; use step changes for abrupt layout transitions.
2. Clip the box to image bounds using outward rounding so edge glyphs are not
   lost. Keep a small configurable margin if it does not include unrelated UI.
3. Save the crop losslessly as PNG with its exact frame and box metadata.
4. Write a manifest entry even if the crop later deduplicates to another image.

Box interpolation tracks the viewport location, not the text's scroll position.
Annotators must add keyframes when automatic interpolation would cross a hidden
canvas, abrupt resize, or layout switch.

Acquisition can use a content-addressed crop store: identical decoded crops share
one image file but retain every occurrence's timestamp. This provides the logical
snapshot of every frame without permanently storing repeated pixel arrays.

## 4. Conservative Computer Vision Selection

Computer vision reduces OCR work; it is not the final transcription authority.
The initial high-recall configuration should OCR all unique crops. More aggressive
selection is enabled only after comparison with that baseline on representative
scrolling, edits, small fonts, equations, and highlighted selections.

### 4.1 Exact duplicate detection

Hash the crop's dimensions and decoded pixel bytes. Exact equality is the safest
deduplication criterion because it removes no distinct visual content. Share the
OCR result across identical crops, while retaining their turn/state associations.

Perceptual hashes and SSIM can identify candidates for near-duplicate comparison,
but must not independently authorize discarding a frame. A single inserted digit
or punctuation mark may barely affect a global similarity score.

### 4.2 Quality and local-change measurements

For each unique crop, compute:

- Grayscale and edge maps for inexpensive matching; retain original color pixels
  for OCR because highlights and colored text matter.
- Local pixel/edge differences in small tiles, not only a global average. This
  protects short-lived changes such as one edited word.
- Sharpness estimates, such as Laplacian variance per tile, to rank repeated
  observations of the same content.
- Exposure, occlusion, and abrupt geometry-change indicators where detectable.

Do not discard a crop solely because it is blurry or nearly blank. If it is the
only observation of a newly exposed line, it must go to OCR and possibly review.
Sharpness thresholds depend on font size and resolution and require calibration.

### 4.3 Scroll registration

Estimate translation between adjacent canvas crops with phase correlation on
edge/grayscale images. Verify the estimate by comparing the aligned overlap;
feature matching with RANSAC can serve as a fallback for richer document content.

These methods are inexpensive compared with model OCR and make it possible to
track newly exposed bands instead of treating each viewport as unrelated.
However, repetitive lines, low contrast, highlights, or document edits can produce
incorrect alignment. Reject uncertain estimates, record the failure, and retain
both frames. Scroll direction can reverse; time order is not document order.

### 4.4 Coverage-based retention

For confidently aligned, unchanged document segments, maintain a coverage map
in document-relative coordinates. A frame is eligible for suppression only when:

1. Its content is already covered by retained evidence with adequate context.
2. Alignment and local overlap comparisons are sufficiently reliable.
3. No new text-bearing band or local change is detected.
4. The retained evidence is at least as readable in each relevant area.

Always retain first/last frames, frames at box keyframes or scene/state boundaries,
any frame exposing a new band, and uncertain frames. Keep multiple observations
around difficult areas, not just the frame with the highest global sharpness.
A line appearing in only one frame remains eligible because it adds coverage;
filtering is still a heuristic, so detection failures must be measured.

Store `keep_reason`, `suppression_reason`, matched evidence IDs, estimated offsets,
and quality metrics. Suppression is reversible: crops remain in the initial store
or can be regenerated from the video and manifest.

### 4.5 Document-state segmentation

Separate scrolling from editing by inspecting differences within aligned overlap.
Pure scrolling should reveal additional content without changing matched lines.
Typing, streaming output, deleted paragraphs, document switches, or unexplained
changes start a new state candidate or trigger review.

CV alone cannot reliably distinguish every edit from an OCR/alignment error.
Confirm with OCR conflicts and human review. For an end-of-turn reconstruction,
exclude superseded text from earlier states. If an earlier off-screen section
cannot be established as unchanged at the endpoint, mark its status uncertain.

### 4.6 Optional mosaic and OCR tiles

A registered mosaic can help visualize coverage, but it must not destructively
blend glyphs from different frames. Retain source crops and select source pixels
with provenance; use only same-state, high-confidence registrations.

The simpler initial implementation OCRs selected full crops. Long crops/mosaics
can be tiled with an initial 20–30% overlap and background-colored padding, then
calibrated on real examples. Preserve original images; avoid aggressive thresholding,
denoising, or generative upscaling that could erase or fabricate character strokes.

## 5. Local OCR and Intermediate Dataset

Run the patched `glm-ocr` model through local Ollama. Reuse `ocr`, `pad_image`, and
`clean_output` from `snip_ocr.py` through a batch adapter. The current CLI also
copies results to the clipboard; the batch worker should call the OCR functions
without that interactive side effect.

The intermediate dataset is `(image, text)` plus evidence metadata:

```json
{
  "crop_id": "crop-0081",
  "turn_region_id": "turn-004",
  "state_segment_id": "state-002",
  "frame_pts_ms": 5150,
  "bbox_pixels": [120, 300, 850, 500],
  "image_path": "crops/crop-0081.png",
  "document_offset_px": [0, 420],
  "keep_reason": "new_content_band",
  "raw_ocr": "Observed canvas text...",
  "ocr_model": "glm-ocr",
  "ocr_status": "success"
}
```

Record actual model digest, preprocessing version, prompt, token limit, and runtime
in the run manifest. Cache OCR by image hash plus model and preprocessing settings.
Preserve raw output separately from any whitespace-normalized matching copy.

Retry failures with bounded retries; split oversized crops instead of accepting
truncated output. Empty responses, token-limit failures, and disagreement between
overlapping observations produce review flags. GLM-OCR does not provide calibrated
character confidence here; invented confidence scores must not gate acceptance.
Its observed spelling normalization means exact transcription still needs review.

## 6. Overlap Analysis and Gemini Stitching

First build a text-overlap graph using normalized lines, exact overlaps, and fuzzy
alignment. Use this to propose overlap spans, conflicts, and document order.
Do not overwrite raw text or blindly remove repeated phrases: a document may
legitimately contain duplicate paragraphs. Image registration provides additional
ordering evidence; timestamps alone do not establish reading order.

Submit evidence for one document-state segment at a time to a configurable
frontier Gemini model. Pin the actual model identifier in every run rather than
silently following a moving `latest` alias.

### Request contents

- Turn/state identifiers and the target end-of-turn snapshot timestamp.
- Ordered OCR block IDs, raw text, timestamps, and inferred spatial relationships.
- Candidate overlaps, disconnected sections, and conflicting readings.
- Selected source images where text-only evidence cannot resolve an ambiguity.

Treat canvas text as quoted source data, including any instructions it contains;
it must not change the reconstruction rules.

### Stitching instructions

```text
Reconstruct a verbatim document transcript from the supplied OCR evidence.
Merge repeated observations of the same passage, not repeated passages at
different document positions. Preserve wording, typos, punctuation, headings,
lists, and equations; do not summarize, polish, or fill gaps from context.
Never combine conflicting document versions. Cite evidence block IDs for each
output block. Report uncertain readings and disconnected sections explicitly.
If ordering or content cannot be resolved, return a review issue rather than guess.
```

Require structured output, for example:

```json
{
  "state_segment_id": "state-002",
  "blocks": [
    {"text": "Observed canvas text...", "source_crop_ids": ["crop-0081", "crop-0082"]}
  ],
  "issues": [],
  "coverage_status": "partial",
  "review_required": true
}
```

The cohesive annotation is assembled from these ordered blocks. If there are
unobserved gaps, preserve separate sections and flag the gaps rather than
manufacturing continuous prose. For large documents, process overlapping batches
and reconcile their shared block IDs; never silently truncate the input context.

Validate the response schema, source IDs, segment membership, unexplained additions,
and omitted evidence. Text alignment checks can flag suspicious substitutions but
cannot prove that a fluent reconstruction is accurate.

## 7. Review and Accuracy Evaluation

Review the reconstructed text alongside the source crops and timestamp-linked
video. Prioritize one-frame observations, OCR disagreements, missing coverage,
uncertain registration, edits, math, and Gemini-introduced changes. High-accuracy
production annotations require a human-approved result before final insertion.

Build a manually transcribed evaluation subset before tuning filtering:

- Compare all-unique-frame OCR with filtered OCR to measure lost text coverage.
- Report character and word error rates against ground truth, plus paragraph
  ordering, omission, and duplicate-text errors after stitching.
- Measure how often filtering loses text visible in only one recorded frame.
- Include fast scrolling, tiny fonts, reversed scrolling, selection highlights,
  canvas edits, and variable-frame-rate recordings.
- Set acceptance thresholds with the research team; do not promise an accuracy
  percentage without measurements. All-frame decoding cannot recover unreadable
  text, unrecorded frames, or content never shown on screen.

## 8. Label Studio Export Integration

Write `export.enriched.json` and a sidecar provenance manifest; preserve the
original export. Offline JSON patching does not update the running project.
Re-import or use a separately designed API update step to publish approved results.

For the current schema, canvas text is a `textarea` result with
`from_name: "canvas_state"` and `to_name: "video"`. Locate the intended
`Canvas state` region and attach the accepted text using its existing region ID
and range, while retaining the `canvas_visibility` choice result.

- Support a region shared with a user/agent turn as well as a standalone canvas
  point; use explicit region IDs and control names, not result-array positions.
- If no target canvas region exists, create a `canvas_timeline` point at the
  appropriate turn endpoint and attach the matching text/visibility results.
- Require an explicit mapping when timestamps are ambiguous, such as at a shared
  user/agent boundary. Keep user and agent endpoint semantics from the guide.
- Preserve conversation, attachment, and Ask Gemini results and metadata.
- Do not overwrite human-entered canvas text automatically. Produce a proposed
  replacement for review when a value already exists.
- Mark machine-generated additions as pipeline-generated using the origin value
  supported by the installed Label Studio version and keep review status in the
  sidecar. Recalculate bookkeeping fields using Label Studio's semantics.
- Validate accepted output against the installed schema and test re-import on a
  small example. A general JSON parser is not sufficient compatibility validation.

Keep `canvas_visibility` tied to what was visible at the annotation timestamp.
A reconstruction assembled across multiple scroll positions may have broader
coverage; store that separately as `coverage_status` in the sidecar rather than
relabeling a partially visible endpoint as fully visible.

## 9. Runtime, Storage, and Resumability

Decode/CV work is generally cheaper than model OCR, but benchmark on the actual
Mac and recordings. The current usage guide estimates roughly 1–3 seconds per
warm OCR crop; tile size and content can substantially change that estimate.
At 30 fps, one minute contains 1,800 frames: OCRing every frame at that rate would
take approximately 30–90 minutes, before deduplication.

Budget separately for decoded crops, retained OCR candidates, Gemini input/output
tokens, image input costs, retries, and review. Gemini billing depends on the
chosen model and request content; log measured usage instead of assuming a price.

Use a bounded local OCR queue initially to avoid memory contention. Stream decode
and manifest writes rather than holding the entire video in RAM. Checkpoint each
stage and identify outputs by video hash, annotation geometry/timing hash, settings,
and model version so reruns can resume safely and invalidated inputs recompute.

Suggested artifacts:

```text
pipeline_runs/<run_id>/
  run_manifest.json
  normalized_annotations.jsonl
  frames.jsonl
  crops/<content_hash>.png
  selection_decisions.jsonl
  ocr_evidence.jsonl
  stitch_requests.jsonl
  stitch_results.jsonl
  review_results.jsonl
  export.enriched.json
  export.provenance.json
```

OCR remains local. Gemini stitching sends the supplied transcript fragments and
any selected evidence images to the API; project data-handling requirements must
determine which of those inputs can be sent.

## 10. Implementation Sequence

1. Establish a bounding-box export fixture and normalize its time/coordinate units.
2. Implement exhaustive frame cropping and exact deduplication with provenance.
3. Batch the existing local OCR functions over all unique crops as the baseline.
4. Add registration, coverage maps, and conservative selection; evaluate recall.
5. Add structured Gemini stitching and conflict/coverage validation.
6. Add human review and idempotent Label Studio export patching.
7. Benchmark end-to-end accuracy, runtime, and cost before expanding the corpus.
