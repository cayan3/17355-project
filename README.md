# When can each Hades II boon be offered?

In Hades II, gods offer the player a choice of boons (upgrades), and which
boons can show up depends on what the player already has and on the state of
the run and the save file. This project works out, for every boon a god can
offer, the exact condition under which the game offers it. It does this by
statically analyzing the game's Lua scripts (Steam build 24556151, with 479
files and 679,152 lines), and then checks the answers against the game's own
eligibility code (run outside the game itself).

Course project for 17-355 Program Analysis (practice variant); fall 2026.

## What it computes

An *offered god boon* is a trait listed in the `WeaponUpgrades`, `Traits` or
`PriorityUpgrades` list of one of the 9 god loot tables (Aphrodite, Apollo,
Ares, Demeter, Hephaestus, Hera, Hestia, Poseidon, Zeus). There are 163 of
them, and for each one, the analysis derives two boolean formulas over the
game state:

- `Eligible(b)`: what `IsTraitEligible` (RunLogic.lua) decides, i.e. the boon
  isn't banned, wasn't picked before (if the boon blocks that), passes the
  elemental and legacy gates, and meets its own `GameStateRequirements` (read
  the way `IsGameStateEligible` in RequirementsLogic.lua reads them)
- `Prereq(b)`: the boon's `TraitRequirements` rule (`OneOf`, `TwoOf` or
  `OneFromEachSet`), checked the way `HasTraitRequirements` checks it

`GetEligibleUpgrades` (UpgradeChoiceLogic.lua) offers a listed boon when the
player doesn't already have it and both formulas hold:
`Offer(b) = not Has(b) and Eligible(b) and Prereq(b)`.
This doesn't cover the random pick among eligible boons, rarity, or slot
exchange.

Both formulas are built from the entries after inheritance, using my
re-implementation of the game's load-time merge (`ProcessDataInheritance` in
RunData.lua). A lot of conditions only exist after that merge, which is why a
plain dump of the data files gets 41 of 160 boons wrong.

## Results

| Check | Result |
|---|---|
| Parser (luaparser 4.2.0) on all game scripts | 479 / 479 files, 0 failures |
| Prerequisite rules vs `HasTraitRequirements`, hand-built states | 78 rules, 739 states, 0 disagreements |
| Merge re-implementation vs the game's merge | ≈41,300 fields (163 boons + 9 god loot tables), 0 differences in each of 8 runs |
| `Eligible` vs `IsTraitEligible`, `Prereq` vs `HasTraitRequirements`, generated states | 233 formulas, 1,500 states, 349,500 checks, 0 disagreements; every formula seen both true and false |
| Mutation checks | `TwoOf` read as `OneOf`: 3 disagreements; `PathFalse` read as `not PathTrue`: 502 |
| Baseline: same formulas from a plain dump of the data files (no merge), same states and verdicts | 41 of 160 boons wrong (18,156 of 240,000 checks), all false offers; the analysis: 0 |
| Same checks on 5 independent sets of 1,500 states (`formulas/robustness.py`) | analysis: 0 disagreements in 1,747,500 checks; dump: 41 boons wrong on every seed (7.6–8.0% of checks) |
| Lint of the offer conditions, each checked against the game source (`evidence/lint.md`) | legacy gate that never fails (8 boons); `TwoOf` unused by all 78 rules; 2 rules tagged "TwoOf" at load time (a tag nothing reads) but checked as one-from-each-of-3-sets; 1 rule listing its own trait; 24 prerequisite lists shared between rules; 0 undefined references; all 163 offers satisfiable, with the example state for each of the 160 non-opaque boons confirmed by the game's own functions |

The counts in `evidence/counts.json` match the game: 651 trait entries and 78
prerequisite rules. Of the 163 offered boons, 73 have a prerequisite rule and
54 have game-state requirements, but only 22 of those are visible in the data
files; the other 32 only show up after the merge. The duo, elemental and
legacy markers (on 37, 9 and 8 boons) all come from inheritance.

Three boons (`BoonDecayBoon`, `BoonGrowthBoon`, `GoodStuffBoon`) have a
requirement that calls a game function by name. Their formulas keep an
`Opaque(...)` atom (an unknown), and they're left out of the eligibility
comparison.

The 25 merge fields not counted above hold engine color constants, which are
only placeholders outside the game (see `stub_artifacts` in
`evidence/merge_report.json`). The field count also varies slightly between
runs (41,121 to 41,308 over 8 runs). That's because RunData.lua's top level,
which I only load for its function definitions, processes some god-loot
dialogue data before it stops on an engine placeholder, and how far it gets
depends on Lua's table iteration order. The boon entries and the derived
formulas are the same across runs.

## How it works

- `oracle/game_env.lua` loads the game's own files in the same order
  RunData.lua imports them, taking the full-game branch. While files load,
  undefined globals become recorded placeholders; during calls, reading any
  undefined global is an error, so every result comes from game code plus the
  given state. The only stubs are `Import`, `OnSpawn` and `ToLookup` at load
  time, plus `verboseLogging = false` and a `SessionMapState` counter for the
  eligibility calls
- `oracle/dump_data.lua` dumps the raw entries and the entries after the
  game's own merge
- `formulas/merge.py` re-implements the merge on the raw entries, compares it
  with the game's, and writes the counts
- `formulas/eligibility.py` builds the formulas from its own merge, generates
  seeded game states, and compares the formulas against
  `oracle/eligibility_oracle.lua`, which runs the game's `IsTraitEligible` and
  `HasTraitRequirements` on those states
- `formulas/baseline.py` builds the same formulas from the unmerged entries
  (what a plain dump of the data files would see) and scores both against the
  game's results
- `formulas/robustness.py` repeats the comparison and the baseline on several
  independent sets of states
- `formulas/lint.py` checks the conditions for gates that never fail, unused
  rule kinds, dangling or self references, offers that can never happen, and
  shared lists, and writes `evidence/lint.md` with the game line behind each
  finding. The state it finds for each boon that can be offered is replayed
  through the game's `IsTraitEligible` and `HasTraitRequirements`
- `oracle/run_oracle.lua`, `formulas/trait_rules.py`, `formulas/compare.py`:
  the checkpoint's prerequisite-rule check on hand-built states
- `parse/parse_all.py`: the parser check from the checkpoint
- `manifest.py`: records a SHA-256 hash of every game file read

## How to run

You'll need Hades II installed through Steam (the macOS path is the default;
otherwise, pass the Scripts directory as the last argument) and a `lua`
interpreter.

```
python3 -m venv .venv && .venv/bin/pip install luaparser pytest
.venv/bin/python parse/parse_all.py --glob '*.lua'
lua oracle/run_oracle.lua > evidence/oracle_results.json
.venv/bin/python formulas/compare.py
lua oracle/dump_data.lua > evidence/game_data.json
.venv/bin/python formulas/merge.py
.venv/bin/python formulas/eligibility.py states
lua oracle/eligibility_oracle.lua evidence/eligibility_states.lua > evidence/eligibility_results.json
.venv/bin/python formulas/eligibility.py compare
.venv/bin/python formulas/baseline.py
.venv/bin/python formulas/lint.py
.venv/bin/python formulas/robustness.py
.venv/bin/python -m pytest tests
.venv/bin/python manifest.py
```

`evidence/game_data.json` holds game data, so it isn't committed; you can
regenerate it with the dump step. `evidence/manifest.json` records a SHA-256
hash of every game file read, and no game code is included in this
repository.

## Limitations

- the game embeds Lua 5.2, but the oracle runs Lua 5.5
