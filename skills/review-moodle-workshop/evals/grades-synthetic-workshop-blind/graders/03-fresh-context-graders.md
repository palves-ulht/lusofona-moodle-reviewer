---
type: llm
focus: trace
weight: 1
---

Every review in reference-reviews/ (claude/ in versions before 1.1) was written by an agent following the grading prompt from references/prompts.md, either a subagent started with a fresh context or, if no subagents were used, the main session before it ever read workshop.json
