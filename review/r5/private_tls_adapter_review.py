"""Synthetic-only direct ASGI mobile adapter with actual backend role checks.
No network listener, no production configuration, no live records.
"""
import asyncio
import hashlib
from pathlib import Path
from review_body_contract import canonical_body, route, Rejected, MAX_BODY
MAX_OUT=4*1024*1024
HOST=b"UNCONFIGURED"
ORIGIN=b"UNCONFIGURED"
OWNER_LOGIN=None
CSP=(b"default-src 'none'; script-src 'sha256-"+__import__("base64").b64encode(hashlib.sha256((Path(__file__).parent/"mobile_review.js").read_bytes()).digest())+
     b"'; style-src 'unsafe-inline'; connect-src 'self'; base-uri 'none'; form-action 'none'; object-src 'none'; frame-ancestors 'none'")
def create_adapter(backend, authenticate, matches_owner):
    stats={"forwarded":0,"rejected":0}
    async def fail(send,status):
        stats["rejected"]+=1
        await send({"type":"http.response.start","status":status,"headers":[(b"content-type",b"application/json"),(b"cache-control",b"no-store"),(b"x-content-type-options",b"nosniff")]})
        await send({"type":"http.response.body","body":b'{"error":"mobile request rejected"}'})
    async def app(scope,receive,send):
        if scope.get("type")!="http" or scope.get("client",("",0))[0]!="127.0.0.1": return await fail(send,400)
        method=scope.get("method")
        path=scope.get("path")
        try:
            if not isinstance(path,str) or scope.get("raw_path")!=path.encode("ascii") or scope.get("query_string",b"")!=b"":
                return await fail(send,400)
            required,_=route(method,path)
            heads={}
            for k,v in scope.get("headers",[]):
                k=k.lower()
                if k in (b"host",b"origin",b"authorization",b"content-type",b"content-length",b"x-forwarded-for",b"x-forwarded-proto",b"x-forwarded-host",b"tailscale-user-login"):
                    if k in heads:return await fail(send,400)
                    if b"\r" in v or b"\n" in v:return await fail(send,400)
                    heads[k]=v
                elif k in (b"cookie",b"forwarded",b"x-real-ip",b"transfer-encoding"):
                    return await fail(send,400)
            if heads.get(b"host")!=HOST or heads.get(b"x-forwarded-proto")!=b"https" or heads.get(b"x-forwarded-host")!=HOST or not heads.get(b"x-forwarded-for"):
                return await fail(send,400)
            # Serve replaces its identity header; this is an additional scope guard only.
            # Backend pairing authentication remains independent; never use forwarded IP for privileges.
            if OWNER_LOGIN is None or heads.get(b"tailscale-user-login")!=OWNER_LOGIN:return await fail(send,403)
            if heads.get(b"origin") not in (None,ORIGIN) or (method=="POST" and heads.get(b"origin")!=ORIGIN):
                return await fail(send,403)
            auth=heads.get(b"authorization")
            authtext=None
            if auth is not None:
                authtext=auth.decode("ascii")
                if not authtext.startswith("Bearer ") or len(authtext)>200:return await fail(send,401)
            role="anonymous"
            delivery=False
            if required=="paired_device":
                if authtext is None or matches_owner(authtext) or not authenticate(authtext[7:]):
                    return await fail(send,401)
                role="paired_device"
            elif required=="delivery":
                if authtext is None or matches_owner(authtext):return await fail(send,401)
                delivery=True
            elif authtext is not None:
                return await fail(send,401)
            chunks=[]; size=0
            while True:
                m=await asyncio.wait_for(receive(),timeout=2)
                if m.get("type")!="http.request":return await fail(send,400)
                data=m.get("body",b"")
                if type(data) is not bytes:return await fail(send,400)
                size+=len(data)
                if size>MAX_BODY:return await fail(send,413)
                chunks.append(data)
                if not m.get("more_body",False):break
            declared=heads.get(b"content-length")
            if declared is not None and (not declared.isdigit() or int(declared)!=size):
                return await fail(send,400)
            raw=b"".join(chunks)
            if raw and heads.get(b"content-type") not in (b"application/json",b"application/json; charset=utf-8"):
                return await fail(send,415)
            body=canonical_body(method,path,raw,role,delivery)
        except (Rejected,UnicodeError,ValueError,asyncio.TimeoutError):
            return await fail(send,400)
        final_headers=[(b"host",HOST)]
        if auth is not None: final_headers.append((b"authorization",auth))
        if body: final_headers.extend([(b"content-type",b"application/json"),(b"content-length",str(len(body)).encode("ascii"))])
        fresh=dict(scope,headers=final_headers,client=("127.0.0.1",12345),server=("127.0.0.1",65001),scheme="https")
        sent_req=False; start=None; pieces=[]; outlen=0
        async def upstream_receive():
            nonlocal sent_req
            if sent_req:return {"type":"http.disconnect"}
            sent_req=True;return {"type":"http.request","body":body,"more_body":False}
        async def upstream_send(msg):
            nonlocal start,outlen
            if msg["type"]=="http.response.start":
                if start is not None:raise RuntimeError("unexpected start")
                start=msg
            elif msg["type"]=="http.response.body":
                if start is None:raise RuntimeError("missing start")
                p=msg.get("body",b"");outlen+=len(p)
                if outlen>MAX_OUT:raise RuntimeError("oversize response")
                pieces.append(p)
            else:raise RuntimeError("unexpected response")
        try:
            stats["forwarded"]+=1
            await asyncio.wait_for(backend(fresh,upstream_receive,upstream_send),timeout=60)
            if not start or 300<=start["status"]<400: raise RuntimeError("bad status")
            types=[v for k,v in start.get("headers",[]) if k.lower()==b"content-type"]
            if len(types)!=1 or any(k.lower() in (b"set-cookie",b"location",b"authorization") for k,v in start.get("headers",[])):
                raise RuntimeError("bad header")
            expected=b"text/html" if path=="/mobile" and start["status"]==200 else b"application/json"
            if not types[0].lower().startswith(expected):raise RuntimeError("bad media")
            response_headers=[(b"content-type",types[0]),(b"cache-control",b"no-store"),(b"referrer-policy",b"no-referrer"),(b"x-content-type-options",b"nosniff")]
            if expected==b"text/html":response_headers.append((b"content-security-policy",CSP))
            await send({"type":"http.response.start","status":start["status"],"headers":response_headers})
            await send({"type":"http.response.body","body":b"".join(pieces)})
        except (RuntimeError,asyncio.TimeoutError):
            return await fail(send,502)
    return app,stats
