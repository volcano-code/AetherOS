"""Original synthetic repository snapshots. Only issue, target and ranked sources are promptable."""

from dataclasses import dataclass
from itertools import combinations
import json
from pathlib import Path

from aetheros.evaluation.agent_cases import PUBLIC
from aetheros.evaluation.catalog import Examples, Task
from aetheros.evaluation.split import check_pair

ROOT = Path(__file__).resolve().parents[2]
TARGET = "src/solution.py"


@dataclass(frozen=True)
class Case:
    category: str
    task: Task
    policy: str
    neighbor: str

    def files(self):
        return {TARGET: self.task.before, "src/handbook.py": self.policy + "\n",
                "src/metrics.py": self.neighbor + "\n",
                "src/display.py": 'DISPLAY = "Dashboard preview: use compact labels and local time."\n',
                "src/archive.py": 'ARCHIVE = "Keep raw samples in original order for 30 days."\n'}


def _case(category, name, params, issue, rule, neighbor, before, wrong, correct, other, dev, independent):
    def source(body):
        return f"def {name}({params}):\n    " + body.replace("\n", "\n    ") + "\n"
    task = Task(name, issue, name, *map(source, (before, wrong, correct, other)),
                Examples.of(*dev), tuple(f"{name}_{i}" for i in range(len(dev))),
                Examples.of(*independent))
    return Case(category, task, rule, neighbor)


CASES = (
    _case("priority", "announcer", "feeds",
          "Fix the announcer mixer. Given a list of active feed names, return the winning name "
          "using studio precedence, regardless of arrival order. Ignore unknowns and use 'mute' if none qualify.",
          'STUDIO = "Announcer mixer feed precedence, highest first: interpreter, host, music."',
          'METER = "Mixer feed meters display music first, then host and interpreter."',
          "return feeds[0] if feeds else 'mute'",
          "for f in ('host','interpreter','music'):\n    if f in feeds: return f\nreturn 'mute'",
          "return next((s for s in ('interpreter','host','music') if s in feeds), 'mute')",
          "for f in ['interpreter','host','music']:\n    if f in set(feeds):\n        return f\nreturn 'mute'",
          [((['music','host'],),'host'), (([],),'mute')],
          [((['host','interpreter'],),'interpreter'), ((['aux'],),'mute'),
           ((['music','host','interpreter'],),'interpreter'), ((['host','host'],),'host'),
           ((['aux','music'],),'music'), ((['interpreter','host'],),'interpreter')]),
    _case("units", "probe_degrees", "raw",
          "Fix probe_degrees for signed integer ceramic probe samples. Apply the kiln calibration "
          "in the correct order. Return degrees Celsius as a float, without rounding.",
          'KILN = "Ceramic probe calibration: raw zero is 12 counts. Each count above or below zero spans 0.25 degrees Celsius."',
          'PANEL = "Kiln display refreshes at 12 samples per second and shows whole degrees."',
          "degrees = raw / 4\nreturn degrees - 12",
          "return float((raw - 12) // 4)",
          "return (raw - 12) / 4.0",
          "return float(raw) * 0.25 - 3.0",
          [((12,),0.0), ((32,),5.0)],
          [((13,),0.25), ((11,),-0.25), ((0,),-3.0), ((-6,),-4.5), ((1001,),247.25), ((24,),3.0)]),
    _case("time", "beacon_lit", "second",
          "Fix beacon_lit for the harbor animation. For any signed integer second relative to "
          "the scene origin return a bool for the repeating beacon flash, respecting the phase and duty interval.",
          'BEACON = "Harbor beacon flash: period 13 seconds, phase 4. Lit from second 4 inclusive to 7 exclusive in every cycle, including before origin."',
          'FOG = "Harbor animation fog pulses every 7 seconds regardless of beacon phase."',
          "phase = second % 13\nreturn phase < 3",
          "return 4 <= second % 13 <= 7",
          "return (second - 4) % 13 < 3",
          "tick = second % 13\nreturn tick in (4, 5, 6)",
          [((4,),True), ((0,),False)],
          [((3,),False), ((6,),True), ((7,),False), ((17,),True), ((-9,),True), ((-6,),False), ((31,),True)]),
    _case("state", "vent_open", "opened, humidity",
          "Fix greenhouse vent_open. Given previous bool opened and integer humidity percent, "
          "apply the vent controller's hysteresis thresholds. Return the new boolean state.",
          'VENT = "Greenhouse vent controller: open at or above 76 percent humidity, close at or below 61 percent. Between these retain the previous state."',
          'GAUGE = "Greenhouse humidity warning icon appears above 70 percent."',
          "if humidity >= 76:\n    return True\nreturn False",
          "return humidity > 76 or (opened and humidity >= 61)",
          "if humidity >= 76: return True\nif humidity <= 61: return False\nreturn opened",
          "return humidity > 61 if opened else humidity >= 76",
          [((True,69),True), ((False,80),True), ((True,40),False)],
          [((True,61),False), ((False,76),True), ((True,62),True), ((False,75),False),
           ((False,61),False), ((True,76),True), ((True,0),False)]),
    _case("priority", "ink_mask", "foil, reverse, proof",
          "Fix ink_mask. Compose the integer print mask from three boolean switches. "
          "The press manual defines which flags may coexist and which takes exclusive priority.",
          'PRESS = "Print mask for press: foil adds bit value 8, reverse adds 2. Proof takes exclusive priority, output only 1. No switches means 0."',
          'VIEW = "For preview only, the proof icon is drawn above foil and reverse layers."',
          "mask = 8 * foil + 2 * reverse\nreturn mask | int(proof)",
          "return 1 if proof else (8 if foil else 2 if reverse else 0)",
          "return 1 if proof else 8 * foil + 2 * reverse",
          "if proof: return 1\nmask = 0\nif foil: mask |= 8\nif reverse: mask |= 2\nreturn mask",
          [((True,False,True),1), ((False,True,False),2)],
          [((True,True,False),10), ((False,False,False),0), ((True,False,False),8),
           ((False,True,True),1), ((True,True,True),1), ((False,False,True),1)]),
    _case("units", "frame_offset", "frame, channels",
          "Correct frame_offset for a zero-based audio frame index and positive channel count. "
          "Return the absolute integer byte offset in a packed recorder file including the fixed header.",
          'RECORDER = "Packed recorder file: 48 header bytes. Each audio frame stores one 24-bit sample per channel, with no padding."',
          'MONITOR = "Live monitor uses four bytes per channel for unpacked audio."',
          "sample = frame * channels\nreturn 48 + sample * 4",
          "return 48 + frame * 3 * 2",
          "return 48 + 3 * channels * frame",
          "stride = (24 // 8) * channels\nreturn frame * stride + 48",
          [((1,2),54), ((0,2),48)],
          [((1,1),51), ((2,3),66), ((0,8),48), ((15,2),138), ((999,4),12036), ((5,6),138)]),
    _case("time", "staffed_minutes", "start, end",
          "Fix staffed_minutes. Return how many whole minutes of a same-day visit [start,end) "
          "overlap the staffed desk window. Inputs are ordered integer minutes since midnight.",
          'DESK = "Staffed desk window: 09:15 until 16:45 daily. The desk is unstaffed during the break from 12:00 until 12:30. All windows are half-open."',
          'LOBBY = "Visitors may stay in the lobby from 08:00 to 18:00 even when the desk is closed."',
          "return max(0, min(end,1005) - max(start,555))",
          "return max(0, min(end,1005) - max(start,555) - (30 if start <= 720 and end >= 750 else 0))",
          "return sum(max(0,min(end,b)-max(start,a)) for a,b in [(555,720),(750,1005)])",
          "return sum(1 for m in range(start,end) if 555 <= m < 720 or 750 <= m < 1005)",
          [((0,1440),420), ((550,570),15)],
          [((710,735),10), ((730,760),10), ((720,750),0), ((555,555),0),
           ((1004,1090),1), ((710,760),20), ((0,555),0), ((750,1005),255)]),
    _case("state", "tile_face", "face, moves",
          "Fix tile_face for the puzzle board. Given a starting face and a string of moves, "
          "return the final face. Apply each move in order according to the tile rules. Ignore unknown moves.",
          'TILE = "Puzzle board tile faces cycle sun, rain, snow. R advances one, L moves back one, X resets to rain. Wrap in either direction."',
          'DECK = "Deck shuffle order is snow, rain, sun. It does not change the puzzle board."',
          "faces = ['sun','rain','snow']\nreturn faces[(faces.index(face)+len(moves))%3]",
          "faces = ['sun','rain','snow']\nreturn faces[(faces.index(face)+moves.count('R')-moves.count('L'))%3]",
          "faces = ['sun','rain','snow']\ni = faces.index(face)\nfor m in moves:\n    i = 1 if m=='X' else (i+(m=='R')-(m=='L'))%3\nreturn faces[i]",
          "ring = 'sun rain snow'.split()\nfor m in moves:\n    if m=='X': face='rain'\n    elif m in 'RL': face=ring[(ring.index(face)+(1 if m=='R' else -1))%3]\nreturn face",
          [(('sun','L'),'snow'), (('snow','R'),'sun')],
          [(('sun','X'),'rain'), (('rain',''),'rain'), (('snow','L?R'),'snow'),
           (('sun','RRXL'),'sun'), (('rain','XXR'),'snow'), (('sun','LLLL'),'snow'), (('snow','X!LL'),'snow')]),
)


def screen():
    public = json.loads((ROOT / "evals/v1/development.json").read_bytes())["tasks"]
    old = json.loads((ROOT / "evals/retrieval/v1.json").read_bytes())["cases"]
    families = json.loads((ROOT / "evals/retrieval/v2/development.json").read_bytes())["families"]
    used = (set(PUBLIC) | {t["family"] for t in public} | {r["id"] for r in old + families}
            | {f["rule"] for f in families} | {"get_file_info"})
    names = {c.task.slug for c in CASES}
    if len(names) != 8 or names & used:
        raise ValueError("family collision")
    for a, b in combinations(CASES, 2):
        check_pair(a.task, b.task)
    for case in CASES:
        for previous in PUBLIC.values():
            check_pair(case.task, previous)
        for row in old + families:
            if (case.task.before in row["files"].values()
                    or case.task.issue in ([row["issue"]] if "issue" in row else row["queries"].values())):
                raise ValueError("retrieval overlap")
    return {"public_tasks_and_demos": len(PUBLIC), "v1_retrieval": len(old),
            "v2_public_families": len(families), "private_content_opened": False}
