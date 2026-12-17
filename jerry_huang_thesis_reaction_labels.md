# Reaction labels

Labels for how the user reacted to each agent turn, applied after the turn categories in [codebook.md](codebook.md) were finalized.
The definitions match the Reaction Labeling section of the thesis Methodology chapter.
It is one reference for labeling reactions in future work, not a definitive scheme.

## Labels

Each agent turn is labeled *positive*, *negative*, or *neutral* based on the immediately following user turn's reaction to that agent response, read alongside the preceding user turn and recorded Canvas state.

- A response was labeled *positive* when the user adopted or built on it, used it for constructive revision, or moved the interaction forward from it, including early setup responses (such as creating an empty Canvas document or asking for the user's goals) that the user answered and continued from.
- A response was labeled *negative* when it led to correction or rejection of any part of the response, repeated clarification, unwanted edits, or an expression of frustration.
- A response was labeled *neutral* when the observable evidence supported neither of the other classifications, such as when a response ended the session with no following user turn or when the user's reaction was ambiguous.
