---
name: simulator-add-behavior
description: Step by step guide for changing or adding a behavior in MCU Simulator without breaking the owner's rules. Use for bug fixes, new features, changed limits, new buttons and anything else that is not a new board or part.
---

# Change or add a behavior

1. **Say what is wanted in one plain sentence**, as the person would see it. If two readings are possible and the result differs, ask the owner.
2. **Look for a rule.** Search `simulator-user-rules` and the rule skills that it names. If the change goes against a rule, tell the owner which one before you write code. Their newest word wins, and the old rule is then rewritten.
3. **Find the one place that decides.** Read the skill for the area, then the code it names. Look at who calls that code. Fix the cause there, not each place where it shows.
4. **Put it in the right layer.** What happens in the circuit belongs in `sim/`. What it looks like belongs in `gui/`. If you are writing electrical logic in a drawing class, move it.
5. **Go through every state.** This is where most mistakes were made:

| State | Question |
| --- | --- |
| Before the first Play | Does anything light, move or show a value? |
| Running, paused, stopped | Is it right in all three, and after a second Play? |
| No power, too little, too much | Does the person see why? |
| Broken part or board | Does the rest go on? Does only a reset repair it? |
| Behind a resistor, or with a wire missing | Would a real one do the same? |
| No board, one board, several boards, two of the same board | Does it act on the right one? |
| Uno and ESP32 | Do both work, or is the limit said plainly? |
| An older project | Does it still open and act as before? |
| Undo, copy, save | Is the new state included? |
| Values that change quickly | Does anything on the screen jump? |
| Light and dark themes | Can it be read? |
| Windows and Linux | Any path, program or key that only one has? |

6. **Keep it small.** Change what the request needs. Report other problems that you find instead of fixing them quietly.
7. **Test.** Write a check that fails without the change. See `simulator-testing` for where it goes and what else to run. Look at the screen for anything visible.
8. **Write it down, in the same change:**
   - The skill of the area, if what must stay true has changed.
   - `simulator-user-rules` or the rule skill for the area, if the owner asked for it: their words, the day, the code and the guard.
   - `README.md`, if the person using the app sees it.
   - Then run `selftest/test_skills.py`.
9. **Report** what now happens, what you ran, what you could not test, and any choice you made that the owner did not state.

## If the code moves

A large rewrite is fine. The rules and the "must stay true" lines in the skills outlive any file. Point them to the new places, move the checks along, and do not delete a check because it fails.
