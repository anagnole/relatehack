---
name: feedback_test_on_copies
description: "In relatehack, test the app only on copies of saves, never on a save Leonidas may be playing from another server"
metadata:
  node_type: memory
  type: feedback
  originSessionId: 54339d85-8779-4916-b31f-88d58b9642af
  modified: 2026-12-08T15:23:44.788Z
---

Never open a save that Leonidas (or anyone) might be playing from another server (port 8000) when testing on my own server (8010): test only on copies made for the test (`POST /api/games {from}` or a copied folder).

**Why:** a Relate `.rl` file can be open in only one process at a time. On 8 Dec my 8010 screenshot runs read his live game `sazliburun_1` and hit "storage locked" 5 times; his turns happened to succeed, but a read at the wrong moment would have failed his turn. The supervisor then made it a rule.

**How to apply:** before a screenshot or test run, pick a save I created (e.g. `sample_1`, `three_days_to_the_vote_1`) or make a fresh copy. If the game he is looking at is the one to reproduce, copy it first; this works only while no server has it open. Related: [[relatehack_context]].
