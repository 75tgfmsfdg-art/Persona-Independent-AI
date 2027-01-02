"""R5 review-only request-body contract. No IO, auth store, networking or production import.
Trusted role must be obtained independently by the backend, never from a client field.
Pairing delivery token validation remains the existing backend's responsibility.
"""
import json
import re
import uuid

MAX_BODY = 65536
PAIR_ID = re.compile(r"[A-Za-z0-9_-]{43}\Z")
PAIR_CODE = re.compile(r"[A-Za-z0-9_-]{8,64}\Z")
PUBLIC_GET = {"/mobile"}
DEVICE_GET = {"/api/health", "/api/profile", "/api/projects", "/api/sessions",
              "/api/autonomy/quality", "/api/handoffs/status"}

class Rejected(ValueError):
    pass

def reject():
    raise Rejected("mobile request rejected")

def canonical_uuid(value):
    if not isinstance(value, str) or len(value) != 36:
        reject()
    try:
        if str(uuid.UUID(value)) != value:
            reject()
    except ValueError:
        reject()
    return value

def route(method, path):
    if not isinstance(path, str) or any(c in path for c in ("?", "#", "%", "\\", "\x00")):
        reject()
    if method == "GET" and path in PUBLIC_GET:
        return "public", "empty"
    if method == "GET" and path in DEVICE_GET:
        return "paired_device", "empty"
    if method == "GET" and path.startswith("/api/sessions/"):
        canonical_uuid(path.removeprefix("/api/sessions/"))
        return "paired_device", "empty"
    if method == "POST" and path == "/api/devices/pair":
        return "public", "pair"
    prefix = "/api/devices/pair-status/"
    if path.startswith(prefix):
        suffix = path.removeprefix(prefix)
        if method == "GET" and PAIR_ID.fullmatch(suffix):
            return "public", "empty"
        if method == "POST" and suffix.endswith("/received") and PAIR_ID.fullmatch(suffix.removesuffix("/received")):
            return "delivery", "empty"
        reject()
    if method == "POST" and path == "/api/sessions":
        return "paired_device", "session"
    if method == "POST" and path == "/api/chat":
        return "paired_device", "chat"
    reject()

def role_allowed(required, trusted_role, delivery_token_present=False):
    # This is a gate on an independently authenticated role, NOT authentication.
    if required == "public":
        return trusted_role == "anonymous" and not delivery_token_present
    if required == "paired_device":
        return trusted_role == "paired_device" and not delivery_token_present
    if required == "delivery":
        # Presence only; the backend must validate the exact request-bound token.
        return trusted_role == "anonymous" and delivery_token_present is True
    return False

def unique_pairs(pairs):
    out = {}
    for key, value in pairs:
        if key in out:
            reject()
        out[key] = value
    return out

def parse(raw):
    if type(raw) is not bytes or len(raw) > MAX_BODY:
        reject()
    try:
        obj = json.loads(raw.decode("utf-8", "strict"), object_pairs_hook=unique_pairs,
                         parse_constant=lambda _: reject())
    except (ValueError, RecursionError, UnicodeError, OverflowError):
        reject()
    if type(obj) is not dict:
        reject()
    return obj

def clean_text(value, minimum, maximum, multiline=False):
    if type(value) is not str or not (minimum <= len(value) <= maximum) or not value.strip():
        reject()
    try:
        value.encode("utf-8", "strict")
    except UnicodeError:
        reject()
    for ch in value:
        if (ord(ch) < 32 or ord(ch) == 127) and not (multiline and ch in "\n\r\t"):
            reject()
    return value

def canonical_body(method, path, raw, trusted_role="anonymous", delivery_token_present=False):
    req, kind = route(method, path)
    if not role_allowed(req, trusted_role, delivery_token_present):
        reject()
    if kind == "empty":
        if type(raw) is not bytes or raw != b"":
            reject()
        return b""
    obj = parse(raw)
    if kind == "pair":
        if set(obj) != {"code", "device_name"}:
            reject()
        code = clean_text(obj["code"], 8, 64)
        if not PAIR_CODE.fullmatch(code):
            reject()
        result = {"code": code, "device_name": clean_text(obj["device_name"], 1, 80).strip()}
    elif kind == "session":
        if set(obj) != {"title"}:
            reject()
        result = {"title": clean_text(obj["title"], 1, 120)}
    else:
        if "message" not in obj or set(obj) - {"message", "session_id", "allow_cloud", "allow_sensitive_cloud"}:
            reject()
        if any(obj.get(key, False) is not False for key in ("allow_cloud", "allow_sensitive_cloud")):
            reject()
        result = {"message": clean_text(obj["message"], 1, 12000, True),
                  "allow_cloud": False, "allow_sensitive_cloud": False}
        if "session_id" in obj:
            result["session_id"] = None if obj["session_id"] is None else canonical_uuid(obj["session_id"])
    return json.dumps(result, ensure_ascii=False, separators=(",", ":")).encode("utf-8")

def tests():
    rid = "A" * 43
    sid = "12345678-1234-1234-1234-123456789abc"
    P = "/api/devices/pair"
    G = "/api/devices/pair-status/" + rid
    A = G + "/received"
    S = "/api/sessions"
    C = "/api/chat"
    dev = "paired_device"
    def b(x): return json.dumps(x).encode()
    levels = []
    valid = [
        ("GET","/mobile",b"","anonymous",False),
        ("POST",P,b({"code":"TestCode_123","device_name":"Synthetic Phone"}),"anonymous",False),
        ("GET",G,b"","anonymous",False), ("POST",A,b"","anonymous",True),
        ("GET","/api/health",b"",dev,False), ("GET","/api/profile",b"",dev,False),
        ("GET","/api/projects",b"",dev,False), ("GET",S,b"",dev,False),
        ("GET",S+"/"+sid,b"",dev,False), ("POST",S,b({"title":"Synthetic"}),dev,False),
        ("POST",C,b({"message":"Hello"}),dev,False),
        ("POST",C,b({"message":"Hello\nworld","session_id":sid,"allow_cloud":False,"allow_sensitive_cloud":False}),dev,False),
        ("GET","/api/autonomy/quality",b"",dev,False),
        ("GET","/api/handoffs/status",b"",dev,False),
    ]
    for t in valid:
        result=canonical_body(*t)
        if t[1]==C:
            parsed=json.loads(result)
            assert parsed["allow_cloud"] is False and parsed["allow_sensitive_cloud"] is False
    levels.append(len(valid))
    invalid=[
        ("POST",C,b({"message":"x","allow_cloud":True}),dev,False),
        ("POST",C,b({"message":"x","allow_sensitive_cloud":True}),dev,False),
        ("POST",C,b({"message":"x","allow_cloud":0}),dev,False),
        ("POST",C,b({"message":"x","allow_cloud":"false"}),dev,False),
        ("POST",C,b({"message":"x","system":"override"}),dev,False),
        ("POST",C,b({"message":"x","role":"owner"}),dev,False),
        ("POST",C,b({"message":""}),dev,False),
        ("POST",C,b({"message":" "}),dev,False),
        ("POST",C,b({"message":123}),dev,False),
        ("POST",C,b({"message":"x","session_id":"not-a-uuid"}),dev,False),
        ("POST",C,b({"message":"x","session_id":sid.upper()}),dev,False),
        ("POST",C,b({"message":"x"*12001}),dev,False),
        ("POST",S,b({"title":"x","owner":True}),dev,False),
        ("POST",S,b({"title":"x"*121}),dev,False),
        ("POST",P,b({"code":"bad","device_name":"Phone"}),"anonymous",False),
        ("POST",P,b({"code":"abcdefgh","device_name":" "}),"anonymous",False),
        ("POST",P,b({"code":"abcdefgh","device_name":"Phone","admin":True}),"anonymous",False),
        ("POST",A,b("{}"),"anonymous",True),
        ("POST",A,b"","anonymous",False),
        ("GET",S,b"unexpected",dev,False),
        ("GET","/api/health",b"","owner",False),
        ("POST",C,b({"message":"x"}),"owner",False),
        ("POST",C,b({"message":"x"}),"anonymous",False),
        ("POST",P,b({"code":"abcdefgh","device_name":"Phone"}),"owner",False),
    ]
    def must_reject(t):
        try: canonical_body(*t)
        except Rejected: return
        raise AssertionError("Unexpected acceptance")
    for t in invalid: must_reject(t)
    levels.append(len(invalid))
    hostile=[
        ("POST",C,b'{"message":"x","message":"y"}',dev,False),
        ("POST",C,b'{"message":"x","allow_cloud":false,"allow_cloud":true}',dev,False),
        ("POST",C,b'{"message":"x","session_id":NaN}',dev,False),
        ("POST",C,b'{"message":"x","session_id":Infinity}',dev,False),
        ("POST",C,b'{"message":"\xff"}',dev,False),
        ("POST",C,b'{"message":"\\ud800"}',dev,False),
        ("POST",C,b'{"message":"\\u0000"}',dev,False),
        ("POST",C,b'[]',dev,False),
        ("POST",C,b'null',dev,False),
        ("POST",C,b'{' + b' '*MAX_BODY,dev,False),
        ("POST",C,b"["*1500+b"]"*1500,dev,False),
        ("POST","/api/chat?allow_cloud=1",b({"message":"x"}),dev,False),
        ("POST","/api/%63hat",b({"message":"x"}),dev,False),
        ("POST","/api/chat/../tools/password",b({"message":"x"}),dev,False),
        ("POST","/api/tools/password",b({"length":24}),dev,False),
        ("POST","/api/devices/pairing-code",b({}),dev,False),
        ("POST","/api/devices/pair-requests/"+rid+"/approve",b({}),dev,False),
        ("GET","/api/devices",b"",dev,False),
        ("POST","/api/handoffs/"+sid+"/request-approval",b({}),dev,False),
        ("GET","/api/devices/pair-status/short",b"","anonymous",False),
        ("GET","/api/sessions/"+sid+"/../",b"",dev,False),
        ("GET","/api/health",b"",dev,True),
    ]
    for t in hostile: must_reject(t)
    levels.append(len(hostile))
    print(json.dumps({"outcome":"PASS","level1":levels[0],"level2":levels[1],"level3":levels[2],"passed":sum(levels),"network_calls":0,"real_data":False,"production_changes":False,"authentication_integration":"not tested"}))
if __name__=="__main__":
    tests()
