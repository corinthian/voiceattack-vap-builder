"""Fixpoint integration gate: decode(encode(decode(x))) == decode(x).

Repo-level home per the 2026-07-12 architecture ruling (Generator_Refactor_Plan §3):
the generator (gen2) is the top-tier component depending only on the dictionary; the
decoder (vap2) verifies its output from outside; the fixpoint test sits ABOVE both and
orchestrates the pair. Neither skill's own suite imports the other skill's code.

ACTIVE as of plan W3 (first blood) on exactly the three profiles gen2 can FULLY
represent: zoom-if-else, the Cities Skylines II VA re-export, and Zoom Zoom. Further
profiles graduate to this fixture set at W5 — do not add them early; presence of a
fixture is not passability.

The comparison dimensions are contractually frozen (VAP_Round_Trip_Contract.md, Fixpoint
section): canonical names, key codes, durations, action order, condition structure. Each
dimension is asserted EXPLICITLY and its compared items are COUNTED; a zero count on a
dimension the fixture contains fails the test — the R3 tripwire: a comparison that
passes because a dimension silently compared nothing is the exact failure mode this
guards against. A pass achieved by shrinking the compared subset is a stop-and-report,
not a pass.

Beyond the frozen dimensions, full normalized action records are compared, stripping
ONLY provenance (offset/head/guid/source + actionType.confidence — the same set the
decoder's binary-vs-XML parity test uses, no wider). A mismatch there is reported as a
DISTINCT failure so a frozen-dimension pass can never mask record drift; widening the
normalization to go green is a standing abort condition.

Run:  python3 -m unittest discover -s tests/integration -t . -v
"""

import os
import re
import sys
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.abspath(os.path.join(HERE, "..", ".."))
sys.path.insert(0, os.path.join(ROOT, "skills", "voiceattack-decoder", "scripts"))
sys.path.insert(0, os.path.join(ROOT, "skills", "voiceattack-generator", "scripts"))

import vap2  # noqa: E402
from gen2 import names as gen2_names, schema_input  # noqa: E402
from gen2.emit_profile import emit  # noqa: E402

GEN2_DICT = gen2_names.load()

# The W3 fixture set — exactly these three (plan §5 W3; module docstring). Reference
# profiles are gitignored local assets, so every fixture is skip-if-missing.
FIXTURES = {
    "zoom-if-else": os.path.join(ROOT, "reference profiles", "zoom-if-else.vap"),
    "cs2-reexport": os.path.join(ROOT, "reference profiles",
                                 "Cities Skylines II-Profile.vap"),
    "zoom-zoom": os.path.join(ROOT, "output files", "Zoom Zoom.vap"),
}

# Provenance-only normalization (mirrors test_vap2's parity-test set — no wider).
_STRIP = {"offset", "head", "guid", "source"}
_DURATION_FIELDS = ("duration", "clickDuration", "scroll_clicks")
# The five contractually frozen dimensions. All three W3 fixtures contain all five
# (conditions included: Zoom Zoom carries two blocks, zoom-if-else and CS2 theirs),
# so every count must land nonzero on every fixture.
_DIMENSIONS = ("names", "keycodes", "durations", "order", "conditions")


def require(path):
    if not os.path.exists(path):
        raise unittest.SkipTest("missing local asset: %s" % os.path.basename(path))


def _normalize(action):
    out = {k: v for k, v in action.items() if k not in _STRIP}
    at = out.get("actionType")
    if isinstance(at, dict):
        out["actionType"] = {k: v for k, v in at.items() if k != "confidence"}
    return out


class FixpointTest(unittest.TestCase):
    """decode(encode(decode(x))) == decode(x) on the solid subset — the encoder's
    definition of done and a decoder-V2 regression gate (contract, Fixpoint section)."""

    maxDiff = None

    def assert_fixpoint(self, path):
        require(path)
        j1 = vap2.decode_file(path)
        model = schema_input.parse(j1)
        xml, warnings = emit(model, GEN2_DICT)
        # W3 gate: ZERO warnings — these fixtures are fully representable, so any
        # warning IS a refusal or a confidence regression, never noise.
        self.assertEqual(warnings, [], "encode must be warning- and refusal-free")
        j2 = vap2.decode_bytes(xml.encode("utf-8"))

        counts = {d: 0 for d in _DIMENSIONS}

        # Command level: order preserved, phrase lists equal (document order, which
        # also pairs any duplicate phrases positionally), category values equal.
        self.assertEqual([c["phrase"] for c in j1["commands"]],
                         [c["phrase"] for c in j2["commands"]],
                         "command order / phrase list")
        self.assertEqual([c["category"]["value"] for c in j1["commands"]],
                         [c["category"]["value"] for c in j2["commands"]],
                         "category values")

        for ci, (cmd1, cmd2) in enumerate(zip(j1["commands"], j2["commands"])):
            where = "command %d (%r)" % (ci, cmd1["phrase"])
            a1s, a2s = cmd1["actions"], cmd2["actions"]
            self.assertEqual(len(a1s), len(a2s), "%s: action count" % where)

            # Frozen dimensions: action order + canonical names (asserted together on
            # the ordered name sequence; each counted per action).
            names1 = [a.get("actionType", {}).get("name") for a in a1s]
            names2 = [a.get("actionType", {}).get("name") for a in a2s]
            self.assertEqual(names1, names2,
                             "%s: action order / canonical names" % where)
            counts["order"] += len(names1)
            counts["names"] += len(names1)

            for ai, (a1, a2) in enumerate(zip(a1s, a2s)):
                loc = "%s action %d (%s)" % (where, ai, names1[ai])

                # Frozen dimension: key codes.
                if "keyCodes" in a1 or "keyCodes" in a2:
                    vks1 = [k.get("vk") for k in a1.get("keyCodes", [])]
                    vks2 = [k.get("vk") for k in a2.get("keyCodes", [])]
                    self.assertEqual(vks1, vks2, "%s: key codes" % loc)
                    counts["keycodes"] += len(vks1)

                # Frozen dimension: durations (all three duration-family carriers,
                # compared on presence AND value — present-vs-absent is contract).
                for f in _DURATION_FIELDS:
                    if f in a1 or f in a2:
                        self.assertEqual(a1.get(f), a2.get(f), "%s: %s" % (loc, f))
                        counts["durations"] += 1

                # Frozen dimension: condition structure — compare records on
                # Begin/ElseIf and block records on Else/End, field by field. The
                # value is compared on presence AND content: the valueless-operator
                # suppression rule must survive the round trip.
                if "condition" in a1 or "condition" in a2:
                    c1, c2 = a1.get("condition"), a2.get("condition")
                    self.assertIsNotNone(c1, "%s: condition only in j2" % loc)
                    self.assertIsNotNone(c2, "%s: condition only in j1" % loc)
                    for label, get in (
                            ("valueType",
                             lambda c: (c.get("valueType") or {}).get("name")),
                            ("operator",
                             lambda c: (c.get("operator") or {}).get("name")),
                            ("leftOperand", lambda c: c.get("leftOperand")),
                            ("value", lambda c: ("value" in c, c.get("value"))),
                            ("pairing", lambda c: c.get("pairing")),
                            ("blockOrdinal", lambda c: c.get("blockOrdinal"))):
                        self.assertEqual(get(c1), get(c2),
                                         "%s: condition %s" % (loc, label))
                    counts["conditions"] += 1
                if "block" in a1 or "block" in a2:
                    self.assertEqual(a1.get("block"), a2.get("block"),
                                     "%s: block pairing" % loc)
                    counts["conditions"] += 1

                # Full-record parity beyond the frozen dimensions. NEVER widen the
                # normalization to make this pass — stop and report instead.
                f1, f2 = _normalize(a1), _normalize(a2)
                if f1 != f2:
                    fields = sorted(k for k in set(f1) | set(f2)
                                    if f1.get(k) != f2.get(k))
                    self.fail("fixpoint holds on frozen dimensions but full-record "
                              "parity fails on %r at %s (j1=%r j2=%r)"
                              % (fields, loc,
                                 {k: f1.get(k) for k in fields},
                                 {k: f2.get(k) for k in fields}))

        # R3 tripwire: every frozen dimension must have compared something on every
        # W3 fixture — a zero count means the comparison flattered itself.
        for dim in _DIMENSIONS:
            self.assertGreater(counts[dim], 0,
                               "dimension %r compared NOTHING on this fixture "
                               "(R3 tripwire)" % dim)
        return counts

    def test_fixpoint_zoom_if_else(self):
        self.assert_fixpoint(FIXTURES["zoom-if-else"])

    def test_fixpoint_cities_skylines_2_reexport(self):
        self.assert_fixpoint(FIXTURES["cs2-reexport"])

    def test_fixpoint_zoom_zoom(self):
        self.assert_fixpoint(FIXTURES["zoom-zoom"])


class Row2SyntheticFixpointTest(unittest.TestCase):
    """W5 fixpoint-style gate on a SYNTHETIC profile carrying all five row-2 types —
    its own class by ruling: the three W3 fixtures above stay exactly as ruled.

    The synthetic source is gen2's own emission of four row-2 commands plus a forged
    legacy ConditionSet action (VA1 Small-Int set — no modern tool emits one, so it is
    forged from an IntSet chunk exactly the way legacy exports carry it). Gate:
    decode -> encode -> decode is stable, where the FIRST application performs the
    SANCTIONED NORMALIZATION SetSmallInt -> SetInteger (VA2 Small-Int/Integer merge —
    ruling, not drift, and loud: exactly one warning), and the SECOND application is
    an exact fixed point: zero warnings, records identical."""

    def _sanction(self, action):
        """Apply the sanctioned name mapping to a j1 record for comparison."""
        out = _normalize(action)
        at = out.get("actionType")
        if isinstance(at, dict) and at.get("name") == "SetSmallInt":
            out["actionType"] = {"code": 37, "name": "SetInteger"}
        return out

    def test_row2_synthetic_fixpoint(self):
        model = {"profile": {"id": None, "name": "Row2Synth"},
                 "commands": [{"phrase": "all five", "category": "w5", "actions": [
                     {"actionType": {"code": 21, "name": "SetText"},
                      "targetVariable": "VxFile", "value": "TestData"},
                     {"actionType": {"code": 36, "name": "SetBoolean"},
                      "targetVariable": "submit", "value": True},
                     {"actionType": {"code": 37, "name": "SetInteger"},
                      "targetVariable": "VxRow", "value": 1},
                     {"actionType": {"code": 40, "name": "QuickInput"},
                      "text": "{TXT:System1}", "perKeyDelay": 0.05},
                     {"actionType": {"code": 37, "name": "SetInteger"},
                      "targetVariable": "legacyspeed", "value": 3},
                 ]}]}
        xml, warnings = emit(model, GEN2_DICT)
        self.assertEqual(warnings, [])
        # Forge the legacy Small-Int set: the donor is the unique IntSet chunk that
        # carries ConditionSetName "legacyspeed".
        donor = None
        for m in re.finditer(r"<CommandAction>.*?</CommandAction>", xml, re.S):
            if "legacyspeed" in m.group(0):
                donor = m.group(0)
        self.assertIsNotNone(donor)
        forged = donor.replace("<ActionType>IntSet</ActionType>",
                               "<ActionType>ConditionSet</ActionType>")
        self.assertNotEqual(donor, forged)
        synthetic = xml.replace(donor, forged)

        j1 = vap2.decode_bytes(synthetic.encode("utf-8"))
        names1 = [a["actionType"]["name"]
                  for a in j1["commands"][0]["actions"]]
        self.assertEqual(names1, ["SetText", "SetBoolean", "SetInteger",
                                  "QuickInput", "SetSmallInt"])

        # First application: normalizes SetSmallInt -> IntSet, loudly (exactly once).
        xml2, warnings2 = emit(schema_input.parse(j1), GEN2_DICT)
        self.assertEqual(len(warnings2), 1, warnings2)
        self.assertIn("sanctioned normalization", warnings2[0])
        j2 = vap2.decode_bytes(xml2.encode("utf-8"))
        acts1 = [self._sanction(a) for a in j1["commands"][0]["actions"]]
        acts2 = [_normalize(a) for a in j2["commands"][0]["actions"]]
        self.assertEqual(acts1, acts2)

        # Second application: exact fixed point — no warnings, records identical.
        xml3, warnings3 = emit(schema_input.parse(j2), GEN2_DICT)
        self.assertEqual(warnings3, [])
        j3 = vap2.decode_bytes(xml3.encode("utf-8"))
        self.assertEqual([_normalize(a) for a in j2["commands"][0]["actions"]],
                         [_normalize(a) for a in j3["commands"][0]["actions"]])
        self.assertEqual([c["phrase"] for c in j2["commands"]],
                         [c["phrase"] for c in j3["commands"]])


class DarkTypeParameterlessFixpointTest(unittest.TestCase):
    """W5 close (plan D3 branch 0): the five parameterless dark types whose XML
    ActionType strings were oracle-verified by the W5 Export (dictionary 0.5.0).
    They carry no operands, so each emits via the default skeleton with only its
    xml_action_type varying — the round trip proves both the emit name AND the
    decoder's xml->code reverse map (built from the same dictionary field).

    ExecuteCommand/KillCommand (by-GUID cross-ref), PauseVariable/ExitCommand
    (decoder-parked operands) and SoundFile (single sample) are deliberately absent:
    ground-truthed in the dictionary, emission deferred to a future release."""

    # (schema code, canonical name, VA's oracle-verified XML ActionType string)
    DARK = [
        (25, "DictationMode", "StartDictation"),
        (26, "StopDictation", "StopDictation"),
        (27, "ClearDictationBuffer", "ClearDictation"),
        (50, "StartListening", "InternalProcess_StartListening"),
        (51, "StopListening", "InternalProcess_StopListening"),
    ]

    def test_dark_type_parameterless_fixpoint(self):
        model = {"profile": {"id": None, "name": "DarkTypes"},
                 "commands": [{"phrase": "all five", "category": "w5", "actions": [
                     {"actionType": {"code": c, "name": n}} for c, n, _ in self.DARK]}]}

        xml, warnings = emit(model, GEN2_DICT)
        self.assertEqual(warnings, [])
        # Emit side: VA's verbatim XML ActionType strings, in order.
        emitted = re.findall(r"<ActionType>(.*?)</ActionType>", xml)
        self.assertEqual(emitted, [x for _, _, x in self.DARK])

        # Decode side: the dictionary-derived xml->code reverse map restores each
        # canonical name and code exactly.
        j1 = vap2.decode_bytes(xml.encode("utf-8"))
        acts = j1["commands"][0]["actions"]
        self.assertEqual([a["actionType"]["name"] for a in acts],
                         [n for _, n, _ in self.DARK])
        self.assertEqual([a["actionType"]["code"] for a in acts],
                         [c for c, _, _ in self.DARK])

        # Exact fixed point: re-emit is warning-free and records are identical.
        xml2, warnings2 = emit(schema_input.parse(j1), GEN2_DICT)
        self.assertEqual(warnings2, [])
        j2 = vap2.decode_bytes(xml2.encode("utf-8"))
        self.assertEqual([_normalize(a) for a in j1["commands"][0]["actions"]],
                         [_normalize(a) for a in j2["commands"][0]["actions"]])


class SetClipboardFixpointTest(unittest.TestCase):
    """W6 gate closure: SetClipboard (24) wired to emit. Its XML carrier is Context=text,
    identical to Write (dictionary ground truth, Probe B) — round-trip-verified so the
    audit's one pending emit-ready entry is honestly closed, not parked."""

    def test_setclipboard_fixpoint(self):
        model = {"profile": {"id": None, "name": "Clip"},
                 "commands": [{"phrase": "copy marker", "category": "w6", "actions": [
                     {"actionType": {"code": 24, "name": "SetClipboard"},
                      "text": "clip-marker {TXT:x}"}]}]}
        xml, warnings = emit(model, GEN2_DICT)
        self.assertEqual(warnings, [])
        self.assertIn("<ActionType>SetClipboard</ActionType>", xml)
        self.assertIn("<Context>clip-marker {TXT:x}</Context>", xml)

        j1 = vap2.decode_bytes(xml.encode("utf-8"))
        act = j1["commands"][0]["actions"][0]
        self.assertEqual(act["actionType"]["name"], "SetClipboard")
        self.assertEqual(act["text"], "clip-marker {TXT:x}")

        xml2, warnings2 = emit(schema_input.parse(j1), GEN2_DICT)
        self.assertEqual(warnings2, [])
        j2 = vap2.decode_bytes(xml2.encode("utf-8"))
        self.assertEqual([_normalize(a) for a in j1["commands"][0]["actions"]],
                         [_normalize(a) for a in j2["commands"][0]["actions"]])


class VariableDurationPressFixpointTest(unittest.TestCase):
    """Variable-duration PressKey: hold the key for {DEC:var} seconds. XML carriers
    Y=1 + ConditionSetName=<decimal variable> + Duration=0 — ground truth the
    VA-authored Cities Skylines II XML export 2026-08-14 (10 instances, all four
    camera commands; dictionary PressKey duration_variable note). The CS2 fixture
    exercises the real thing where local assets exist; this synthetic class is the
    portable guard. The plain press rides the f13/f24 dictionary keys (both ends of
    the new F-key range: inferred and solid) through the same round trip."""

    def test_variable_duration_press_fixpoint(self):
        model = {"profile": {"id": None, "name": "VarHold"},
                 "commands": [{"phrase": "camera hold", "category": "camera",
                               "actions": [
                     {"actionType": {"code": 38, "name": "SetDecimal"},
                      "targetVariable": "pan", "value": 0.5},
                     {"actionType": {"code": 0, "name": "PressKey"},
                      "durationVariable": "pan",
                      "keyCodes": [{"vk": 87, "name": "w"}]},
                     {"actionType": {"code": 0, "name": "PressKey"},
                      "duration": 0.1,
                      "keyCodes": [{"vk": 124, "name": "f13"},
                                   {"vk": 135, "name": "f24"}]},
                 ]}]}
        xml, warnings = emit(model, GEN2_DICT)
        self.assertEqual(warnings, [])
        # Emit side: the exact VA carriers, and no fixed duration on the hold.
        self.assertIn("<Y>1</Y>", xml)
        self.assertIn('<ConditionSetName xml:space="preserve">pan</ConditionSetName>',
                      xml)

        j1 = vap2.decode_bytes(xml.encode("utf-8"))
        acts = j1["commands"][0]["actions"]
        hold, plain = acts[1], acts[2]
        self.assertEqual(hold["actionType"]["name"], "PressKey")
        self.assertEqual(hold["durationVariable"], "pan")
        self.assertEqual(hold["duration"], 0.0)
        self.assertEqual([k["name"] for k in hold["keyCodes"]], ["w"])
        # Y=0 press: the field must NOT appear (presence is the semantic marker).
        self.assertNotIn("durationVariable", plain)
        self.assertEqual([k["name"] for k in plain["keyCodes"]], ["f13", "f24"])

        # Exact fixed point: re-emit is warning-free and records are identical.
        xml2, warnings2 = emit(schema_input.parse(j1), GEN2_DICT)
        self.assertEqual(warnings2, [])
        j2 = vap2.decode_bytes(xml2.encode("utf-8"))
        self.assertEqual([_normalize(a) for a in j1["commands"][0]["actions"]],
                         [_normalize(a) for a in j2["commands"][0]["actions"]])



class DateWriteFileFixpointTest(unittest.TestCase):
    """SetDate (DateSet) + WriteToFile (WriteText), dictionary 0.6.0 — carriers from the
    VA 2.2.0.0 write-date-time export pair (2026-12-07). Portable synthetic guard plus
    the real pair where the local assets exist. CRLF in the file text must survive the
    XML round trip (emitted as &#xD;, as VA does)."""

    MODEL = {"profile": {"id": None, "name": "DateFile"},
             "commands": [{"phrase": "write date-time", "category": None, "actions": [
                 {"actionType": {"code": 43, "name": "SetDate"},
                  "targetVariable": "now", "valueSourceMode": 1},
                 {"actionType": {"code": 43, "name": "SetDate"},
                  "targetVariable": "now", "valueSourceMode": 0},
                 {"actionType": {"code": 44, "name": "WriteToFile"},
                  "text": "{DATEYEAR:now}\r\n------\r\n",
                  "filePath": "C:\\Users\\User\\Desktop\\timelog.txt",
                  "writeMode": 1}]}]}

    def test_synthetic_fixpoint(self):
        xml, warnings = emit(self.MODEL, GEN2_DICT)
        self.assertEqual(warnings, [])
        j1 = vap2.decode_bytes(xml.encode("utf-8"))
        acts = [_normalize(a) for a in j1["commands"][0]["actions"]]
        self.assertEqual(acts[0]["targetVariable"], "now")
        self.assertEqual(acts[0]["valueSourceMode"], 1)
        self.assertEqual(acts[1]["valueSourceMode"], 0)
        self.assertEqual(acts[2]["text"], "{DATEYEAR:now}\r\n------\r\n")
        self.assertEqual(acts[2]["filePath"], "C:\\Users\\User\\Desktop\\timelog.txt")
        self.assertEqual(acts[2]["writeMode"], 1)
        xml2, warnings2 = emit(schema_input.parse(j1), GEN2_DICT)
        self.assertEqual(warnings2, [])
        j2 = vap2.decode_bytes(xml2.encode("utf-8"))
        self.assertEqual(acts, [_normalize(a) for a in j2["commands"][0]["actions"]])

    def test_reference_pair_fixpoint(self):
        compared = 0
        for name in ("write date-time-Profile.vap", "write date-time-Profile-bin.vap",
                     "Date Write File Test-Profile.vap"):
            path = os.path.join(ROOT, "reference profiles", name)
            if not os.path.exists(path):
                continue
            compared += 1
            with self.subTest(profile=name):
                j1 = vap2.decode_file(path)
                xml, warnings = emit(schema_input.parse(j1), GEN2_DICT)
                self.assertEqual(warnings, [])
                j2 = vap2.decode_bytes(xml.encode("utf-8"))
                self.assertEqual([_normalize(a) for a in j1["commands"][0]["actions"]],
                                 [_normalize(a) for a in j2["commands"][0]["actions"]])
        if not compared:
            # R3 tripwire: never pass having compared nothing (gitignored assets).
            self.skipTest("missing local assets: write date-time / Date Write File Test")

    def test_unsampled_modes_refuse_loudly(self):
        import copy
        model = copy.deepcopy(self.MODEL)
        model["commands"][0]["actions"][0]["valueSourceMode"] = 2
        model["commands"][0]["actions"][1]["valueSourceMode"] = True
        model["commands"][0]["actions"][2]["writeMode"] = 0
        xml, warnings = emit(model, GEN2_DICT)
        self.assertEqual(len(warnings), 3)
        self.assertIn("SetDate value-source mode 2 is unsampled", warnings[0])
        self.assertIn("SetDate value-source mode True is unsampled", warnings[1])
        self.assertIn("WriteToFile write mode 0 is unsampled", warnings[2])
        self.assertNotIn("DateSet", xml)
        self.assertNotIn("WriteText", xml)

    def test_missing_path_drops_loudly(self):
        import copy
        model = copy.deepcopy(self.MODEL)
        del model["commands"][0]["actions"][2]["filePath"]
        xml, warnings = emit(model, GEN2_DICT)
        self.assertEqual(len(warnings), 1)
        self.assertIn("non-empty string 'filePath'", warnings[0])
        self.assertNotIn("WriteText", xml)



class CrlfRoundTripTest(unittest.TestCase):
    """CRLF survives emit -> decode on EVERY action-level string. A literal CR in XML
    element content is normalized to LF by the parser (XML 1.0 sec 2.11), so before
    the fix Write/Say/SetText/QuickInput/SetClipboard/Launch/condition values came back
    with \\n where \\r\\n went in. gen2 now emits CR as &#xD;, as VA's own export does."""

    T = "line1\r\nline2\rline3\n"

    def test_every_text_field_keeps_cr(self):
        t = self.T
        model = {"profile": {"id": None, "name": "Crlf"},
                 "commands": [{"phrase": "crlf", "category": None, "actions": [
                     {"actionType": {"code": 13, "name": "Say"}, "text": t,
                      "volume": 100, "rate": 0},
                     {"actionType": {"code": 23, "name": "Write"}, "text": t},
                     {"actionType": {"code": 24, "name": "SetClipboard"}, "text": t},
                     {"actionType": {"code": 40, "name": "QuickInput"}, "text": t},
                     {"actionType": {"code": 21, "name": "SetText"},
                      "targetVariable": "v", "value": t},
                     {"actionType": {"code": 3, "name": "Launch"},
                      "executablePath": t, "arguments": t, "workingDirectory": t},
                     {"actionType": {"code": 19, "name": "BeginCondition"},
                      "condition": {"valueType": {"code": 0, "name": "Text"},
                                    "operator": {"code": 0, "name": "Equals"},
                                    "leftOperand": "{TXT:v}", "value": t}},
                     {"actionType": {"code": 20, "name": "EndCondition"}},
                 ]}]}
        xml, warnings = emit(model, GEN2_DICT)
        self.assertNotIn("\r", xml)
        j1 = vap2.decode_bytes(xml.encode("utf-8"))
        acts = j1["commands"][0]["actions"]
        got = {
            "Say": acts[0]["text"], "Write": acts[1]["text"],
            "SetClipboard": acts[2]["text"], "QuickInput": acts[3]["text"],
            "SetText": acts[4]["value"],
            "Launch.path": acts[5]["executablePath"],
            "Launch.args": acts[5]["arguments"],
            "Launch.workdir": acts[5]["workingDirectory"],
            "condition": acts[6]["condition"]["value"],
        }
        for field, value in got.items():
            with self.subTest(field=field):
                self.assertEqual(value, t)
        # And it is a fixed point.
        xml2, _ = emit(schema_input.parse(j1), GEN2_DICT)
        j2 = vap2.decode_bytes(xml2.encode("utf-8"))
        self.assertEqual([_normalize(a) for a in acts],
                         [_normalize(a) for a in j2["commands"][0]["actions"]])


if __name__ == "__main__":
    unittest.main(verbosity=2)
