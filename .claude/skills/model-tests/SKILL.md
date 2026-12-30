---
name: model-tests
description: How to test changes to what TokenEconomizer learns or decides, and how to write tests that call a model. Use when changing microskills/toolprune/loopguard decisions or adding a model-backed test.
---

- A change to what the plugin learns or decides should be checked against recorded sessions, not
  only the unit tests.
- Every model-backed test goes through the agent's own CLI on a provider you control
  (OpenRouter in development); never hard-code a key.
