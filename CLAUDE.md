# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## Project Purpose

VoiceAttack profile tools - accessibility utilities for creating and analyzing VoiceAttack profiles. Two main workflows:

1. **Generator**: JSON → VAP (create profiles from simple definitions)
2. **Decoder**: Binary VAP → XML + JSON (reverse-engineer existing profiles)

**Current state (2.2.0 line, `main`):**

- `gen2` (`skills/voiceattack-generator/scripts/gen2/`, stdlib-only, dictionary-driven) is the generator. `python3 -m gen2` auto-detects the simple authoring format vs schema-v1.3 JSON. The overloaded-trigger idiom lowers to a `{LASTSPOKENCMD}` dispatch chain, collision-checked by exhaustive utterance simulation. `vap_generator.py` is deprecated, soak-only (still backs the audit's key/mouse tables).
- Decoder V2 (`scripts/vap2/`, stdlib-only object-walk) decodes binary and XML profiles into normative JSON (schema v1.3, frozen — `docs/V2_JSON_Schema.md`). `decode(encode(decode(x))) == decode(x)` is a repo-level gate in `tests/integration/`.
- Emit coverage: keys/mouse/Pause/Say, SetDecimal/Write/conditionals, TextSet/BooleanSet/IntSet/QuickInput, SetClipboard, Launch, the five parameterless dictation/listening types, f13–f24, and variable-duration PressKey (`durationVariable`; XML `Y=1` + `ConditionSetName`, binary `m[12]`/`m[15]`). SetDate (43, XML `DateSet`) and WriteToFile (44, XML `WriteText`), added 2.2.0 from the write-date-time XML/binary export pair. All VoiceAttack-import-verified (SetDate/WriteToFile 2026-12-07: import, re-export and file write with resolved tokens). SetDate emits modes 0 (local, default) and 1 (UTC); WriteToFile emits append only; other modes refuse loudly.
- Deferred: ExecuteCommand/KillCommand (by-GUID), PauseVariable/ExitCommand, SoundFile (code 14; PlaySound=35 is wrong), While-loops, animated mouse-move (DecimalContext2 timing + steps/ease flags).
- Dictionary 0.6.0. Both name loaders resolve it by a two-candidate search (repo position first, then `<skill dir>/schema/`), with `VAP_DICTIONARY_PATH` as the escape hatch. An explicit path or a set-but-missing env var raises; it never falls through to a different dictionary. Each package carries its own `DictionaryNotFound`.
- Container input and decompression are bounded, and output writes are atomic (2.1.1 security line). Do not relax either.
- Every action-level string is emitted with CR as `&#xD;` (`_escape_cr`), so `\r\n` survives the XML parse. A literal CR would come back as LF.

**Rulings that bind:**

- Dictionary identity is the content hash, not a version bump. The audit and `verify-copy` enforce it.
- Repo position is searched first so that a copy sitting in the source tree can never shadow the one dictionary the audit reads. Do not reorder the candidates.
- Each package defines its own `DictionaryNotFound` — no cross-imports between the generator and decoder packages.
- The audit always checks the live v2 decoder; empty `VK_CODES`/`CONTEXT_TO_GENERATOR` or a dictionary-identity mismatch counts into `fail_count`.
- There is no `dist/` — no build artefacts until the GitHub Actions build lands (explicit file list, no `dictionary_tools.py` inside the packages, `verify-copy` on the result). Install routes until then: `/plugin install` or `VAP_DICTIONARY_PATH`.
- Harness: 44 integration + 69 decoder + 108 gen2 + 95 lowering tests must be green before any "harness green" claim.

## Commands

```bash
# Generate VAP from JSON (gen2 is the active generator as of 2.1; run from scripts/)
cd skills/voiceattack-generator/scripts && python3 -m gen2 input.json output.vap
# Auto-detects simple authoring format vs schema-v1.3 JSON; --no-idiom disables idiom lowering.
# Legacy (deprecated, soak-only, fewer action types): python3 skills/voiceattack-generator/scripts/vap_generator.py input.json output.vap

# Decode binary VAP — V2 (object-walk; normative JSON, gated XML with --xml)
python3 -m vap2 input.vap [output_base] [--stdout] [--xml]   # run from scripts/ dir
# V2 regression harness + soak sign-off
python3 -m unittest discover -s skills/voiceattack-decoder/tests
python3 skills/voiceattack-decoder/tests/soak.py

# Decode binary VAP — v1 (legacy, in-tree during soak): XML + JSON dual output
python3 skills/voiceattack-decoder/scripts/vap_decoder.py input.vap [output_base]
# Produces: output_base.xml and output_base.json (or input_decoded.* if no output specified)

# Validate generated XML
xmllint --noout output.vap

# Quick inspect binary VAP (hex dump of decompressed data)
python3 -c "import zlib; d=zlib.decompress(open('file.vap','rb').read(),-15); print(f'Size: {len(d)} bytes'); print(d[:500])"
```

## VAP File Format

- `.vap` files: either deflate-compressed binary OR uncompressed XML
- VoiceAttack accepts raw XML directly (no compression needed)
- Binary compression: `zlib.decompress(data, -15)` (raw deflate)
- See `skills/voiceattack-decoder/docs/VAP_Format_Specification.md` (v0.2, authoritative) for binary structure details

## XML Profile Structure

```xml
<Profile xmlns:xsi="http://www.w3.org/2001/XMLSchema-instance" xmlns:xsd="http://www.w3.org/2001/XMLSchema">
  <Id>GUID</Id>
  <Name>Profile Name</Name>
  <Commands>
    <Command>
      <CommandString>[phrase; alternatives]</CommandString>
      <ActionSequence>
        <CommandAction>
          <ActionType>PressKey|MouseAction|Say|Launch|...</ActionType>
          <Context>action-specific data</Context>
        </CommandAction>
      </ActionSequence>
    </Command>
  </Commands>
</Profile>
```

## ActionTypes

| ActionType | Context | Key Fields |
|------------|---------|------------|
| `PressKey` | - | `KeyCodes/unsignedShort`, `Duration` (min 0.1s) |
| `KeyDown` | - | `KeyCodes/unsignedShort` |
| `KeyUp` | - | `KeyCodes/unsignedShort` |
| `KeyToggle` | - | `KeyCodes/unsignedShort` (toggle key state) |
| `MouseAction` | see codes below | `Duration` (scroll clicks) |
| `Say` | text to speak | `X` (volume 0-100), `Y` (rate) |
| `Launch` | executable path | `Context2` (args), `Context3` (working dir) |
| `Pause` | - | `Duration` |
| `ExecuteCommand` | command name | - |
| `SetClipboard` | text to copy | - |
| `DateSet` | - | `ConditionSetName` (date variable), `X` (0 = current date/time local, 1 = UTC) |
| `WriteText` | text to write | `Context2` (file path), `Y` (1 = append); NOT `WriteToLog` |

**MouseAction Context Codes:**

| Button | Click | Double | Triple | Down | Up | Toggle |
|--------|-------|--------|--------|------|-----|--------|
| Left | LC | LDC | LTC | LD | LU | LT |
| Middle | MC | MDC | MTC | MD | MU | MT |
| Right | RC | RDC | RTC | RD | RU | RT |
| Back | 4C | 4DC | 4TC | 4D | 4U | 4T |
| Forward | 5C | 5DC | 5TC | 5D | 5U | 5T |

**Scroll:** `SF` (up), `SB` (down), `SL` (left), `SR` (right)

## Command Phrase Syntax

- `[option1; option2]` - alternatives (either triggers command)
- `[word;]` - optional word (trailing semicolon)

## Windows Virtual Key Codes

```
A-Z: 65-90    0-9: 48-57    F1-F12: 112-123   F13-F24: 124-135
Enter: 13     Escape: 27    Space: 32     Tab: 9
Left: 37      Up: 38        Right: 39     Down: 40
Shift: 16     Ctrl: 17      Alt: 18       Win: 91

Left/Right modifiers (for chording):
LShift: 160   RShift: 161   LCtrl: 162    RCtrl: 163
LAlt: 164     RAlt: 165     LWin: 91      RWin: 92

Numpad: Num0-9: 96-105  Multiply: 106  Add: 107
Separator: 108  Subtract: 109  Decimal: 110  Divide: 111
```

## Project Files

**Skills:**
- `skills/voiceattack-generator/` - JSON to VAP generator (registered in manifest.json)
- `skills/voiceattack-decoder/` - Binary VAP to XML decoder (standalone tool, NOT in manifest)

**Key Files:**
- `skills/voiceattack-generator/scripts/gen2/` - Generator (`python3 -m gen2`); `vap_generator.py` beside it is deprecated, soak-only
- `skills/voiceattack-generator/SKILL.md` - Skill instructions (includes screenshot workflow)
- `skills/voiceattack-decoder/scripts/vap2/` - Decoder (`python3 -m vap2`); `vap_decoder.py` is the v1 flat scan, retained during soak
- `schema/vap_capability_dictionary.json` - the single name authority (0.6.0)
- `skills/voiceattack-decoder/docs/VAP_Format_Specification.md` - Binary format specification (v0.2, authoritative)
- `skills/voiceattack-decoder/docs/V2_JSON_Schema.md` - normative JSON contract (v1.3, frozen)

## Directory Structure

| Directory | Purpose | Access |
|-----------|---------|--------|
| `reference profiles/` | VAP files for extracting reference data | Read-only |
| `Screenshots/` | Game keybinding screenshots | Read-only |
| `output files/` | Test output (generated VAP and intermediate JSON) | Write |

**Rules:**
- Never write generated profiles to `reference profiles/` - that's for source VAPs only
- Before replacing any file in `reference profiles/`, copy the old one to `reference profiles/Archive/<name> <YYYY-MM-DD>.vap` (date = the old file's mtime). The directory is gitignored - the archive is the only history
- All screenshots go in `Screenshots/`
- All test/generated output goes in `output files/`

## Generator JSON Format

```json
{
  "name": "Profile Name",
  "commands": [
    {"_section": "=== KEYBOARD ==="},
    {"trigger": "[press;] alpha", "key": "a", "category": "keyboard"},
    {"trigger": "copy", "actions": [
      {"type": "KeyDown", "keys": ["ctrl"]},
      {"type": "PressKey", "keys": ["c"], "duration": 0.1},
      {"type": "KeyUp", "keys": ["ctrl"]}
    ]},
    {"_section": "=== MOUSE ==="},
    {"trigger": "left click", "mouse": "left_click", "category": "mouse"}
  ]
}
```

Use `{"_section": "..."}` entries to organize JSON - they're ignored by generator.

### Supported Actions

| Type | Parameters |
|------|------------|
| PressKey | keys, duration (default 0.1) OR duration_variable (hold for {DEC:var} seconds; mutually exclusive with duration) |
| KeyDown | keys |
| KeyUp | keys |
| KeyToggle | keys (press once = down, again = up) |
| MouseAction | action (see mouse actions below), scroll_clicks (for scroll actions) |
| Pause | duration |
| Say | text, volume (0-100), rate |
| SetDecimal | variable, value (number) - sets a decimal variable; XML carrier inferred pending VoiceAttack import probe |
| Write | text - writes to the VoiceAttack event LOG, not keystrokes; variable tokens like {DEC:var} work |
| SetDate | variable, time (`"local"` default, or `"utc"`) - sets a date variable to the current date/time |
| WriteToFile | text, path - appends text to a file (append only) |
| BeginCondition | condition (required) - opens an if block |
| ElseIf | condition (required) - else-if branch |
| Else | (no parameters) - else branch |
| EndCondition | (no parameters) - closes the block |

### Condition Blocks

Interleave condition actions with ordinary actions to branch inside a command. `BeginCondition`/`ElseIf` require a `condition` object: `{"valueType": "Text", "operator": "<name>", "leftOperand": "<string>", "value": "<string>"}`. Text operators: Equals, Does Not Equal, Starts With, Does Not Start With, Ends With, Does Not End With, Contains, Does Not Contain, Has Been Set, Has Not Been Set. Nesting and `Else` are supported.

```json
{"trigger": "zoom [out; in]", "actions": [
  {"type": "BeginCondition", "condition": {"valueType": "Text", "operator": "Ends With", "leftOperand": "{LASTSPOKENCMD}", "value": "out"}},
  {"type": "PressKey", "keys": ["f"], "duration": 1.5},
  {"type": "ElseIf", "condition": {"valueType": "Text", "operator": "Ends With", "leftOperand": "{LASTSPOKENCMD}", "value": "in"}},
  {"type": "PressKey", "keys": ["r"], "duration": 1.5},
  {"type": "EndCondition"}
]}
```

**Scope:** `valueType` must be `"Text"` - other value types (SmallInteger/Boolean/Integer/Decimal) are rejected because their XML carriers are unverified.

**Validation:** unlike other generator defects (warn-and-drop), any malformed condition structure aborts generation with exit 1 and no output file - a dropped condition action would corrupt the block's pairing indexes and produce an importable-but-broken profile. Malformed `SetDecimal` (missing/empty `variable`, non-numeric `value`) and `Write` (missing/non-string `text`) hard-fail the same way.

### Key Names

Letters: a-z, Numbers: 0-9, F-keys: f1-f24 (f13-f24 have no physical key on standard keyboards - collision-free voice-only game bindings)
Special: enter, escape, space, tab, backspace, delete
Arrows: left, up, right, down
Modifiers (generic): shift, ctrl, alt, win
Modifiers (left/right): lshift, rshift, lctrl, rctrl, lalt, ralt, lwin, rwin
Numpad: numpad0-numpad9, numpad_add, numpad_subtract, numpad_multiply, numpad_divide, numpad_decimal, numpad_separator

### Mouse Actions

**Buttons:** left, middle, right, back, forward
**Actions:** click, double_click, triple_click, down, up, toggle
**Scroll:** scroll_up, scroll_down, scroll_left, scroll_right

Format: `{button}_{action}` (e.g., `left_click`, `right_double_click`, `back_toggle`)

```json
{"trigger": "scroll left", "actions": [{"type": "MouseAction", "action": "scroll_left", "scroll_clicks": 5}]}
{"trigger": "back toggle", "mouse": "back_toggle"}
```

### Key Chording

Press multiple keys simultaneously using a single PressKey with left/right modifiers:
```json
{"trigger": "paste", "actions": [{"type": "PressKey", "keys": ["lctrl", "v"]}]}
```

## Testing Workflow

1. Generate (from `skills/voiceattack-generator/scripts`): `python3 -m gen2 input.json output.vap`
2. Validate XML: `xmllint --noout output.vap`
3. Run the harness, from the repo root:
   - `python3 -m unittest discover -s tests/integration -t .` (44, fixpoint gate)
   - `python3 -m unittest discover -s skills/voiceattack-decoder/tests` (69)
   - `python3 -m unittest discover -s skills/voiceattack-generator/tests` (203 = gen2 108 + lowering 95)
4. Import into VoiceAttack (File → Import Profile) and exercise the commands — the import is the only proof a carrier is right.

## Screenshot Workflow

See `skills/voiceattack-generator/SKILL.md` for extracting keybindings from game screenshots.

## External References

- [IDA Pro VoiceAttack](https://github.com/mandiant/IDA_Pro_VoiceAttack_profile) - ActionType examples
- [Edvard](https://github.com/schmidsven/edvard) - XML structure template
