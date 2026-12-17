# Draft Rubric: User-Reaction Sentiment in AI-Assisted Writing

**Status:** Draft for pilot annotation. Revise after reviewing 20–30 messages,
then freeze a version before the main labeling run.

## 1. What Is Being Labeled?

Label **the sentiment expressed by a user toward the immediately preceding AI
response or action**, including writing suggestions or edits.

Read the target user message and the preceding exchange to understand its meaning.
Base the label on what the user expresses—not whether you think the AI's response
was good or bad.

**Labels:** Positive, Negative, Neutral/mixed.

## 2. Label Definitions

### Positive

The user expresses approval, satisfaction, appreciation, or clear acceptance of
the AI's response.

Examples:

- “That's exactly what I was looking for.”
- “This version is much clearer.”
- “Great, now add a conclusion.”
- “Thanks, that answers my question.”

**Rule:** A follow-up request does not cancel explicit approval.

### Negative

The user expresses dissatisfaction, rejection, frustration, or an objection to
the AI's response.

Examples:

- “That isn't what I asked for.”
- “You removed my main argument. Undo that.”
- “This explanation is incorrect.”
- “I already told you not to rewrite that section.”

**Rule:** Polite wording does not cancel a substantive objection.

### Neutral/mixed

Use this label when the message:

- Expresses no clear approval or dissatisfaction.
- Gives another instruction, asks a question, or supplies information without
  evaluating the response.
- Contains substantive positive **and** negative reactions.

Examples:

- “Make the second paragraph shorter.”
- “The intended audience is undergraduate students.”
- “What does that term mean?”
- “The structure is better, but the evidence is inaccurate.”

For analysis, optionally record a secondary code of **neutral** or **mixed**,
while retaining the combined prediction label.

## 3. Boundary Rules

| Situation | Rule | Example and label |
|---|---|---|
| Revision request | Do not assume dissatisfaction merely because another edit is requested. | “Use a more formal tone.” → **Neutral/mixed** |
| Approval followed by a request | Retain positive when the request adds no criticism. | “Perfect, now shorten it.” → **Positive** |
| Polite rejection | Treat courtesy separately from substantive approval. | “Thanks, but that doesn't answer my question.” → **Negative** |
| Praise and criticism | Use mixed when both are substantive. | “The opening is strong, but the conclusion misses my point.” → **Neutral/mixed** |
| Correction | Negative when it explicitly identifies an error in the AI's output; new information alone is neutral. | “That date is wrong.” → **Negative** |
| Negative subject matter | Do not confuse the topic's emotion with a reaction to the AI. | “My essay discusses grief.” → **Neutral/mixed** |
| Continued interaction | Continuing the conversation does not establish satisfaction. | “Now write the next section.” → **Neutral/mixed** |
| Short acknowledgment | Use context to distinguish acceptance from simple acknowledgment. If unclear, do not infer approval. | “Okay.” → usually **Neutral/mixed**, unless clearly approving a proposed action |
| Frustration with something else | Count it only if directed toward the AI response or action. | “I'm stressed about this deadline.” → **Neutral/mixed** |

## 4. Insufficient or Ambiguous Evidence

Keep **label uncertainty separate from sentiment**.

- A readable message with no expressed evaluation can be confidently
  **neutral/mixed**.
- A message that is missing, truncated in a consequential way, or impossible to
  interpret should be marked **needs review**.
- Do not automatically assign neutral/mixed to unusable text.

“Needs review” is a temporary annotation status, not a fourth prediction class.

## 5. What to Record

For each message:

```text
Sentiment: positive / negative / neutral-mixed
Secondary code: neutral / mixed / not applicable
Evidence: supporting words, or “no explicit evaluation”
Needs review: yes / no
Note: brief explanation if needed
```

## 6. Decision Order

1. Is there enough readable text to label?
2. Is the expressed reaction directed toward the preceding AI response or action?
3. Is there substantive approval?
4. Is there substantive dissatisfaction?
5. Assign:
   - Approval only → **Positive**
   - Dissatisfaction only → **Negative**
   - Both → **Neutral/mixed**
   - Neither → **Neutral/mixed**

Pilot this on **20–30 messages**. Keep a list of cases where the rules do not give
a clear answer; those cases should drive the next revision.

> **Annotate the user's expressed reaction, not the annotator's judgment of the
> AI's performance.**
