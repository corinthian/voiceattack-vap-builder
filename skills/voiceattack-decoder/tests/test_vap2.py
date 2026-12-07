"""vap2 regression harness (plan W6).

Checked-in per the verification bar (prelim §9). The reference profiles and CSVs are
gitignored local-only assets, so every test that needs one is guarded by skip-if-missing —
the suite runs green (with skips) on a fresh checkout and fully where the assets are present.

Run:  python3 -m unittest discover -s skills/voiceattack-decoder/tests -v
  or:  python3 skills/voiceattack-decoder/tests/test_vap2.py
"""

import contextlib
import csv
import os
import sys
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.abspath(os.path.join(HERE, "..", "..", ".."))
SCRIPTS = os.path.join(ROOT, "skills", "voiceattack-decoder", "scripts")
PROFILES = os.path.join(ROOT, "reference profiles")
sys.path.insert(0, SCRIPTS)

import vap2  # noqa: E402
import vap2.names as names  # noqa: E402
import vap2.container as container  # noqa: E402
import vap2.walker as walker  # noqa: E402
import vap2.primitives as P  # noqa: E402

DICT = names.load()


def profile_path(fname):
    return os.path.join(PROFILES, fname)


def have(fname):
    return os.path.exists(profile_path(fname))


def decode(fname):
    return vap2.decode_file(profile_path(fname), DICT)


def require(fname):
    if not have(fname):
        raise unittest.SkipTest("missing local asset: %s" % fname)


# Expected structural totals (spec §2 evidence base; corinthian anchored by header count).
CENSUS = {
    "zoom-if-else.vap": {"commands": 1, "actions": 5},
    "numkeys-Profile.vap": {"actions": 16},
    "conditionals-Profile.vap": {"actions": 111},
    "corinthian-4-Profile.vap": {"commands": 201, "actions": 1168},
    "base profile-Profile.vap": {"actions": 303},
    "Probe B-Profile.vap": {"commands": 10, "actions": 32},
}


class LandmarkTest(unittest.TestCase):
    """The tightest constraint in the spec — zoom §13 exact offsets and derefs."""

    def test_zoom_landmarks(self):
        require("zoom-if-else.vap")
        with open(profile_path("zoom-if-else.vap"), "rb") as f:
            buf = container.decompress(f.read())
        self.assertEqual(len(buf), 3111)
        cands = walker.discover_commands(buf)
        self.assertEqual(len(cands), 1)
        z = cands[0]
        self.assertEqual(z["pos"], 750)
        self.assertEqual(z["action_count"], 5)
        self.assertEqual(z["actions_start"], 788)
        head, m = walker.read_members(buf, 788)
        self.assertEqual(head, 347)
        self.assertEqual((m[0], m[1]), (32, 140))
        self.assertEqual(P.u32(buf, 788 + m[2]), 19)   # Begin
        self.assertEqual(P.u32(buf, 788 + m[20]), 6)   # Contains
        self.assertEqual(P.string(buf, 788 + m[19]), "{LASTSPOKENCMD}")
        self.assertEqual(P.string(buf, 788 + m[7]), "out")


class CensusGateTest(unittest.TestCase):
    """Envelope invariants + counts across every reference profile (prelim §9.3)."""

    def test_counts_and_chain_integrity(self):
        for fname, exp in CENSUS.items():
            with self.subTest(profile=fname):
                require(fname)
                prof = decode(fname)
                c = prof["census"]
                if "commands" in exp:
                    self.assertEqual(prof["profile"]["commandCount"], exp["commands"])
                self.assertEqual(c["totalActions"], exp["actions"])
                self.assertEqual(c["chainBreaks"], 0, "chain break in %s" % fname)

    def test_unknown_accounting_consistent(self):
        # Coverage is a measured number, and the R3 tripwire budget must equal the
        # unknown-marked count on the CSV-oracle profile (corinthian): all codes attributed.
        require("corinthian-4-Profile.vap")
        c = decode("corinthian-4-Profile.vap")["census"]
        self.assertEqual(c["unknownMarked"], 0)
        self.assertEqual(c["unknownBudgetFromHistogram"], 0)
        self.assertEqual(c["decoded"], 1168)


class ProbeBOracleTest(unittest.TestCase):
    """By-construction oracle: 32/32 decoded, every self-labeling marker reproduced (§9.1)."""

    def setUp(self):
        require("Probe B-Profile.vap")
        self.prof = decode("Probe B-Profile.vap")
        self.actions = [a for cmd in self.prof["commands"] for a in cmd["actions"]]

    def _find(self, atype_name, **kv):
        for a in self.actions:
            if a["actionType"]["name"] == atype_name and all(a.get(k) == v for k, v in kv.items()):
                return a
        return None

    def test_zero_unknown(self):
        self.assertEqual(self.prof["census"]["unknownMarked"], 0)
        self.assertEqual(self.prof["census"]["totalActions"], 32)

    def test_say_markers(self):
        say = self._find("Say")
        self.assertEqual(say["volume"], 43)
        self.assertEqual(say["rate"], 7)
        self.assertEqual(say["text"], "say-marker")

    def test_set_integer_and_decimal_and_smallint(self):
        self.assertEqual(self._find("SetInteger", targetVariable="ssi")["value"], 33)
        self.assertEqual(self._find("SetDecimal", targetVariable="sd")["value"], "4.44")

    def test_mouse_move_and_scroll(self):
        move = self._find("MouseAction", contextCode="Move")
        self.assertEqual((move["x"], move["y"]), (333, 444))
        sf = self._find("MouseAction", contextCode="SF")
        self.assertEqual(sf["scroll_clicks"], 5.0)
        self.assertEqual(sf["action"], "scroll_up")

    def test_boolean_value_not_order(self):
        # bfa=False built FIRST, btr=True built SECOND — value tracks the dropdown, not order.
        self.assertIs(self._find("SetBoolean", targetVariable="bfa")["value"], False)
        self.assertIs(self._find("SetBoolean", targetVariable="btr")["value"], True)

    def test_set_integer_mode_gating(self):
        siv1 = self._find("SetInteger", targetVariable="siv1")
        self.assertEqual((siv1["source"], siv1["min"], siv1["max"]), ("random", "0", "9"))
        siv6 = self._find("SetInteger", targetVariable="siv6")
        self.assertEqual(siv6["operation"]["name"], "plus")

    def test_categories_survive_descriptions(self):
        # Probe B commands carry author descriptions in the trailing region; the category
        # heuristic must still recover each command's real category (stop-at-version bound).
        csv_path = profile_path("Probe B-Profile.csv")
        if not os.path.exists(csv_path):
            self.skipTest("missing Probe B CSV oracle")
        with open(csv_path, newline="") as f:
            want = {r[0]: r[4] for r in csv.reader(f) if len(r) > 4}
        got = {c["phrase"]: c["category"]["value"] for c in self.prof["commands"]}
        for phrase, cat in want.items():
            self.assertEqual(got.get(phrase), cat, "category for %r" % phrase)

    def test_pastedictation_refuted(self):
        # The dictation sweep records a SetClipboard, not a PasteDictation action (§9.1).
        clip = self._find("SetClipboard", text="No such action as 'Paste dictation'")
        self.assertIsNotNone(clip)


class ConditionsOracleTest(unittest.TestCase):
    """Authored operator/type sweeps; valueless suppression; no false compounds."""

    def setUp(self):
        require("conditionals-Profile.vap")
        self.prof = decode("conditionals-Profile.vap")

    def _compares(self):
        return [a["condition"] for cmd in self.prof["commands"] for a in cmd["actions"]
                if a.get("condition")]

    def test_no_false_compounds(self):
        self.assertFalse(any("compound" in c for c in self._compares()))

    def test_valueless_operators_suppress_value(self):
        for c in self._compares():
            if c["operator"]["name"] in ("Has Been Set", "Has Not Been Set"):
                self.assertNotIn("value", c)
            elif c["operator"]["name"]:
                self.assertIn("value", c)

    def test_all_value_types_present(self):
        names_seen = {c["valueType"]["name"] for c in self._compares()}
        for vt in ("Text", "Integer", "Boolean", "Decimal", "SmallInteger"):
            self.assertIn(vt, names_seen, "value type %s not exercised" % vt)


class CompoundDecodeOnlyTest(unittest.TestCase):
    def test_corinthian_compounds_marked_not_dropped(self):
        require("corinthian-4-Profile.vap")
        prof = decode("corinthian-4-Profile.vap")
        comps = [a["condition"]["compound"] for cmd in prof["commands"]
                 for a in cmd["actions"] if a.get("condition", {}).get("compound")]
        self.assertTrue(comps, "expected real compound blocks in corinthian")
        for cm in comps:
            self.assertFalse(cm["decoded"])
            self.assertGreaterEqual(cm["subConditions"], 2)


class DeterminismTest(unittest.TestCase):
    def test_decode_is_deterministic(self):
        from vap2.emit_json import to_json
        for fname in ("conditionals-Profile.vap", "Probe B-Profile.vap"):
            with self.subTest(profile=fname):
                require(fname)
                self.assertEqual(to_json(decode(fname)), to_json(decode(fname)))


class CorinthianCsvCategoryTest(unittest.TestCase):
    """Category parity against the corinthian CSV, scoped to the commands the CSV covers
    (plan §7 scope note). Coverage is reported, never silently capped."""

    def test_category_parity_on_covered_commands(self):
        require("corinthian-4-Profile.vap")
        csv_path = profile_path("corinthian-4-Profile.csv")
        if not os.path.exists(csv_path):
            self.skipTest("missing corinthian CSV oracle")
        with open(csv_path, newline="") as f:
            csv_cat = {r[0]: r[4] for r in csv.reader(f) if len(r) > 4}
        prof = decode("corinthian-4-Profile.vap")
        matched = mismatches = 0
        bad = []
        for cmd in prof["commands"]:
            if cmd["phrase"] in csv_cat:
                matched += 1
                if cmd["category"]["value"] != csv_cat[cmd["phrase"]]:
                    mismatches += 1
                    bad.append((cmd["phrase"], cmd["category"]["value"], csv_cat[cmd["phrase"]]))
        sys.stderr.write(
            "\n[corinthian CSV category oracle] exact-phrase matched=%d mismatches=%d "
            "(V2 %d cmds; CSV expands phrases so unmatched = expanded/absent, per R2 scope)\n"
            % (matched, mismatches, len(prof["commands"])))
        self.assertGreater(matched, 0, "no exact-phrase matches — oracle wiring broken")
        self.assertEqual(mismatches, 0, "category mismatches: %s" % bad[:5])


class KeyDurationParityTest(unittest.TestCase):
    """prelim §9 #1: key/duration parity with v1 on every command v1 decodes correctly.
    v1 lumps KeyDown/Up/Toggle and PressKey all as 'keypress', so compare against v2's full
    set of key-bearing actions. v2 must MATCH v1 where v1 is right and may only add keys v1
    missed (its documented chord gap) — never disagree on a (vk, duration) pair."""

    KEY_ACTS = {"PressKey", "KeyDown", "KeyUp", "KeyToggle"}

    def _v1(self):
        import importlib.util
        path = os.path.join(SCRIPTS, "vap_decoder.py")
        spec = importlib.util.spec_from_file_location("vap_decoder_v1", path)
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        return mod

    def _v2_keys(self, cmd):
        out = []
        for a in cmd["actions"]:
            if a["actionType"]["name"] in self.KEY_ACTS:
                for kc in a.get("keyCodes", []):
                    if isinstance(kc, dict):
                        out.append((kc["vk"], round(a.get("duration", 0.0), 4)))
        return sorted(out)

    def _v1_keys(self, cmd):
        return sorted((a["vk_code"], round(a.get("duration", 0.0), 4))
                      for a in cmd["actions"] if a.get("type") == "keypress")

    def test_key_duration_parity(self):
        if not any(have(f) for f in CENSUS):
            self.skipTest("no local reference profiles — parity needs at least one")
        v1 = self._v1()
        compared = mismatches = 0
        bad = []
        for fname in CENSUS:
            if not have(fname):
                continue
            data = v1.decompress_vap(profile_path(fname))
            v1cmds = {c["phrase"]: c for c in v1.find_commands(data)}
            for c2 in decode(fname)["commands"]:
                if c2["phrase"] not in v1cmds:
                    continue
                k1 = self._v1_keys(v1cmds[c2["phrase"]])
                k2 = self._v2_keys(c2)
                if not k1 and not k2:
                    continue
                compared += 1
                v1set = {vk for vk, _ in k1}
                v2set = {vk for vk, _ in k2}
                if k1 == k2 or v1set < v2set:  # equal, or v2 a strict superset (chord gap)
                    continue
                mismatches += 1
                bad.append((c2["phrase"], k1, k2))
        self.assertGreater(compared, 0, "no commands compared — v1 harness broken")
        self.assertEqual(mismatches, 0, "key/duration disagreements: %s" % bad[:5])


XML_CONDITIONAL_FIXTURE = """<?xml version="1.0" encoding="utf-8"?>
<Profile xmlns:xsi="http://www.w3.org/2001/XMLSchema-instance" xmlns:xsd="http://www.w3.org/2001/XMLSchema">
  <Id>d38fb3f1-b55c-4d76-957e-fd0addd3f7b8</Id>
  <Name>XML Conditional Fixture</Name>
  <Commands>
    <Command>
      <Id>7e38f126-2a11-4418-b0e3-1e064917e1d6</Id>
      <CommandString>zoom [out; in]</CommandString>
      <ActionSequence>
        <CommandAction>
          <Ordinal>0</Ordinal>
          <IndentLevel>0</IndentLevel>
          <ActionType>ConditionStart</ActionType>
          <Duration>0</Duration>
          <Delay>0</Delay>
          <KeyCodes />
          <Context2 xml:space="preserve">out</Context2>
          <X>0</X>
          <Y>0</Y>
          <Z>1</Z>
          <ConditionPairing>2</ConditionPairing>
          <ConditionGroup>1</ConditionGroup>
          <ConditionStartNameFrom>{LASTSPOKENCMD}</ConditionStartNameFrom>
          <ConditionStartOperator>4</ConditionStartOperator>
          <ConditionStartValue>0</ConditionStartValue>
          <ConditionStartValueType>0</ConditionStartValueType>
          <ConditionStartCompareToCondtion />
          <ConditionStartType>1</ConditionStartType>
        </CommandAction>
        <CommandAction>
          <Ordinal>1</Ordinal>
          <IndentLevel>1</IndentLevel>
          <ActionType>PressKey</ActionType>
          <Duration>1.5</Duration>
          <Delay>0</Delay>
          <KeyCodes>
            <unsignedShort>70</unsignedShort>
          </KeyCodes>
          <Context />
          <X>0</X>
          <Y>0</Y>
          <Z>0</Z>
          <ConditionPairing>0</ConditionPairing>
          <ConditionGroup>0</ConditionGroup>
        </CommandAction>
        <CommandAction>
          <Ordinal>2</Ordinal>
          <IndentLevel>0</IndentLevel>
          <ActionType>ConditionElseIf</ActionType>
          <Duration>0</Duration>
          <Delay>0</Delay>
          <KeyCodes />
          <Context2 xml:space="preserve">in</Context2>
          <X>0</X>
          <Y>0</Y>
          <Z>1</Z>
          <ConditionPairing>4</ConditionPairing>
          <ConditionGroup>1</ConditionGroup>
          <ConditionStartNameFrom>{LASTSPOKENCMD}</ConditionStartNameFrom>
          <ConditionStartOperator>4</ConditionStartOperator>
          <ConditionStartValue>0</ConditionStartValue>
          <ConditionStartValueType>0</ConditionStartValueType>
          <ConditionStartCompareToCondtion />
          <ConditionStartType>1</ConditionStartType>
        </CommandAction>
        <CommandAction>
          <Ordinal>3</Ordinal>
          <IndentLevel>1</IndentLevel>
          <ActionType>PressKey</ActionType>
          <Duration>1.5</Duration>
          <Delay>0</Delay>
          <KeyCodes>
            <unsignedShort>82</unsignedShort>
          </KeyCodes>
          <Context />
          <X>0</X>
          <Y>0</Y>
          <Z>0</Z>
          <ConditionPairing>0</ConditionPairing>
          <ConditionGroup>0</ConditionGroup>
        </CommandAction>
        <CommandAction>
          <Ordinal>4</Ordinal>
          <IndentLevel>0</IndentLevel>
          <ActionType>ConditionEnd</ActionType>
          <Duration>0</Duration>
          <Delay>0</Delay>
          <KeyCodes />
          <X>0</X>
          <Y>0</Y>
          <Z>0</Z>
          <ConditionPairing>0</ConditionPairing>
          <ConditionGroup>1</ConditionGroup>
        </CommandAction>
      </ActionSequence>
    </Command>
  </Commands>
</Profile>
"""


class XmlConditionalFixtureTest(unittest.TestCase):
    """Ground-truth-shaped inline XML: Text 'Ends With' Begin/ElseIf/End block (build spec
    WP-B #3). Exercises the XML-input rebind: ConditionStartType is the type carrier (not
    ConditionStartValueType, vestigial); ConditionStartValue is the SmallInt/Bool right value
    (not leftOperand); operator/valueType are integer codes resolved to names via the
    dictionary, not read as literal name text; codes 19/63/29/20 resolve via xml_action_type."""

    def setUp(self):
        self.prof = vap2.decode_bytes(XML_CONDITIONAL_FIXTURE.encode("utf-8"), DICT)
        self.actions = self.prof["commands"][0]["actions"]

    def test_action_type_codes_resolve(self):
        codes = [a["actionType"]["code"] for a in self.actions]
        self.assertEqual(codes, [19, 0, 63, 0, 20])
        names = [a["actionType"]["name"] for a in self.actions]
        self.assertEqual(names, ["BeginCondition", "PressKey", "ElseIf", "PressKey", "EndCondition"])

    def test_derived_indent(self):
        self.assertEqual([a["indentLevel"] for a in self.actions], [0, 1, 0, 1, 0])

    def test_begin_condition_fields(self):
        cond = self.actions[0]["condition"]
        self.assertEqual(cond["valueType"], {"code": 1, "name": "Text"})
        self.assertEqual(cond["operator"], {"code": 4, "name": "Ends With"})
        self.assertEqual(cond["leftOperand"], "{LASTSPOKENCMD}")
        self.assertEqual(cond["value"], "out")
        self.assertEqual(cond["pairing"], 2)
        self.assertEqual(cond["blockOrdinal"], 1)

    def test_elseif_condition_fields(self):
        cond = self.actions[2]["condition"]
        self.assertEqual(cond["valueType"], {"code": 1, "name": "Text"})
        self.assertEqual(cond["operator"], {"code": 4, "name": "Ends With"})
        self.assertEqual(cond["leftOperand"], "{LASTSPOKENCMD}")
        self.assertEqual(cond["value"], "in")
        self.assertEqual(cond["pairing"], 4)
        self.assertEqual(cond["blockOrdinal"], 1)

    def test_body_and_end_carry_no_condition(self):
        # Body actions: neither key. End: no condition, but the binary path's block record.
        self.assertNotIn("condition", self.actions[1])
        self.assertNotIn("condition", self.actions[3])
        self.assertNotIn("condition", self.actions[4])
        self.assertNotIn("block", self.actions[1])
        self.assertNotIn("block", self.actions[3])
        self.assertEqual(self.actions[4]["block"], {"pairing": 0})


# Else branch + valueless operator + present-but-empty Context2, per ground-truth sample 2d
# (Else carries no ConditionStartNameFrom) and the binary path's valueless-value suppression.
XML_ELSE_FIXTURE = """<?xml version="1.0" encoding="utf-8"?>
<Profile xmlns:xsi="http://www.w3.org/2001/XMLSchema-instance" xmlns:xsd="http://www.w3.org/2001/XMLSchema">
  <Id>b8e1c2d3-0000-4000-8000-000000000001</Id>
  <Name>XML Else Fixture</Name>
  <Commands>
    <Command>
      <Id>b8e1c2d3-0000-4000-8000-000000000002</Id>
      <CommandString>branch test</CommandString>
      <ActionSequence>
        <CommandAction>
          <Ordinal>0</Ordinal>
          <ActionType>ConditionStart</ActionType>
          <Duration>0</Duration>
          <KeyCodes />
          <Z>1</Z>
          <ConditionPairing>1</ConditionPairing>
          <ConditionGroup>1</ConditionGroup>
          <ConditionStartNameFrom>{TXT:probe}</ConditionStartNameFrom>
          <ConditionStartOperator>8</ConditionStartOperator>
          <ConditionStartValue>0</ConditionStartValue>
          <ConditionStartValueType>0</ConditionStartValueType>
          <ConditionStartCompareToCondtion />
          <ConditionStartType>1</ConditionStartType>
        </CommandAction>
        <CommandAction>
          <Ordinal>1</Ordinal>
          <ActionType>ConditionElseIf</ActionType>
          <Duration>0</Duration>
          <KeyCodes />
          <Context2 xml:space="preserve"></Context2>
          <Z>1</Z>
          <ConditionPairing>2</ConditionPairing>
          <ConditionGroup>1</ConditionGroup>
          <ConditionStartNameFrom>{TXT:probe}</ConditionStartNameFrom>
          <ConditionStartOperator>0</ConditionStartOperator>
          <ConditionStartValue>0</ConditionStartValue>
          <ConditionStartValueType>0</ConditionStartValueType>
          <ConditionStartCompareToCondtion />
          <ConditionStartType>1</ConditionStartType>
        </CommandAction>
        <CommandAction>
          <Ordinal>2</Ordinal>
          <ActionType>ConditionElse</ActionType>
          <Duration>0</Duration>
          <KeyCodes />
          <Z>0</Z>
          <ConditionPairing>3</ConditionPairing>
          <ConditionGroup>1</ConditionGroup>
          <ConditionStartOperator>0</ConditionStartOperator>
          <ConditionStartValue>0</ConditionStartValue>
          <ConditionStartValueType>0</ConditionStartValueType>
          <ConditionStartType>0</ConditionStartType>
        </CommandAction>
        <CommandAction>
          <Ordinal>3</Ordinal>
          <ActionType>ConditionEnd</ActionType>
          <Duration>0</Duration>
          <KeyCodes />
          <Z>0</Z>
          <ConditionPairing>0</ConditionPairing>
          <ConditionGroup>1</ConditionGroup>
          <ConditionStartOperator>0</ConditionStartOperator>
          <ConditionStartValue>0</ConditionStartValue>
          <ConditionStartValueType>0</ConditionStartValueType>
          <ConditionStartType>0</ConditionStartType>
        </CommandAction>
      </ActionSequence>
    </Command>
  </Commands>
</Profile>
"""


class XmlElseAndValuelessTest(unittest.TestCase):
    """Shape parity with the binary path on the three verification findings: Else/End carry
    the block record {pairing}, present-but-empty Context2 binds as "" not None, and
    valueless Text operators (Has Been Set) omit the value key entirely."""

    def setUp(self):
        self.prof = vap2.decode_bytes(XML_ELSE_FIXTURE.encode("utf-8"), DICT)
        self.actions = self.prof["commands"][0]["actions"]

    def test_valueless_operator_omits_value_key(self):
        cond = self.actions[0]["condition"]
        self.assertEqual(cond["operator"], {"code": 8, "name": "Has Been Set"})
        self.assertNotIn("value", cond)

    def test_empty_string_value_binds_as_empty_not_none(self):
        cond = self.actions[1]["condition"]
        self.assertEqual(cond["operator"], {"code": 0, "name": "Equals"})
        self.assertEqual(cond["value"], "")

    def test_else_and_end_carry_block_record(self):
        self.assertEqual(self.actions[2]["block"], {"pairing": 3})
        self.assertEqual(self.actions[3]["block"], {"pairing": 0})
        self.assertNotIn("condition", self.actions[2])
        self.assertNotIn("condition", self.actions[3])


# WriteToLog from ground-truth sample 4.8 (Antaniserse/VAExtensions, verbatim fields) plus a
# present-but-empty Context variant; DecimalSet from the INFERRED template — target in
# ConditionSetName, value in DecimalContext1 by IntSet analogy, NO public sample exists
# (dictionary 0.4.0 marks the carrier plausible pending the VA import probe).
XML_SET_WRITE_FIXTURE = """<?xml version="1.0" encoding="utf-8"?>
<Profile xmlns:xsi="http://www.w3.org/2001/XMLSchema-instance" xmlns:xsd="http://www.w3.org/2001/XMLSchema">
  <Id>c9f2d4e5-0000-4000-8000-000000000001</Id>
  <Name>XML Set Write Fixture</Name>
  <Commands>
    <Command>
      <Id>c9f2d4e5-0000-4000-8000-000000000002</Id>
      <CommandString>set and write</CommandString>
      <ActionSequence>
        <CommandAction>
          <Ordinal>0</Ordinal>
          <ActionType>WriteToLog</ActionType>
          <Duration>0</Duration>
          <Delay>0</Delay>
          <KeyCodes />
          <Context>{TXT:VxResult}</Context>
          <X>3</X>
          <Y>0</Y>
          <Z>0</Z>
          <InputMode>0</InputMode>
          <ConditionPairing>0</ConditionPairing>
          <ConditionGroup>0</ConditionGroup>
          <DecimalContext1>0</DecimalContext1>
        </CommandAction>
        <CommandAction>
          <Ordinal>1</Ordinal>
          <ActionType>WriteToLog</ActionType>
          <Duration>0</Duration>
          <Delay>0</Delay>
          <KeyCodes />
          <Context></Context>
          <X>0</X>
          <Y>0</Y>
          <Z>0</Z>
          <InputMode>0</InputMode>
          <ConditionPairing>0</ConditionPairing>
          <ConditionGroup>0</ConditionGroup>
          <DecimalContext1>0</DecimalContext1>
        </CommandAction>
        <CommandAction>
          <Ordinal>2</Ordinal>
          <ActionType>DecimalSet</ActionType>
          <Duration>0</Duration>
          <Delay>0</Delay>
          <KeyCodes />
          <X>0</X>
          <Y>0</Y>
          <Z>0</Z>
          <InputMode>0</InputMode>
          <ConditionSetName xml:space="preserve">bbq</ConditionSetName>
          <ConditionSetCondition />
          <ConditionPairing>0</ConditionPairing>
          <ConditionGroup>0</ConditionGroup>
          <DecimalContext1>2.25</DecimalContext1>
        </CommandAction>
      </ActionSequence>
    </Command>
  </Commands>
</Profile>
"""


class XmlSetWriteTest(unittest.TestCase):
    """Wave-2 payload bindings: WriteToLog (23) text←Context with the present-empty vs
    absent distinction, DecimalSet (38, INFERRED carrier) targetVariable←ConditionSetName /
    value←DecimalContext1 in string form — record keys match the binary path exactly."""

    def setUp(self):
        self.prof = vap2.decode_bytes(XML_SET_WRITE_FIXTURE.encode("utf-8"), DICT)
        self.actions = self.prof["commands"][0]["actions"]

    def test_writetolog_code_and_text(self):
        a = self.actions[0]
        self.assertEqual(a["actionType"], {"code": 23, "name": "Write"})
        self.assertEqual(a["text"], "{TXT:VxResult}")
        self.assertNotIn("context", a)  # rebound as text, no duplicate generic key

    def test_writetolog_empty_context_binds_empty_string(self):
        self.assertEqual(self.actions[1]["text"], "")

    def test_decimalset_code_and_bindings(self):
        a = self.actions[2]
        self.assertEqual(a["actionType"], {"code": 38, "name": "SetDecimal"})
        self.assertEqual(a["targetVariable"], "bbq")
        self.assertEqual(a["value"], "2.25")


# Row-1 payload bindings on the XML path (build spec WP-B / plan W2.5): Say volume/rate,
# MouseAction context-gated fields, Pause duration, Launch Context/Context2/Context3, and
# the presence rules the binary path enforces (duration key per family, keyCodes always on
# key actions, truthiness gates on clickDuration/scroll_clicks). Carriers per dictionary
# 0.4.1 xml notes and the generator's ground-truth templates.
XML_ROW1_PAYLOAD_FIXTURE = """<?xml version="1.0" encoding="utf-8"?>
<Profile xmlns:xsi="http://www.w3.org/2001/XMLSchema-instance" xmlns:xsd="http://www.w3.org/2001/XMLSchema">
  <Id>a1b2c3d4-0000-4000-8000-000000000001</Id>
  <Name>XML Row1 Payload Fixture</Name>
  <Commands>
    <Command>
      <Id>a1b2c3d4-0000-4000-8000-000000000002</Id>
      <CommandString>row one sweep</CommandString>
      <ActionSequence>
        <CommandAction>
          <Ordinal>0</Ordinal>
          <ActionType>Say</ActionType>
          <Duration>0</Duration>
          <Delay>0</Delay>
          <KeyCodes />
          <Context>say-marker</Context>
          <X>43</X>
          <Y>7</Y>
          <Z>0</Z>
          <ConditionPairing>0</ConditionPairing>
          <ConditionGroup>0</ConditionGroup>
        </CommandAction>
        <CommandAction>
          <Ordinal>1</Ordinal>
          <ActionType>MouseAction</ActionType>
          <Duration>0.1</Duration>
          <Delay>0</Delay>
          <KeyCodes />
          <Context>LC</Context>
          <X>0</X>
          <Y>0</Y>
          <Z>0</Z>
          <ConditionPairing>0</ConditionPairing>
          <ConditionGroup>0</ConditionGroup>
        </CommandAction>
        <CommandAction>
          <Ordinal>2</Ordinal>
          <ActionType>MouseAction</ActionType>
          <Duration>0</Duration>
          <Delay>0</Delay>
          <KeyCodes />
          <Context>RC</Context>
          <X>0</X>
          <Y>0</Y>
          <Z>0</Z>
          <ConditionPairing>0</ConditionPairing>
          <ConditionGroup>0</ConditionGroup>
        </CommandAction>
        <CommandAction>
          <Ordinal>3</Ordinal>
          <ActionType>MouseAction</ActionType>
          <Duration>5</Duration>
          <Delay>0</Delay>
          <KeyCodes />
          <Context>SF</Context>
          <X>5</X>
          <Y>0</Y>
          <Z>0</Z>
          <ConditionPairing>0</ConditionPairing>
          <ConditionGroup>0</ConditionGroup>
        </CommandAction>
        <CommandAction>
          <Ordinal>4</Ordinal>
          <ActionType>MouseAction</ActionType>
          <Duration>0</Duration>
          <Delay>0</Delay>
          <KeyCodes />
          <Context>Move</Context>
          <X>333</X>
          <Y>444</Y>
          <Z>0</Z>
          <ConditionPairing>0</ConditionPairing>
          <ConditionGroup>0</ConditionGroup>
        </CommandAction>
        <CommandAction>
          <Ordinal>5</Ordinal>
          <ActionType>Pause</ActionType>
          <Duration>1.125</Duration>
          <Delay>0</Delay>
          <KeyCodes />
          <Context />
          <X>0</X>
          <Y>0</Y>
          <Z>0</Z>
          <ConditionPairing>0</ConditionPairing>
          <ConditionGroup>0</ConditionGroup>
        </CommandAction>
        <CommandAction>
          <Ordinal>6</Ordinal>
          <ActionType>Pause</ActionType>
          <Duration>0</Duration>
          <Delay>0</Delay>
          <KeyCodes />
          <Context />
          <X>0</X>
          <Y>0</Y>
          <Z>0</Z>
          <ConditionPairing>0</ConditionPairing>
          <ConditionGroup>0</ConditionGroup>
        </CommandAction>
        <CommandAction>
          <Ordinal>7</Ordinal>
          <ActionType>Launch</ActionType>
          <Duration>0</Duration>
          <Delay>0</Delay>
          <KeyCodes />
          <Context>C:\\probe\\launch-test.exe</Context>
          <Context2>--a1 --a2</Context2>
          <Context3>C:\\probe\\wd</Context3>
          <X>0</X>
          <Y>0</Y>
          <Z>0</Z>
          <ConditionPairing>0</ConditionPairing>
          <ConditionGroup>0</ConditionGroup>
        </CommandAction>
        <CommandAction>
          <Ordinal>8</Ordinal>
          <ActionType>Launch</ActionType>
          <Duration>0</Duration>
          <Delay>0</Delay>
          <KeyCodes />
          <Context>C:\\probe\\bare.exe</Context>
          <X>0</X>
          <Y>0</Y>
          <Z>0</Z>
          <ConditionPairing>0</ConditionPairing>
          <ConditionGroup>0</ConditionGroup>
        </CommandAction>
        <CommandAction>
          <Ordinal>9</Ordinal>
          <ActionType>KeyDown</ActionType>
          <Duration>0</Duration>
          <Delay>0</Delay>
          <KeyCodes>
            <unsignedShort>162</unsignedShort>
          </KeyCodes>
          <Context />
          <X>0</X>
          <Y>0</Y>
          <Z>0</Z>
          <ConditionPairing>0</ConditionPairing>
          <ConditionGroup>0</ConditionGroup>
        </CommandAction>
        <CommandAction>
          <Ordinal>10</Ordinal>
          <ActionType>PressKey</ActionType>
          <Duration>0</Duration>
          <Delay>0</Delay>
          <KeyCodes>
            <unsignedShort>67</unsignedShort>
          </KeyCodes>
          <Context />
          <X>0</X>
          <Y>0</Y>
          <Z>0</Z>
          <ConditionPairing>0</ConditionPairing>
          <ConditionGroup>0</ConditionGroup>
        </CommandAction>
        <CommandAction>
          <Ordinal>11</Ordinal>
          <ActionType>WriteToLog</ActionType>
          <Duration>0</Duration>
          <Delay>0</Delay>
          <KeyCodes />
          <Context>log line</Context>
          <X>0</X>
          <Y>0</Y>
          <Z>0</Z>
          <ConditionPairing>0</ConditionPairing>
          <ConditionGroup>0</ConditionGroup>
        </CommandAction>
        <CommandAction>
          <Ordinal>12</Ordinal>
          <ActionType>MouseAction</ActionType>
          <Duration>0.25</Duration>
          <Delay>0</Delay>
          <KeyCodes />
          <Context>Move</Context>
          <X>10</X>
          <Y>20</Y>
          <Z>0</Z>
          <ConditionPairing>0</ConditionPairing>
          <ConditionGroup>0</ConditionGroup>
        </CommandAction>
        <CommandAction>
          <Ordinal>13</Ordinal>
          <ActionType>DecimalSet</ActionType>
          <Duration>0</Duration>
          <Delay>0</Delay>
          <KeyCodes />
          <X>0</X>
          <Y>0</Y>
          <Z>0</Z>
          <ConditionSetName></ConditionSetName>
          <ConditionPairing>0</ConditionPairing>
          <ConditionGroup>0</ConditionGroup>
          <DecimalContext1></DecimalContext1>
        </CommandAction>
        <CommandAction>
          <Ordinal>14</Ordinal>
          <ActionType>DecimalSet</ActionType>
          <Duration>0</Duration>
          <Delay>0</Delay>
          <KeyCodes />
          <X>0</X>
          <Y>0</Y>
          <Z>0</Z>
          <ConditionPairing>0</ConditionPairing>
          <ConditionGroup>0</ConditionGroup>
        </CommandAction>
      </ActionSequence>
    </Command>
  </Commands>
</Profile>
"""


class XmlRow1PayloadTest(unittest.TestCase):
    """W2.5 parity closeout: every new XML binding carries the binary path's exact record
    keys, value types, and presence rules (actions.py is the contract)."""

    def setUp(self):
        self.prof = vap2.decode_bytes(XML_ROW1_PAYLOAD_FIXTURE.encode("utf-8"), DICT)
        self.actions = self.prof["commands"][0]["actions"]

    def test_say_bindings(self):
        a = self.actions[0]
        self.assertEqual(a["actionType"], {"code": 13, "name": "Say"})
        self.assertEqual(a["text"], "say-marker")
        self.assertEqual(a["volume"], 43)
        self.assertEqual(a["rate"], 7)
        # Binary _say assigns all five keys unconditionally; XML has no voice carrier.
        self.assertIn("voiceGuid", a)
        self.assertIn("voiceName", a)
        self.assertIsNone(a["voiceGuid"])
        self.assertIsNone(a["voiceName"])
        self.assertNotIn("context", a)
        self.assertNotIn("duration", a)

    def test_mouse_click_duration(self):
        a = self.actions[1]
        self.assertEqual(a["contextCode"], "LC")
        self.assertEqual(a["action"], "left_click")
        self.assertEqual(a["clickDuration"], 0.1)
        self.assertNotIn("scroll_clicks", a)
        self.assertNotIn("duration", a)
        self.assertNotIn("context", a)

    def test_mouse_zero_duration_omits_key(self):
        # Binary _mouse gates clickDuration on truthiness — 0.0 emits no key.
        a = self.actions[2]
        self.assertEqual(a["contextCode"], "RC")
        self.assertNotIn("clickDuration", a)
        self.assertNotIn("scroll_clicks", a)
        self.assertNotIn("duration", a)

    def test_mouse_scroll_clicks(self):
        a = self.actions[3]
        self.assertEqual(a["contextCode"], "SF")
        self.assertEqual(a["action"], "scroll_up")
        self.assertEqual(a["scroll_clicks"], 5.0)
        self.assertNotIn("clickDuration", a)
        self.assertNotIn("duration", a)

    def test_mouse_move_xy(self):
        a = self.actions[4]
        self.assertEqual(a["contextCode"], "Move")
        self.assertEqual(a["action"], "cursor_move")
        self.assertEqual((a["x"], a["y"]), (333, 444))
        self.assertNotIn("clickDuration", a)
        self.assertNotIn("scroll_clicks", a)

    def test_pause_duration(self):
        a = self.actions[5]
        self.assertEqual(a["actionType"], {"code": 2, "name": "Pause"})
        self.assertEqual(a["duration"], 1.125)
        self.assertNotIn("context", a)

    def test_pause_zero_duration_key_present(self):
        # Binary _pause: `_opt_double or 0.0` — the key is ALWAYS present on Pause.
        a = self.actions[6]
        self.assertEqual(a["duration"], 0.0)

    def test_launch_bindings(self):
        a = self.actions[7]
        self.assertEqual(a["actionType"], {"code": 3, "name": "Launch"})
        self.assertEqual(a["executablePath"], "C:\\probe\\launch-test.exe")
        self.assertEqual(a["arguments"], "--a1 --a2")
        self.assertEqual(a["workingDirectory"], "C:\\probe\\wd")
        self.assertNotIn("context", a)
        self.assertNotIn("duration", a)

    def test_launch_absent_fields_omitted(self):
        # Binary SIMPLE_STRING_FIELDS binds only present slots — missing Context2/3
        # elements must omit the keys, not bind None.
        a = self.actions[8]
        self.assertEqual(a["executablePath"], "C:\\probe\\bare.exe")
        self.assertNotIn("arguments", a)
        self.assertNotIn("workingDirectory", a)

    def test_keydown_has_no_duration_key(self):
        # Binary _keys_no_duration: KeyDown/Up/Toggle records never carry duration.
        a = self.actions[9]
        self.assertEqual(a["actionType"], {"code": 8, "name": "KeyDown"})
        self.assertEqual(a["keyCodes"], [{"vk": 162, "name": "lctrl"}])
        self.assertNotIn("duration", a)

    def test_presskey_zero_duration_key_present(self):
        # Binary _keys: duration ALWAYS present on PressKey, 0.0 included.
        a = self.actions[10]
        self.assertEqual(a["duration"], 0.0)
        self.assertEqual(a["keyCodes"], [{"vk": 67, "name": "c"}])

    def test_writetolog_has_no_duration_key(self):
        a = self.actions[11]
        self.assertEqual(a["text"], "log line")
        self.assertNotIn("duration", a)

    def test_mouse_move_truthy_duration_binds_click_duration(self):
        # Binary _mouse binds clickDuration from m[4] regardless of context (truthy-
        # gated), so Move + truthy Duration must bind it on the XML path too. INFERRED
        # pending W5 export confirmation (verifier finding 3, wave 1).
        a = self.actions[12]
        self.assertEqual(a["contextCode"], "Move")
        self.assertEqual(a["clickDuration"], 0.25)
        self.assertEqual((a["x"], a["y"]), (10, 20))
        self.assertNotIn("scroll_clicks", a)
        self.assertNotIn("duration", a)

    def test_setdecimal_present_empty_elements(self):
        # Binary rule (verifier finding 4): targetVariable = _opt_string(m[15]) — a
        # present-but-empty string slot reads ""; value = decimal16(m[25]) or None —
        # the value domain is a decimal string or None, NEVER "", so an empty
        # DecimalContext1 binds None.
        a = self.actions[13]
        self.assertEqual(a["actionType"], {"code": 38, "name": "SetDecimal"})
        self.assertIn("targetVariable", a)
        self.assertIn("value", a)
        self.assertEqual(a["targetVariable"], "")
        self.assertIsNone(a["value"])

    def test_setdecimal_absent_elements(self):
        # Missing carrier elements mirror absent binary slots: both keys still present
        # (binary _set_decimal assigns unconditionally), both None.
        a = self.actions[14]
        self.assertEqual(a["actionType"], {"code": 38, "name": "SetDecimal"})
        self.assertIn("targetVariable", a)
        self.assertIn("value", a)
        self.assertIsNone(a["targetVariable"])
        self.assertIsNone(a["value"])


# W5 row 2: Set family + FreeType. CommandAction bodies lifted VERBATIM from the banked
# ground-truth export samples (s4_textset / s4_boolset_true / s4_boolset_false / s4_intset
# / s4_condset / s4_freetype, 2.0.0 mining) — including the _caption/Caption noise and the
# IntSet's stale author strings in Context/Context2 (the documented XML-layer stale-slot
# hazard). Two additions are NOT sample-lifted and are labeled: a zero-delay FreeType
# (truthy-gate check) and an InputMode=3 BooleanSet (binary-mirror valueSource dispatch).
XML_ROW2_SET_FIXTURE = """<?xml version="1.0" encoding="utf-8"?>
<Profile xmlns:xsi="http://www.w3.org/2001/XMLSchema-instance" xmlns:xsd="http://www.w3.org/2001/XMLSchema">
  <Id>d4e5f6a7-0000-4000-8000-000000000001</Id>
  <Name>XML Row2 Set Fixture</Name>
  <Commands>
    <Command>
      <Id>d4e5f6a7-0000-4000-8000-000000000002</Id>
      <CommandString>set family sweep</CommandString>
      <ActionSequence>
        <CommandAction>
          <PairingSet>false</PairingSet>
          <PairingSetElse>false</PairingSetElse>
          <Ordinal>0</Ordinal>
          <ConditionMet xsi:nil="true" />
          <IndentLevel>0</IndentLevel>
          <ConditionSkip>false</ConditionSkip>
          <Id>95a33a3c-5da5-4f2b-9ee3-0f47fd01840f</Id>
          <ActionType>TextSet</ActionType>
          <Duration>0</Duration>
          <Delay>0</Delay>
          <KeyCodes />
          <Context>VxFile</Context>
          <Context2 xml:space="preserve">TestData\\TestConsole.exe</Context2>
          <Context3 />
          <Context4 />
          <X>0</X>
          <Y>0</Y>
          <Z>0</Z>
          <InputMode>0</InputMode>
          <ConditionSetName />
          <ConditionSetCondition />
          <ConditionPairing>0</ConditionPairing>
          <ConditionGroup>0</ConditionGroup>
          <DecimalContext1>0</DecimalContext1>
          <Disabled>false</Disabled>
        </CommandAction>
        <CommandAction>
          <_caption>Set Boolean [addressInput] to True</_caption>
          <Ordinal>1</Ordinal>
          <ConditionMet xsi:nil="true" />
          <IndentLevel>0</IndentLevel>
          <Caption>Set Boolean [addressInput] to True</Caption>
          <Id>626c2426-68a2-4201-b386-14ef4f081d37</Id>
          <ActionType>BooleanSet</ActionType>
          <Duration>0</Duration>
          <Delay>0</Delay>
          <KeyCodes />
          <Context>addressInput</Context>
          <Context2 />
          <Context3 />
          <Context4 />
          <X>0</X>
          <Y>0</Y>
          <Z>0</Z>
          <InputMode>0</InputMode>
          <ConditionPairing>0</ConditionPairing>
          <ConditionGroup>0</ConditionGroup>
          <Disabled>false</Disabled>
        </CommandAction>
        <CommandAction>
          <_caption>Set Boolean [jumping] to False</_caption>
          <Ordinal>2</Ordinal>
          <IndentLevel>0</IndentLevel>
          <Caption>Set Boolean [jumping] to False</Caption>
          <Id>199096b0-fce3-498f-afb5-2c1e43ce7ba2</Id>
          <ActionType>BooleanSet</ActionType>
          <Duration>0</Duration>
          <Delay>0</Delay>
          <KeyCodes />
          <Context>jumping</Context>
          <Context2 />
          <X>0</X>
          <Y>0</Y>
          <Z>0</Z>
          <InputMode>1</InputMode>
          <ConditionPairing>0</ConditionPairing>
          <ConditionGroup>0</ConditionGroup>
          <Disabled>false</Disabled>
        </CommandAction>
        <CommandAction>
          <Ordinal>3</Ordinal>
          <IndentLevel>0</IndentLevel>
          <Id>7dda3bdc-d27a-4265-93b4-032ac6f65565</Id>
          <ActionType>IntSet</ActionType>
          <Duration>0</Duration>
          <Delay>0</Delay>
          <KeyCodes />
          <Context>VxArgs</Context>
          <Context2 xml:space="preserve">title</Context2>
          <Context3 />
          <Context4 />
          <X>1</X>
          <Y>0</Y>
          <Z>0</Z>
          <InputMode>0</InputMode>
          <ConditionSetName xml:space="preserve">VxRow</ConditionSetName>
          <ConditionSetCondition />
          <ConditionPairing>0</ConditionPairing>
          <ConditionGroup>0</ConditionGroup>
          <Disabled>false</Disabled>
        </CommandAction>
        <CommandAction>
          <_caption>Set small int (condition) [speed] value to 3</_caption>
          <Ordinal>4</Ordinal>
          <IndentLevel>0</IndentLevel>
          <Caption>Set small int (condition) [speed] value to 3</Caption>
          <Id>71a4f5a7-5d65-4198-9654-081fa55d4805</Id>
          <ActionType>ConditionSet</ActionType>
          <Duration>0</Duration>
          <Delay>0</Delay>
          <KeyCodes />
          <X>3</X>
          <Y>0</Y>
          <Z>0</Z>
          <InputMode>0</InputMode>
          <ConditionSetName xml:space="preserve">speed</ConditionSetName>
          <ConditionPairing>0</ConditionPairing>
          <ConditionGroup>0</ConditionGroup>
          <Disabled>false</Disabled>
        </CommandAction>
        <CommandAction>
          <Ordinal>5</Ordinal>
          <IndentLevel>0</IndentLevel>
          <Id>38576152-0315-4af1-b663-0b73d40d70db</Id>
          <ActionType>FreeType</ActionType>
          <Duration>0.05</Duration>
          <Delay>0</Delay>
          <KeyCodes />
          <Context>{TXT:System1}</Context>
          <X>0</X>
          <Y>0</Y>
          <Z>0</Z>
          <InputMode>1</InputMode>
          <ConditionPairing>0</ConditionPairing>
          <ConditionGroup>0</ConditionGroup>
          <Disabled>false</Disabled>
        </CommandAction>
        <CommandAction>
          <Ordinal>6</Ordinal>
          <IndentLevel>0</IndentLevel>
          <ActionType>FreeType</ActionType>
          <Duration>0</Duration>
          <Delay>0</Delay>
          <KeyCodes />
          <Context>plain text</Context>
          <X>0</X>
          <Y>0</Y>
          <Z>0</Z>
          <InputMode>1</InputMode>
          <ConditionPairing>0</ConditionPairing>
          <ConditionGroup>0</ConditionGroup>
        </CommandAction>
        <CommandAction>
          <Ordinal>7</Ordinal>
          <IndentLevel>0</IndentLevel>
          <ActionType>BooleanSet</ActionType>
          <Duration>0</Duration>
          <Delay>0</Delay>
          <KeyCodes />
          <Context>toggler</Context>
          <X>0</X>
          <Y>0</Y>
          <Z>0</Z>
          <InputMode>3</InputMode>
          <ConditionPairing>0</ConditionPairing>
          <ConditionGroup>0</ConditionGroup>
        </CommandAction>
      </ActionSequence>
    </Command>
  </Commands>
</Profile>
"""


class XmlRow2SetFamilyTest(unittest.TestCase):
    """W5 row 2 bindings: record equality with the binary shape wherever a binary record
    exists (SetText/SetBoolean/SetInteger per actions.py), sample-proven fields only for
    the binary-undecoded codes (SetSmallInt 18, QuickInput 40 — FIELDS_UNDECODED on the
    binary path, so the XML record is richer by construction)."""

    def setUp(self):
        self.prof = vap2.decode_bytes(XML_ROW2_SET_FIXTURE.encode("utf-8"), DICT)
        self.actions = self.prof["commands"][0]["actions"]

    def test_settext_bindings(self):
        a = self.actions[0]
        self.assertEqual(a["actionType"], {"code": 21, "name": "SetText"})
        self.assertEqual(a["targetVariable"], "VxFile")
        self.assertEqual(a["value"], "TestData\\TestConsole.exe")
        self.assertNotIn("context", a)
        self.assertNotIn("duration", a)

    def test_setboolean_true(self):
        a = self.actions[1]
        self.assertEqual(a["actionType"], {"code": 36, "name": "SetBoolean"})
        self.assertEqual(a["targetVariable"], "addressInput")
        self.assertIs(a["value"], True)
        self.assertNotIn("valueSource", a)
        self.assertNotIn("context", a)

    def test_setboolean_false(self):
        a = self.actions[2]
        self.assertEqual(a["targetVariable"], "jumping")
        self.assertIs(a["value"], False)
        self.assertNotIn("valueSource", a)

    def test_setboolean_other_mode_mirrors_binary_marker(self):
        # Not sample-lifted: InputMode 3 must produce the binary path's exact honest
        # marker for unsampled modes 2-6 (actions.py _set_boolean), never a guessed value.
        a = self.actions[7]
        self.assertEqual(a["targetVariable"], "toggler")
        self.assertNotIn("value", a)
        self.assertEqual(a["valueSource"], {
            "mode": 3, "decoded": False,
            "note": "Set-Boolean value-source mode 2-6 inferred, unsampled (spec sec 9.4)",
        })

    def test_setinteger_literal_and_stale_slot_hazard(self):
        a = self.actions[3]
        self.assertEqual(a["actionType"], {"code": 37, "name": "SetInteger"})
        self.assertEqual(a["targetVariable"], "VxRow")
        self.assertEqual(a["value"], 1)
        # Stale author strings in Context/Context2 must NOT bind as operands. (The
        # binary record's mode-source field is named `source`, which COLLIDES with the
        # XML provenance key source="xml" — flagged for the schema owners; it cannot be
        # asserted absent here.)
        self.assertNotIn("context", a)
        for key in ("sourceVariable", "min", "max", "operand", "operation"):
            self.assertNotIn(key, a)
        self.assertEqual(a["source"], "xml")  # provenance only, never a mode source
        # valueSourceMode is deliberately unbound: no evidenced XML carrier (the W5
        # export probe owns closing this) — asserting its absence keeps the record
        # honest until a carrier is proven.
        self.assertNotIn("valueSourceMode", a)

    def test_setsmallint_conditionset(self):
        a = self.actions[4]
        self.assertEqual(a["actionType"], {"code": 18, "name": "SetSmallInt"})
        self.assertEqual(a["targetVariable"], "speed")
        self.assertEqual(a["value"], 3)
        self.assertNotIn("fieldsDecoded", a)

    def test_freetype_text_and_per_key_delay(self):
        a = self.actions[5]
        self.assertEqual(a["actionType"], {"code": 40, "name": "QuickInput"})
        self.assertEqual(a["text"], "{TXT:System1}")
        self.assertEqual(a["perKeyDelay"], 0.05)
        # Name-level split: the Duration element is the per-key delay here, never the
        # generic duration key.
        self.assertNotIn("duration", a)
        self.assertNotIn("context", a)

    def test_freetype_zero_delay_omits_key(self):
        # Not sample-lifted: truthy gate, matching the clickDuration precedent.
        a = self.actions[6]
        self.assertEqual(a["text"], "plain text")
        self.assertNotIn("perKeyDelay", a)


# Variable-duration PressKey: hold for {DEC:var} seconds. Carriers Y=1 +
# ConditionSetName + Duration=0, lifted verbatim from the VA-authored Cities Skylines II
# XML export 2026-08-14 (dictionary PressKey duration_variable note). The second press is
# the plain Y=0 form and rides the new F-key range (f13 inferred / f24 solid).
XML_VARIABLE_DURATION_FIXTURE = """<?xml version="1.0" encoding="utf-8"?>
<Profile xmlns:xsi="http://www.w3.org/2001/XMLSchema-instance" xmlns:xsd="http://www.w3.org/2001/XMLSchema">
  <Id>a7b3c1d2-0000-4000-8000-000000000001</Id>
  <Name>XML Variable Duration Fixture</Name>
  <Commands>
    <Command>
      <Id>a7b3c1d2-0000-4000-8000-000000000002</Id>
      <CommandString>camera hold</CommandString>
      <ActionSequence>
        <CommandAction>
          <Ordinal>0</Ordinal>
          <ActionType>PressKey</ActionType>
          <Duration>0</Duration>
          <Delay>0</Delay>
          <KeyCodes>
            <unsignedShort>87</unsignedShort>
          </KeyCodes>
          <Context />
          <X>0</X>
          <Y>1</Y>
          <Z>0</Z>
          <InputMode>0</InputMode>
          <ConditionSetName xml:space="preserve">pan</ConditionSetName>
          <ConditionPairing>0</ConditionPairing>
          <ConditionGroup>0</ConditionGroup>
          <DecimalContext1>0</DecimalContext1>
        </CommandAction>
        <CommandAction>
          <Ordinal>1</Ordinal>
          <ActionType>PressKey</ActionType>
          <Duration>0.1</Duration>
          <Delay>0</Delay>
          <KeyCodes>
            <unsignedShort>124</unsignedShort>
            <unsignedShort>135</unsignedShort>
          </KeyCodes>
          <Context />
          <X>0</X>
          <Y>0</Y>
          <Z>0</Z>
          <InputMode>0</InputMode>
          <ConditionPairing>0</ConditionPairing>
          <ConditionGroup>0</ConditionGroup>
          <DecimalContext1>0</DecimalContext1>
        </CommandAction>
      </ActionSequence>
    </Command>
  </Commands>
</Profile>
"""


class XmlVariableDurationPressTest(unittest.TestCase):
    """PressKey Y=1 binds durationVariable from ConditionSetName; Y=0 must NOT carry
    the key (presence is the semantic marker). The binary path binds the same key from
    the m[12]/m[15] carriers (BinaryVariableDurationPressTest)."""

    def setUp(self):
        self.prof = vap2.decode_bytes(XML_VARIABLE_DURATION_FIXTURE.encode("utf-8"),
                                      DICT)
        self.actions = self.prof["commands"][0]["actions"]

    def test_y1_binds_duration_variable(self):
        a = self.actions[0]
        self.assertEqual(a["actionType"], {"code": 0, "name": "PressKey"})
        self.assertEqual(a["durationVariable"], "pan")
        self.assertEqual(a["duration"], 0.0)
        self.assertEqual([k["vk"] for k in a["keyCodes"]], [87])

    def test_y0_omits_duration_variable(self):
        a = self.actions[1]
        self.assertNotIn("durationVariable", a)
        self.assertEqual(a["duration"], 0.1)

    def test_extended_f_key_names(self):
        # f13-f24 (VK 124-135) resolve canonically; endpoints of the new range.
        self.assertEqual([k["name"] for k in self.actions[1]["keyCodes"]],
                         ["f13", "f24"])
        self.assertEqual(DICT.key_name(124), "f13")
        self.assertEqual(DICT.key_name(131), "f20")
        self.assertEqual(DICT.key_name(135), "f24")


class BinaryVariableDurationPressTest(unittest.TestCase):
    """Binary carrier of the variable-duration press: the m[12] Y flag gates the m[15]
    variable name (VA binary re-exports 2026-08-15). Parity with the XML path — the
    field binds ONLY on flagged presses; ordinary presses must not carry the key."""

    VARHOLD = "VarHold Authoring Test-Profile bin.vap"
    CS2_BIN = "Cities Skylines II-Profile bin.vap"

    def test_varhold_flagged_presses_bind_duration_variable(self):
        require(self.VARHOLD)
        by_phrase = {c["phrase"]: c for c in decode(self.VARHOLD)["commands"]}
        presses = [a for a in by_phrase["pan [up; down]"]["actions"]
                   if a["actionType"]["code"] == 0]
        self.assertEqual([a["durationVariable"] for a in presses], ["pan", "pan"])
        self.assertEqual([a["duration"] for a in presses], [0.0, 0.0])
        self.assertEqual([k["name"] for a in presses for k in a["keyCodes"]],
                         ["w", "s"])

    def test_varhold_ordinary_press_omits_field(self):
        require(self.VARHOLD)
        by_phrase = {c["phrase"]: c for c in decode(self.VARHOLD)["commands"]}
        (a,) = by_phrase["voice toolbar"]["actions"]
        self.assertNotIn("durationVariable", a)
        self.assertEqual(a["duration"], 0.1)
        self.assertEqual([k["name"] for k in a["keyCodes"]], ["f13"])

    def test_cs2_binary_variable_press_census(self):
        # 10 flagged presses, 4 distinct variables (multi-char names included) —
        # the full confirmation set from the CS2 binary re-export.
        require(self.CS2_BIN)
        actions = [a for c in decode(self.CS2_BIN)["commands"] for a in c["actions"]
                   if "durationVariable" in a]
        self.assertEqual(len(actions), 10)
        self.assertEqual(sorted({a["durationVariable"] for a in actions}),
                         ["ang", "k", "pan", "z"])
        self.assertEqual({a["duration"] for a in actions}, {0.0})



class DateWriteFilePairTest(unittest.TestCase):
    """SetDate (43, XML DateSet) and WriteToFile (44, XML WriteText): the VA 2.2.0.0
    write-date-time export pair (2026-12-07), same profile saved as XML and binary. The
    binary and XML decodes must bind identical records — the pair is the proof of the
    m[15]/m[11] and m[6]/m[7]/m[12] carrier map."""

    XML = "write date-time-Profile.vap"
    BIN = "write date-time-Profile-bin.vap"
    _STRIP = {"offset", "head", "guid", "source"}

    def _norm(self, a):
        out = {k: v for k, v in a.items() if k not in self._STRIP}
        out["actionType"] = {k: v for k, v in out["actionType"].items() if k != "confidence"}
        return out

    def test_binary_xml_parity(self):
        require(self.XML)
        require(self.BIN)
        xa = [self._norm(a) for a in decode(self.XML)["commands"][0]["actions"]]
        ba = [self._norm(a) for a in decode(self.BIN)["commands"][0]["actions"]]
        self.assertEqual(xa, ba)
        self.assertEqual(len(xa), 2)

    def test_bound_fields(self):
        require(self.BIN)
        prof = decode(self.BIN)
        self.assertEqual(prof["census"]["unknownMarked"], 0)
        date, write = prof["commands"][0]["actions"]
        self.assertEqual(date["actionType"]["name"], "SetDate")
        self.assertEqual(date["targetVariable"], "dateVariableName")
        self.assertEqual(date["valueSourceMode"], 1)
        self.assertEqual(write["actionType"]["name"], "WriteToFile")
        self.assertEqual(write["filePath"], "C:\\Users\\User\\Desktop\\timelog.txt")
        self.assertEqual(write["writeMode"], 1)
        self.assertTrue(write["text"].startswith("\u2022 {DATEYEAR}:"))
        self.assertIn("\r\n", write["text"])


class DateWriteFileImportReexportTest(unittest.TestCase):
    """gen2's Date_Write_File_Test.vap imported into VA 2.2 and re-exported as binary
    (2026-12-07), with one user-added SetDate set to LOCAL time. The import-survival
    proof for both types, and the mode-0 sample: the local twin differs from the UTC
    action in m[11] alone."""

    FNAME = "Date Write File Test-Profile.vap"

    def test_reexport_fields(self):
        require(self.FNAME)
        prof = decode(self.FNAME)
        self.assertEqual(prof["census"]["unknownMarked"], 0)
        acts = prof["commands"][0]["actions"]
        self.assertEqual([a["actionType"]["name"] for a in acts],
                         ["SetDate", "SetDate", "WriteToFile", "Write"])
        self.assertEqual([a["valueSourceMode"] for a in acts[:2]], [1, 0])
        self.assertEqual({a["targetVariable"] for a in acts[:2]}, {"stamp"})
        self.assertEqual(acts[2]["text"],
                         "{DATEYEAR:stamp} {TIMEMILLISECOND:stamp}\r\n------\r\n")
        self.assertEqual(acts[2]["filePath"], "C:\\Users\\User\\Desktop\\timelog.txt")
        self.assertEqual(acts[2]["writeMode"], 1)


class Cs2BinaryXmlParityTest(unittest.TestCase):
    """W2.5 gate: binary decode of the CS2 reference profile vs XML decode of the profile
    the CURRENT generator emits from cities_skylines_2_conditional.json — field-identical
    action records for every row-1 type present, matched per command phrase. GUIDs and
    profile/command-level metadata (offsets, category provenance) are excluded; the action
    record is the contract."""

    # The dated archive IS the reference this gate was written against (41 commands,
    # binary form). The bare filename was overwritten 2026-08-14 by a later, larger
    # VA XML export that this fixture pair does not describe.
    BINARY = os.path.join("Archive", "Cities Skylines II-Profile 2026-07-12.vap")
    SOURCE_JSON = os.path.join(ROOT, "tests", "fixtures",
                               "cities_skylines_2_conditional.json")
    GENERATOR = os.path.join(ROOT, "skills", "voiceattack-generator", "scripts",
                             "vap_generator.py")

    # The ONLY legitimate command-set divergence in this pair: the reference profile's
    # zoom command was extended inside VoiceAttack after generation (it carries the
    # SetDecimal/Else/Write import-probe block), which also changed its phrase. Any
    # other one-sided command is a decode/generate defect and must FAIL — intersection
    # matching let a dropped command pass silently (verifier finding 2, wave 1).
    KNOWN_ONLY_BINARY = {"zoom [out; in] [more;]"}
    KNOWN_ONLY_XML = {"zoom [out; in]"}

    # Provenance keys, per source: binary carries offset/head/guid + a confidence tag,
    # XML carries source. Neither is action payload.
    _STRIP = {"offset", "head", "guid", "source"}

    @classmethod
    def _normalize(cls, action):
        out = {k: v for k, v in action.items() if k not in cls._STRIP}
        at = dict(out["actionType"])
        at.pop("confidence", None)
        out["actionType"] = at
        return out

    @staticmethod
    def _by_phrase(prof):
        """Document-order command lists per phrase, so duplicate phrases pair 1st-to-1st,
        2nd-to-2nd — never last-wins collapsed."""
        grouped = {}
        for c in prof["commands"]:
            grouped.setdefault(c["phrase"], []).append(c)
        return grouped

    def test_row1_field_parity(self):
        require(self.BINARY)
        if not (os.path.exists(self.SOURCE_JSON) and os.path.exists(self.GENERATOR)):
            self.skipTest("generator or cities_skylines_2_conditional.json missing")
        import subprocess
        import tempfile
        with tempfile.TemporaryDirectory() as tmp:
            out_vap = os.path.join(tmp, "cs2_generated.vap")
            proc = subprocess.run(
                [sys.executable, self.GENERATOR, self.SOURCE_JSON, out_vap],
                capture_output=True, text=True)
            self.assertEqual(proc.returncode, 0, proc.stderr or proc.stdout)
            xml_prof = vap2.decode_file(out_vap, DICT)
        bin_prof = decode(self.BINARY)

        bin_cmds = self._by_phrase(bin_prof)
        xml_cmds = self._by_phrase(xml_prof)
        # Phrase multisets must match up to the documented divergence: a command missing
        # from either side fails loudly, it never just shrinks the intersection.
        self.assertEqual(set(bin_cmds) - set(xml_cmds), self.KNOWN_ONLY_BINARY,
                         "commands only in the binary decode")
        self.assertEqual(set(xml_cmds) - set(bin_cmds), self.KNOWN_ONLY_XML,
                         "commands only in the XML decode")
        common = sorted(set(bin_cmds) & set(xml_cmds))
        self.assertGreater(len(common), 0, "no phrase-matched commands — pair broken")
        for phrase in common:
            self.assertEqual(len(bin_cmds[phrase]), len(xml_cmds[phrase]),
                             "duplicate count differs for phrase %r" % phrase)

        covered = {}
        mismatches = []
        compared = 0
        for phrase in common:
            for b_cmd, x_cmd in zip(bin_cmds[phrase], xml_cmds[phrase]):
                compared += 1
                b_acts = [self._normalize(a) for a in b_cmd["actions"]]
                x_acts = [self._normalize(a) for a in x_cmd["actions"]]
                self.assertEqual(len(b_acts), len(x_acts),
                                 "action count differs on %r" % phrase)
                for b, x in zip(b_acts, x_acts):
                    name = b["actionType"]["name"]
                    covered[name] = covered.get(name, 0) + 1
                    if b != x:
                        mismatches.append((phrase, b["index"], name, b, x))
        sys.stderr.write(
            "\n[CS2 binary-vs-XML parity] commands=%d actions-per-type=%s mismatches=%d\n"
            % (compared, sorted(covered.items()), len(mismatches)))
        self.assertEqual(mismatches, [], "field mismatches: %s" % mismatches[:3])
        # The pair must actually exercise the conditional row-1 core, or the gate is hollow.
        for must in ("PressKey", "BeginCondition", "ElseIf", "EndCondition"):
            self.assertIn(must, covered, "CS2 pair no longer exercises %s" % must)


@contextlib.contextmanager
def _scrubbed_dict_env():
    """Run with VAP_DICTIONARY_PATH unset. vap2/names.py reads it at EXEC time, so a
    module loaded outside this scope is already bound to whatever the ambient
    environment pointed at — load_tool_module must be called INSIDE."""
    saved = os.environ.pop("VAP_DICTIONARY_PATH", None)
    try:
        yield
    finally:
        if saved is not None:
            os.environ["VAP_DICTIONARY_PATH"] = saved


class AuditGateTest(unittest.TestCase):
    """Round-trip contract: dictionary_tools audit must report zero orphans against V2.

    Both tests pass vap2's names module as `live_decoder_mod` as well as the positional
    `decoder_mod`, so the finding-3 checks (empty audit-facing tables, dictionary
    identity by hash) actually run here. Before that these gates were HOLLOW: they
    asserted fail_count == 0 against set-differences anchored on tables that are empty
    whenever the dictionary is unresolvable, so they could not fail. Both scrub
    VAP_DICTIONARY_PATH — neither did, leaving them environment-sensitive."""

    def _load_tools_and_modules(self):
        import importlib.util
        import pathlib
        tools_path = os.path.join(ROOT, "schema", "dictionary_tools.py")
        gen_path = os.path.join(ROOT, "skills", "voiceattack-generator", "scripts", "vap_generator.py")
        if not (os.path.exists(tools_path) and os.path.exists(gen_path)):
            self.skipTest("audit tooling or generator missing")
        spec = importlib.util.spec_from_file_location("dictionary_tools", tools_path)
        tools = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(tools)
        d = tools.load_dict()
        decoder_mod = tools.load_tool_module(pathlib.Path(
            os.path.join(SCRIPTS, "vap2", "names.py")))
        gen_mod = tools.load_tool_module(pathlib.Path(gen_path))
        with open(gen_path) as f:
            gen_src = f.read()
        return tools, d, decoder_mod, gen_mod, gen_src

    def test_names_audit_zero_orphans(self):
        with _scrubbed_dict_env():
            tools, d, decoder_mod, gen_mod, gen_src = self._load_tools_and_modules()
            report = tools.audit(d, decoder_mod, gen_mod, gen_src,
                                 live_decoder_mod=decoder_mod,
                                 dict_path=str(tools.DICT_PATH))
        self.assertEqual(report["fail_count"], 0, report)
        # The gate is no longer hollow: the tables it differences are non-empty and
        # the dictionary vap2 loaded is the same file the audit loaded.
        self.assertEqual(report["live_decoder"]["empty_tables"], [])
        self.assertTrue(report["live_decoder"]["identity"].startswith("OK"),
                        report["live_decoder"]["identity"])

    def test_action_type_parked_vs_pending(self):
        """W6: the audit is gen2-aware and parked-aware. Deliberately-deferred types
        report as PARKED; a dictionary type that is emit-ready but neither emitted nor
        parked reports as PENDING (a real adopt-or-park decision), never buried."""
        with _scrubbed_dict_env():
            tools, d, decoder_mod, gen_mod, gen_src = self._load_tools_and_modules()
            at = tools.audit(d, decoder_mod, gen_mod, gen_src,
                             live_decoder_mod=decoder_mod,
                             dict_path=str(tools.DICT_PATH))["action_types"]

        # No orphan: everything gen2 emits exists in the dictionary.
        self.assertEqual(at["orphans_generator_handles_not_in_dict"], [])
        # The five shipped dark types are emitted; the SetSmallInt->IntSet normalization
        # means its decode-only "ConditionSet" string is NOT credited as emitted.
        self.assertIn("StartDictation", at["emitted_by_gen2"])
        self.assertIn("IntSet", at["emitted_by_gen2"])
        self.assertNotIn("ConditionSet", at["emitted_by_gen2"])
        # Deliberately-deferred types are parked, not pending.
        for parked in ("ExecuteCommand", "KillCommand", "WhileStart", "WhileEnd",
                       "PauseVariable", "ExitCommand", "ConditionSet"):
            self.assertIn(parked, at["parked_deferred_by_design"])
            self.assertNotIn(parked, at["pending_dict_xml_types_not_handled_by_generator"])
        # W6 gate closed: SetClipboard (the one formerly-pending emit-ready type) is now
        # wired, so nothing emit-ready is left pending.
        self.assertIn("SetClipboard", at["emitted_by_gen2"])
        self.assertEqual(at["pending_dict_xml_types_not_handled_by_generator"], [])


if __name__ == "__main__":
    unittest.main(verbosity=2)
