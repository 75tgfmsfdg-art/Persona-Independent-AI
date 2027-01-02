"""Opt-in, lossless factual-body compaction. No model, network, DB or globals."""
import hashlib,json
PREFIX="PERSONA_APPROVED_RECORD_V1\n"
DISPLAY=("This presentation banner repeats the title and source already shown in the knowledge label; it contains no additional factual information.",
         "The presentation layer repeats the record status and revision already present in this structured record; consult the decision and qualifiers below.")
KEYS={"schema","record_id","revision","title","source","decision","qualifiers","facts","status","display_only"}
def pairs(xs):
 out={}
 for k,v in xs:
  if k in out:raise ValueError("duplicate key")
  out[k]=v
 return out
def compact(content, *, status, verification_status, revision_digest, record_id, title, source):
 # This is not a general free-text compressor. Opt-in, exact approved revision only.
 if not isinstance(content,str) or not 0<len(content)<=4000:return content
 if status!="approved" or verification_status!="verified" or not content.startswith(PREFIX):return content
 if hashlib.sha256(content.encode("utf-8")).hexdigest()!=revision_digest:return content
 try:
  obj=json.loads(content[len(PREFIX):],object_pairs_hook=pairs,parse_constant=lambda s:(_ for _ in ()).throw(ValueError(s)))
  if not isinstance(obj,dict) or set(obj)!=KEYS:return content
  if obj["schema"]!="persona.approved-record/1" or obj["record_id"]!=record_id or obj["title"]!=title or obj["source"]!=source or obj["status"]!=status:return content
  if any(type(obj[k]) is not str or not obj[k] or len(obj[k])>600 for k in ("record_id","revision","title","source","decision","status")):return content
  if not isinstance(obj["qualifiers"],list) or not obj["qualifiers"] or any(type(x) is not str or not x or len(x)>500 for x in obj["qualifiers"]):return content
  if not isinstance(obj["facts"],dict) or not obj["facts"] or any(type(k) is not str or not k or type(v) is not str or not v or len(v)>500 for k,v in obj["facts"].items()):return content
  if obj["display_only"]!=list(DISPLAY):return content
  kept={k:v for k,v in obj.items() if k!="display_only"}
  result=PREFIX+json.dumps(kept,ensure_ascii=False,separators=(",",":"),allow_nan=False)
  # Prove preserved payload and all exact strings, including multiline and Unicode.
  if json.loads(result[len(PREFIX):],object_pairs_hook=pairs)!=kept:return content
  return result if len(result)<len(content) else content
 except (ValueError,TypeError,UnicodeError,RecursionError):return content