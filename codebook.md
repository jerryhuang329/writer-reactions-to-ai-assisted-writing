# Codebook

Turn categories from affinity diagramming, used in the thesis analysis.
The definitions match the thesis appendix "Turn Codebook".
It is one reference for building codebooks in future work, not a definitive scheme.
Adapt, split, or replace categories to fit new data and research questions.
Reaction labels are defined separately in [jerry_huang_thesis_reaction_labels.md](jerry_huang_thesis_reaction_labels.md).

## Terms

- **Document**: the text inside Gemini's Canvas document panel at that turn, excluding material only attached or pasted into chat.
- **Chat**: the conversation panel where user prompts and agent replies appear.

## Turn categories

Each of the 402 turns (201 user turns and 201 agent turns) is assigned to a single category based on its primary key action and target object.

### User categories

| Category | Definition |
|---|---|
| Open document | Asks the agent to create a new, empty document, without giving any content or topic yet. |
| Supply context or material | Gives the agent information to work from, such as goals, topic, audience, an assignment or section prompt, teacher feedback, a reading or link, a plan, or an answer to the agent's question, without asking for a specific edit or answer. |
| Request new content | Asks the agent to produce a new piece of writing that does not yet exist, such as a summary, an outline, a set of paper summaries, or a consolidated document, in the document or in chat. |
| Request addition | Asks the agent to add new material to the existing document, such as a section, sentence, definition, evidence, data, sources, risks, or a summary block. |
| Request revision | Asks the agent to change text already in the document, including its wording, tone, length, focus, structure, order, or formatting, or removing or replacing specific words or passages. |
| Object to wording | Criticizes or rejects a specific phrase or term in the document without giving a further instruction beyond the objection. |
| Correct the agent | Points out that the agent's last response was wrong, made up, based on the wrong material, or did not do what was asked, or sends the same request again. |
| Contribute own idea | Offers the user's own argument, interpretation, concern, or disagreement on the substance of the writing, for discussion or to shape the content. |
| Ask for explanation | Asks a question about a concept, the subject matter, a passage of the document, or the agent's earlier output, expecting an answer rather than an edit. |
| Ask for feedback | Asks the agent to review, critique, check, or suggest improvements to the document or the user's own reasoning, including asking whether it is ready to submit or pressing the Suggest edits button. |
| Ask for advice or options | Asks the agent to list candidates (sources, authors, synonyms, phrases, ideas) or to recommend one choice among alternatives. |
| Ask about the document | Asks for a factual property of the document, such as its word count or length, what sources it contains, or how it differs from an earlier version. |
| Ask about the tool or document | Asks what the agent or interface can do (LaTeX, internet access, formatting, where to type), or asks it to manage the document itself, such as saving under a name or returning to another document. |
| Approve or accept | Approves the document or a suggestion, accepts an offer, agrees, thanks the agent, or says the user is moving on, without a new substantive request. |
| Share text without a request | Pastes text or reports a change the user made, without asking the agent for anything. |

### Agent categories

| Category | Definition |
|---|---|
| Set up document | Creates a blank or template document, or asks for the user's existing writing, goals, or audience, at the start of a session before any content exists. |
| Draft new content | Writes a new full piece or a new standalone text (summary, bibliography, study guide, outline of sources) in the document, where no text for it existed before. |
| Add content | Adds new material to the existing document, such as a section, sentence, statistics, sources, citations, or a template block, leaving the existing text mostly in place. |
| Revise text | Changes text already in the document, including rewording, changing tone, condensing, expanding, restructuring, reordering, reformatting, retitling, restoring, or removing passages. |
| Answer in chat | Answers a question, explains a concept or passage, summarizes, or discusses the user's idea in chat; any edit to the document in the same turn is minor. |
| Produce content in chat | Writes a requested piece of content, such as an outline, a timeline, or code, in chat rather than in the document. |
| Give feedback | Evaluates or critiques the document or the user's reasoning, points out errors, or judges readiness, with or without suggested edits. |
| Suggest options or advice | Lists candidate items (authors, sources, synonyms, phrases, approaches) or recommends one course of action among alternatives. |
| Report on the document | States a factual property of the document, such as its word count, its list of sources, or how it differs from an earlier version. |
| Describe own capabilities | Answers what the agent or interface can or cannot do, or how to use a feature. |
| Concede error | Admits a mistake or limitation that the user pointed out, such as not having read a source or making one up. |
| Report change not shown | Says it made an edit or did research, while the document as recorded shows no such change or much less than claimed. |
| Acknowledge | Acknowledges or thanks the user, accepts the user's statement, or offers next steps, without producing new content. |
