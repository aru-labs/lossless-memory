"""Synthetic MF2 migration and recovery checks. No live transcripts, network or model."""
import importlib
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch
import uuid

ROOT = Path(__file__).resolve().parents[1]
BOX = ROOT / 'components' / 'mf2'
MISSING = object()


def line(kind, payload):
    obj = dict(type=kind, timestamp="2026-12-24T02:00:00Z")
    if payload is not MISSING:
        obj["payload"] = payload
    return (json.dumps(obj, separators=(",", ":")) + "\n").encode()


def message(text="repeat"):
    return line("response_item", dict(type="message", role="user",
                content=[dict(type="input_text", text=text)]))


class Headers(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        sys.path.insert(0, str(BOX))
        cls.addClassCleanup(sys.path.pop, 0)
        cls.mod = importlib.import_module('mf2_run')
        assert Path(cls.mod.__file__).parent == BOX

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.base = Path(tmp.name)
        self.raw, self.records, self.intake = [self.base / part for part in ("raw", "daily", "intake")]
        for folder in (self.raw, self.records, self.intake):
            folder.mkdir()
        self.log = self.raw / (str(uuid.uuid4()) + ".jsonl")
        self.pos = self.intake / "mf2_position.json"
        self.pos.write_text('{"version":1,"files":{},"days":{}}', encoding="utf-8")
        self.src = dict(id="src", format="codex", path=str(self.raw), depth=1, user="User",
                        kinds=["event", "text"], codex_sources=["cli","vscode"])
        self.cfg = dict(version="2.0.0", timezone="UTC", max_parallel=1, max_read_mb=1,
                        user="User", agents=[dict(name="Example", eol="lf", records=str(self.records),
                        intake=str(self.intake), sources=[self.src])])

    def content(self, source="cli"):
        return line("session_meta", dict(id=self.log.stem, source=source)) + message()*2

    def history(self):
        return [json.loads(raw) for f in self.records.glob("*.jsonl")
                for raw in f.read_bytes().splitlines()]

    def entry(self):
        return json.loads(self.pos.read_bytes())["files"]["src|"+self.log.name]

    def step(self, added=0, held=0, recovery=None):
        before = {p:p.read_bytes() for p in self.raw.iterdir()}
        result, = self.mod.run_all(self.cfg, ["Example"], backup=False, recover_codex=recovery)
        self.assertEqual((result["added"], len(result["held"]), result["ok"]),
                         (added, held, not held), result)
        for f,raw in before.items():
            self.assertEqual(f.read_bytes(),raw)
        return result

    def old(self, main=False, **markers):
        st = self.log.stat()
        ent = dict(main=main, pos=0, size=st.st_size, mtime_ns=st.st_mtime_ns,
                   more=False, tail="", state={"session":None, "pending":{}}, recheck_until=0)
        ent.update(markers)
        doc = json.loads(self.pos.read_bytes())
        doc["files"]["src|"+self.log.name] = ent
        self.pos.write_text(json.dumps(doc), encoding="utf-8")

    def test_bad_header_states(self):
        for payload in ([], False, "", 0, [1], True, 3, "bad", None, {}, MISSING,
                        {"source":"cli"}, {"source":"cli","id":" "}, {"id":"x"},
                        {"id":"x","source":None},{"id":"x","source":{}},
                        {"id":"x","source":[]},{"id":"x","source":""}):
            with self.subTest(payload=payload):
                self.log.write_bytes(line("session_meta", payload)+message())
                self.step(held=1)
                self.assertEqual(self.entry()["pos"],0)
                self.assertIsNone(self.entry()["main"])
        self.log.write_bytes(line("response_item",dict(id="x",source="cli")))
        self.step(held=1)
        self.log.write_bytes(self.content())
        self.step(3)
        self.step()
        self.assertEqual([row["text"] for row in self.history() if row["type"]=="text"],["repeat"]*2)

    def test_held_file_does_not_block_other_file(self):
        self.log.write_bytes(b"{bad}\n")
        (self.raw/"good.jsonl").write_bytes(self.content("vscode"))
        result=self.step(3,1)
        self.assertEqual(result["held"][0]["file"],self.log.name)
        self.step(0,1)

    def test_partial(self):
        self.log.write_bytes(self.content()[:16])
        self.step()
        self.step()
        self.log.write_bytes(self.content())
        self.step(3)
        self.step()

    def test_same_stat_repair(self):
        content=self.content()
        first,tail=content.split(b"\n",1)
        bad=line("session_meta",None).strip().ljust(len(first))+b"\n"+tail
        self.log.write_bytes(bad)
        st=self.log.stat()
        self.step(0,1)
        self.log.write_bytes(content)
        os.utime(self.log,ns=(st.st_atime_ns,st.st_mtime_ns))
        self.step(3)
        self.step()

    def test_legacy_wait_and_explicit_recovery(self):
        self.log.write_bytes(line("session_meta",[])+message())
        self.old()
        a=self.step()
        self.assertTrue(a["notices"])
        self.assertNotIn("review_id",a["codex_review"][0])
        self.assertFalse(self.step()["notices"])
        self.log.write_bytes(self.content())
        b=self.step()
        token=b["codex_review"][0]["review_id"]
        again=self.step()
        self.assertFalse(again["notices"])
        self.assertEqual(again["codex_review"],b["codex_review"])
        self.assertEqual(self.entry()["pos"],0)
        result=self.step(3,recovery=token)
        self.assertEqual(result["codex_recovered"],"src|"+self.log.name)
        self.step()
        self.step(held=1,recovery=token)
        self.assertEqual(len(self.history()),3)

    def test_old_ambiguous(self):
        self.log.write_bytes(self.content())
        self.old(None,more=True)
        self.assertTrue(self.step()["codex_review"][0]["review_id"])
        self.assertFalse(self.entry()["main"])
        self.step()

    def test_old_checked(self):
        self.log.write_bytes(self.content())
        self.old(False,codex_header_checked=True)
        self.assertTrue(self.step()["codex_review"])
        self.step()

    def test_sources_changed(self):
        self.src["codex_sources"]=["cli"]
        self.log.write_bytes(self.content("vscode"))
        self.assertEqual(self.step()["codex_excluded"],{"vscode":1})
        self.src["codex_sources"].append("vscode")
        result=self.step()
        token=result["codex_review"][0]["review_id"]
        self.step()
        self.src["codex_sources"]=["cli"]
        self.step(held=1,recovery=token)
        self.assertFalse(self.entry()["main"])
        self.assertEqual(self.step()["codex_excluded"],{"vscode":1})

    def test_exclusions(self):
        for key in ("subagent","subAgent","sub_agent"):
            target=self.raw/(key+"-id-"+uuid.uuid4().hex+".jsonl")
            target.write_bytes(self.content({key:{"thread_spawn":{"parent_thread_id":"other"}}}))
        self.log.write_bytes(self.content("exec"))
        result=self.step()
        self.assertEqual(result["codex_excluded"],{"exec":1,"subagent":3})
        with patch.object(self.mod.F, "_codex_header", side_effect=AssertionError("unchanged")):
            self.step()

    def test_replaced_header(self):
        self.log.write_bytes(self.content())
        self.old()
        token=self.step()["codex_review"][0]["review_id"]
        st=self.log.stat()
        self.log.write_bytes(self.content().replace(self.log.stem.encode(),str(uuid.uuid4()).encode()))
        os.utime(self.log,ns=(st.st_atime_ns,st.st_mtime_ns))
        self.step(held=1,recovery=token)
        self.assertEqual(self.history(),[])

    def test_prior_generation_and_repeated_rows(self):
        old=self.raw/("0-"+self.log.name)
        old.write_bytes(self.content())
        self.step(3)
        self.log.write_bytes(self.content()+message())
        self.old()
        token=self.step()["codex_review"][0]["review_id"]
        self.step(1,recovery=token)
        self.step()
        self.assertEqual(len(self.history()),4)

    def test_checkpoint_interrupted(self):
        self.log.write_bytes(self.content())
        self.old()
        token=self.step()["codex_review"][0]["review_id"]
        fn=self.mod.P.atomic_json
        def fail(path,doc):
            if Path(path)==self.pos and doc["files"]["src|"+self.log.name]["pos"]>0:
                raise OSError("synthetic interrupted checkpoint")
            return fn(path,doc)
        with patch.object(self.mod.P,"atomic_json",fail):
            result=self.step(3,1,recovery=token)
            self.assertNotIn("codex_recovered",result)
        self.step()
        self.step(recovery=token)
        self.step()
        self.assertEqual(len(self.history()),3)

    def test_only_selected_file(self):
        other=self.raw/"second.jsonl"
        other.write_bytes(self.content("vscode"))
        self.log.write_bytes(self.content("vscode"))
        self.src["codex_sources"]=["cli"]
        self.step()
        self.src["codex_sources"].append("vscode")
        ids=self.step()["codex_review"]
        self.assertEqual(len(ids),2)
        self.step(3,recovery=ids[0]["review_id"])
        self.assertEqual(len(self.step()["codex_review"]),1)
        self.assertEqual(self.entry()["pos"]>0, ids[0]["file"]=="src|"+self.log.name)

    def test_consumed_position(self):
        self.log.write_bytes(self.content())
        self.step(3)
        old=self.entry()["pos"]
        with self.log.open("ab") as h:
            h.write(message("one more"))
        self.step(1)
        self.assertGreater(self.entry()["pos"],old)
        self.step()

    def test_large_first_line(self):
        self.log.write_bytes(line("session_meta",dict(id="a",source="cli",padding="x"*1048576)))
        self.step(0,1)
        self.cfg["max_read_mb"]=8
        self.step(1)
        self.step()


if __name__=="__main__":
    unittest.main()
