# Annotating Gemini Session Recordings in Label Studio

## Purpose

Use Label Studio to record what the user submits, how the agent responds, and
the associated canvas content and attachments visible in a screen recording.
The recording is the source of truth. Do not infer hidden text or reconstruct
missing content from what would make sense in the conversation.

This guide describes annotator actions and decisions. Label Studio handles
record IDs, saved results, and export formatting automatically; annotators do
not need to write or edit JSON.

## Before You Begin: Load the Labeling Template

Set up the project's labeling interface before creating annotations. This guide
uses the controls defined in [label_studio_config.xml](label_studio_config.xml).

1. Create or open your project in Label Studio.
2. Go to **Settings → Labeling Interface → Code**.
3. Open `label_studio_config.xml` from this repository in a text editor, copy its
   entire contents, and paste them into the labeling-interface code editor.
4. Save the interface.
5. Open a video task and confirm that the video player and these sections appear:
   **Conversation**, **Attachments and Recommendations**, **Selected Canvas
   Context**, and **Canvas**. Region-specific fields or choices may appear only
   after selecting a timeline region and the applicable label.

This is a one-time setup per project, not something to repeat for each video.
If your project is already configured with this template, proceed to annotation.

The template expects each task's video reference in the `humanMachineDialogue`
field. Use the project's prepared task JSON files to import videos; see
[SETUP.md](SETUP.md) for the local setup instructions. Pasting the XML configures
the interface—it does not import a recording.

## 1. What You Annotate

The basic unit is a **user turn or agent turn**, represented by a time range on
the video timeline. A turn can contain several kinds of information:

| Interface section | What to record |
|---|---|
| Conversation | Select **User turn** or **Agent turn** and transcribe the message. |
| Attachments and Recommendations | Record user attachments or agent recommendations associated with the turn. |
| Selected Canvas Context | Record the highlighted content used in an **Ask Gemini request**, when applicable. |
| Canvas | Select **Canvas state** and record the observable canvas state at the end of the turn. |

These are complementary parts of a turn, not mutually exclusive turn types.
A user turn may include a message, an attachment, selected canvas context, and
a canvas snapshot. An agent turn may include a message, a recommendation, and
a canvas snapshot.

Use one conversation role per turn: **User turn** or **Agent turn**, not both.
Apply **User attachment** to user turns and **Agent recommendation** to agent
turns. The interface may allow other combinations; check the role yourself.

## 2. Create and Fill a Turn

1. Open the recording in Label Studio and watch the interaction you will annotate.
2. Select **User turn** or **Agent turn** and create a timeline range using the
   boundaries below. Use a range for an interaction, rather than a single-frame point.
3. Select the resulting region before entering its conversation text.
4. While that same turn region is selected, apply the applicable additional
   labels and fill their text fields. This associates the message, attachments,
   selected context, and canvas state with the same interaction.
5. Use the corresponding text field for each category. Do not paste canvas text
   into the conversation field or an attachment description into the canvas field.
6. Commit text entries using the field's **Add** control or its supported keyboard
   action, where applicable. Select another region and return to confirm that
   the text is saved on the intended turn.
7. Review the task and click **Submit** to save the annotation.

Text fields are region-specific. If a field is not visible, select the turn and
its relevant category label first. Additional labels on the selected region
describe that turn; they do not necessarily create separate timeline events.

## 3. Set Turn Boundaries

Use the video's playback position and Label Studio's timeline to locate events.
Set each boundary at approximately the exact video frame when the event occurs,
using the closest frame available on the timeline. Do not round to whole seconds
or interpret numbers from an export as playback seconds.

### User turn

- **Start:** the first meaningful input action after the preceding agent response
  finishes: typing or editing the prompt, adding an image/file, editing the canvas,
  or beginning the selection used for an Ask Gemini request.
- **End:** the moment the user submits the request, by pressing Enter, clicking
  Send, or using the equivalent submission action.
- Clicking into an empty text box, moving the pointer, or merely opening a menu
  does not by itself start a turn.
- Transcribe the submitted message, not every intermediate draft or keystroke.

### Agent turn

- **Start:** the submission moment that ends the user turn. Include the waiting
  period before the first output appears.
- **End:** when the response finishes, including any canvas update that belongs
  to that response. Do not stop at the first streamed word.
- Transcribe the final observable response, not each intermediate streaming state.

Normally, the user turn ends where the agent turn starts. Idle time after an
agent response need not be included in the next user turn. If user acts while the agent is still responding, end the turn and start a new user turn when the user starts typing.
## 4. Transcribe Conversation Text

- Enter the user's submitted prompt or the agent's response in the Conversation
  text field. This field is used for both roles.
- Preserve the original wording, spelling mistakes, capitalization, punctuation,
  and meaningful paragraph breaks. Do not summarize or improve the writing.
- If a message scrolls, inspect the relevant portions of the recording and
  combine the visible pieces in reading order without duplicating overlaps.
- If part of the message cannot be recovered, place **[TRUNCATED]** exactly
  where that content belongs. The missing portion may be at the beginning,
  middle, or end; use a marker at each separate gap.
- Keep separate messages distinguishable. If multiple user messages precede one
  agent response, do not silently rewrite them into a single message.
- For an attachment-only request, leave conversation text empty if there is no
  visible message; record the attachment in its own field.

OCR may assist transcription, but every pasted result must be checked against
the recording. OCR can omit text, change punctuation, or correct a typo that
should have been preserved.

## 5. Record Canvas State

Select **Canvas state** on the relevant turn and use the Canvas text field.
There is one canvas label; the conversation role determines the snapshot timing:

- On a **User turn**, record the canvas state at submission, before the agent
  responds.
- On an **Agent turn**, record the canvas state after that response completes,
  focusing on the agent's new or changed canvas content that is visible.

For an agent turn, do not transcribe unchanged, pre-existing canvas content just
to repeat the full document. Record only the portion of the agent's changes that
can be seen. If a change continues off-screen or is cut off, transcribe the
visible part and mark the missing portion with **[TRUNCATED]** at its position.
Do not manually write a character-level diff or combine old and new wording into
a document state that never existed.

There is no separate full/partial/absent/not-observed selector for Canvas in the
interface. Express completeness through the Canvas state annotation:

- If canvas content is visible, add a **Canvas state** point and transcribe the
  content relevant to that turn.
- If the complete relevant content is visible, enter it without a truncation
  marker.
- If the content continues off-screen, is cut off, or is only partly readable,
  transcribe the visible portions and use **[TRUNCATED]** at each missing point,
  following the placement rule in Section 4.
- If no canvas content is visible at the snapshot, do not invent text. Do not
  infer that a canvas does not exist merely because it is not shown.

## 6. Attachments and Recommendations

- **User file:** select **User attachment** and record its displayed filename
  and file type when visible. A filename does not imply that its contents were
  transcribed.
- **User photo/image:** give a short description of plainly visible content.
  If you cannot make it out, write **Image attached; contents unclear.**
- **Agent recommendation:** select **Agent recommendation** and record
  the displayed video title. Include its URL or video ID if readable in the
  recording; do not invent or search for a missing link.

## 7. Ask Gemini Selected Context

When the user highlights canvas content and submits an Ask Gemini request:

1. Include the request in the user turn and apply **Ask Gemini request** to that
   selected turn.
2. Put the submitted prompt in the Conversation text field.
3. Put the highlighted passage in the Selected Canvas Context text field.
   Transcribe only the selected text, not all text in the canvas viewport.
4. If part of the selected context cannot be recovered, use **[TRUNCATED]** at
   that gap, following the placement rule in Section 4.

## 8. Formatting in Text Fields

- Type normal quotation marks, bullets, Unicode characters, and emojis as shown.
  You do not need to escape them for JSON.
- Use actual line breaks for paragraphs and lists, not literal backslash-n text.
  Visual wrapping alone does not necessarily mark a new paragraph.
- Preserve visible literal LaTeX and citation commands when they are part of the
  source. Do not add citation commands that are not present.
- For mathematical content displayed as **raw LaTeX**, transcribe the raw LaTeX
  exactly as shown.
- For mathematical content displayed as **compiled/rendered math**, use any of
  these three transcription forms:
  - Write the LaTeX expression, such as `$\phi$`.
  - For a simple expression or symbol, write the symbol itself, such as `φ`.
  - For a complicated expression, write `[LATEX]`.
- If a table appears anywhere in a message or canvas content, write `[TABLE]`
  in its place. Do not transcribe or recreate the table cells.
- Check symbols against the recording; do not assume OCR's LaTeX output is
  correct. Refer ambiguous notation for review.
