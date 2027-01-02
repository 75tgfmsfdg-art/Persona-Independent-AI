"""Tests for explicit, digest-pinned structured knowledge compression."""
import ast
import hashlib
import json
import pathlib
import re
import sys
import tempfile
import unittest

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from app import structured_compression as sc
from app import structured_record as sr

class StructuredCompressionTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.previous = sc.MANIFEST
        sc.MANIFEST = pathlib.Path(self.temp.name) / "manifest.json"
        self.obj = {
            "schema": "persona.approved-record/1", "record_id": "synthetic-1",
            "revision": "r2", "title": "Fictional Cedar", "source": "Synthetic source",
            "decision": "The confirmed quantity is 12 kg.",
            "qualifiers": ["Not 14 kg. Do not substitute units.", "Use only verified data.\nNo change authorized."],
            "facts": {"quantity": "12 kg", "code": "FICT-07"},
            "status": "approved", "display_only": list(sr.DISPLAY),
        }
        body = sr.PREFIX + json.dumps(self.obj, indent=2)
        self.note = dict(id=self.obj["record_id"], title=self.obj["title"], source=self.obj["source"], content=body, status="approved", verification_status="verified", updated_at="2030-01-01")
        self.digest = hashlib.sha256(body.encode()).hexdigest()

    def tearDown(self):
        sc.MANIFEST = self.previous
        self.temp.cleanup()

    def config(self, enabled=True, **overrides):
        obj = dict(schema="persona.structured-compression/1", enabled=enabled, revisions={self.note["id"]: self.digest})
        obj.update(overrides)
        sc.MANIFEST.write_text(json.dumps(obj), encoding="utf-8")

    def compact(self, note=None, chunk=None, body=None):
        note = self.note if note is None else note
        chunk = note["content"] if chunk is None else chunk
        body = chunk if body is None else body
        return sc.compact_note_body(note, chunk, body)

    def test_opt_in_preserves_every_fact(self):
        self.config()
        compressed = self.compact()
        self.assertLess(len(compressed), len(self.note["content"]))
        self.assertEqual(json.loads(compressed[len(sr.PREFIX):]), {k:v for k,v in self.obj.items() if k != "display_only"})

    def test_defaults_and_fallbacks(self):
        raw = self.note["content"]
        self.assertEqual(self.compact(), raw)
        for overrides in ({"enabled":False},{"revisions":{}},{"revisions":{self.note["id"]:"0"*64}},{"unknown":True}):
            cfg=dict(enabled=True);cfg.update(overrides);self.config(**cfg)
            self.assertEqual(self.compact(), raw)
        self.config()
        for field,value in (("status","draft"),("status","archived"),("verification_status","unverified"),("source","different"),("title","different"),("id","different"),("content",raw+"\nnew fact")):
            changed=dict(self.note, **{field:value})
            self.assertEqual(self.compact(changed), changed["content"])
        self.assertEqual(self.compact(chunk=raw[:-1]), raw[:-1])
        self.assertEqual(self.compact(body=raw[:100]), raw[:100])
        sc.MANIFEST.write_text('{"schema":"persona.structured-compression/1","enabled":true,"enabled":false,"revisions":{}}',encoding="utf-8")
        self.assertEqual(self.compact(),raw)

    def test_actual_retrieval_function(self):
        tree=ast.parse((ROOT/"app"/"main.py").read_text(encoding="utf-8"))
        names={"_knowledge_terms","_knowledge_content_chunks","retrieve_local_knowledge"}
        selected=[n for n in tree.body if isinstance(n,ast.FunctionDef) and n.name in names or isinstance(n,ast.Assign) and any(isinstance(t,ast.Name) and t.id=="KNOWLEDGE_STOP_WORDS" for t in n.targets)]
        ns={"re":re,"KNOWLEDGE_RETRIEVAL_LIMIT":3,"KNOWLEDGE_CONTEXT_MAX_CHARS":2400,"MAX_KNOWLEDGE_SOURCE_CHARS":180,"list_knowledge_notes":lambda **kw:[self.note],"compact_note_body":sc.compact_note_body}
        exec(compile(ast.Module(body=selected,type_ignores=[]),"<repository retrieval>","exec"),ns)
        retrieve=ns["retrieve_local_knowledge"]
        self.config(False)
        raw, rawids=retrieve("Fictional Cedar quantity")
        self.assertIn(self.note["content"],raw)
        self.config(True)
        short, ids=retrieve("Fictional Cedar quantity")
        self.assertEqual(ids,rawids)
        self.assertEqual(raw.replace(self.note["content"],self.compact()),short)
        self.assertIn("source: Synthetic source; verification: verified",short)
        self.assertLess(len(short),len(raw))
        self.config(False)
        old,_=retrieve("Fictional Cedar quantity",max_chars=100)
        self.config(True)
        new,_=retrieve("Fictional Cedar quantity",max_chars=100)
        self.assertEqual(old,new)

if __name__ == "__main__":
    unittest.main()
