"""Opt-in body-only compression; no network, subprocess, DB writes or model calls."""
import hashlib,json,os,re
from pathlib import Path
from app.structured_record import compact,pairs
MANIFEST=Path(__file__).with_name("structured_compression_allowlist.json")
def compact_note_body(note, chunk, body):
    # Complete untruncated note only. No changes to ranking, labels, IDs, or budget.
    try:
        if not isinstance(note,dict) or body!=chunk or chunk!=note.get("content"):
            return body
        if note.get("status")!="approved" or note.get("verification_status")!="verified":
            return body
        if len(body)>1000 or not body.startswith("PERSONA_APPROVED_RECORD_V1\n"):
            return body
        for loc in (MANIFEST.parent, MANIFEST):
            st=os.lstat(loc)
            if getattr(st,"st_file_attributes",0)&0x400 or loc.is_symlink():
                return body
        if MANIFEST.stat().st_size>16384:return body
        with MANIFEST.open("rb") as f: raw=f.read(16385)
        if len(raw)>16384:return body
        cfg=json.loads(raw,object_pairs_hook=pairs)
        if not isinstance(cfg,dict) or set(cfg)!={"schema","enabled","revisions"} or cfg["schema"]!="persona.structured-compression/1" or cfg["enabled"] is not True:
            return body
        revisions=cfg["revisions"]
        if not isinstance(revisions,dict) or len(revisions)>100:return body
        if any(type(k) is not str or type(v) is not str or re.fullmatch(r"[0-9a-f]{64}",v) is None for k,v in revisions.items()):
            return body
        revision=revisions.get(note["id"])
        if revision!=hashlib.sha256(body.encode("utf-8")).hexdigest():return body
        result=compact(body,status=note["status"],verification_status=note["verification_status"],revision_digest=revision,record_id=note["id"],title=note["title"],source=note["source"])
        return result if isinstance(result,str) and 0<len(result)<len(body) else body
    except (OSError,ValueError,TypeError,KeyError,UnicodeError,RecursionError):
        return body