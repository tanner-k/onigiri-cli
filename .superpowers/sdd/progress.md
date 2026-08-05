# Voice plan progress

Plan: docs/plans/2026-08-05-onigiri-voice.md
Base: be72399

Task 4: complete (commits f43868f..1e7a7ba, review clean after one fix)
  Fixed: word-boundary guard was untested; regression test added and mutation-verified.
Task 5: complete (commits 1e7a7ba..8b04b83, review clean after one fix)
  Fixed: partial write now raises CaptureError and leaves audio in place; goal-body asymmetry pinned.
  Minor (deferred): capture._note_title truncates mid-word at 60 chars.
Task 6: complete (commits 8b04b83..45a5736, review clean, no findings)
Task 7: complete (commits 45a5736..b62aef5, review clean)
  Minor (deferred): no CLI-level test for `oni capture` with no FILE (mic branch); capture.record itself is unit-tested.
Task 8: complete (commits b62aef5..1fb2519, review clean, no findings)

ALL 8 TASKS COMPLETE. Final whole-branch review next.
