import postgres from "./src/cf.js";
const AUTH_BASE="https://ep-red-cell-bgzjtadg.neonauth.c-9.eu-central-1.aws.neon.tech/neondb/auth";
const AUTH_ORIGIN=new URL(AUTH_BASE).origin;
const JWKS_URL=AUTH_BASE+"/.well-known/jwks.json";
let jwksCache=null, jwksFetchedAt=0;
const noStore={"Cache-Control":"no-store","Content-Type":"application/json; charset=utf-8"};
const json=(data,status=200)=>new Response(JSON.stringify(data),{status,headers:noStore});
const b64u=s=>Uint8Array.from(atob(s.replace(/-/g,"+").replace(/_/g,"/").padEnd(Math.ceil(s.length/4)*4,"=")),c=>c.charCodeAt(0));
const hex=b=>Array.from(new Uint8Array(b),x=>x.toString(16).padStart(2,"0")).join("");
async function getJwks(){
 if(jwksCache&&Date.now()-jwksFetchedAt<300000)return jwksCache;
 const r=await fetch(JWKS_URL,{headers:{"Accept":"application/json"},cf:{cacheTtl:300,cacheEverything:true}});
 if(!r.ok)throw new Error("jwks_unavailable");
 const j=await r.json(); if(!Array.isArray(j.keys))throw new Error("jwks_invalid");
 jwksCache=j;jwksFetchedAt=Date.now();return j;
}
async function verifyJwt(token){
 const p=token.split("."); if(p.length!==3)throw new Error("invalid_token");
 const h=JSON.parse(new TextDecoder().decode(b64u(p[0])));
 const c=JSON.parse(new TextDecoder().decode(b64u(p[1])));
 if(h.alg!=="EdDSA"||typeof h.kid!=="string")throw new Error("invalid_token_header");
 if(c.iss!==AUTH_ORIGIN||c.aud!==AUTH_ORIGIN||typeof c.sub!=="string"||!c.sub||!Number.isFinite(c.exp)||c.exp<=Math.floor(Date.now()/1000)||!Number.isFinite(c.iat))throw new Error("invalid_token_claims");
 const set=await getJwks(), jwk=set.keys.find(k=>k.kid===h.kid&&k.kty==="OKP"&&k.crv==="Ed25519");
 if(!jwk)throw new Error("signing_key_not_found");
 const key=await crypto.subtle.importKey("jwk",jwk,{name:"Ed25519"},false,["verify"]);
 const valid=await crypto.subtle.verify({name:"Ed25519"},key,b64u(p[2]),new TextEncoder().encode(p[0]+"."+p[1]));
 if(!valid)throw new Error("invalid_signature");
 return c;
}
function uuid(v){return typeof v==="string"&&/^[0-9a-f]{8}-[0-9a-f]{4}-[1-8][0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$/i.test(v);}
async function readJsonLimited(request,maxBytes){
 const reader=request.body?.getReader();
 if(!reader)throw Object.assign(new Error("request_body_missing"),{status:400});
 const chunks=[];let total=0;
 try{
  while(true){
   const {done,value}=await reader.read();
   if(done)break;
   total+=value.byteLength;
   if(total>maxBytes){await reader.cancel();throw Object.assign(new Error("payload_too_large"),{status:413});}
   chunks.push(value);
  }
 }finally{reader.releaseLock();}
 const bytes=new Uint8Array(total);let offset=0;
 for(const chunk of chunks){bytes.set(chunk,offset);offset+=chunk.byteLength;}
 try{return JSON.parse(new TextDecoder().decode(bytes));}
 catch{throw Object.assign(new Error("invalid_json"),{status:400});}
}

async function verifySupabaseMembership(env,accessToken,tenantId){
 if(typeof env.DANG_SUPABASE_URL!=="string"||typeof env.DANG_SUPABASE_PUBLISHABLE_KEY!=="string")throw new Error("supabase_auth_not_configured");
 const base=env.DANG_SUPABASE_URL.replace(/\/+$/,"");
 const parsed=new URL(base);
 if(parsed.protocol!=="https:"||parsed.username||parsed.password||parsed.search||parsed.hash)throw new Error("supabase_url_invalid");
 const headers={apikey:env.DANG_SUPABASE_PUBLISHABLE_KEY,Authorization:"Bearer "+accessToken,Accept:"application/json"};
 let authResponse;
 try{authResponse=await fetch(base+"/auth/v1/user",{headers});}catch{throw Object.assign(new Error("supabase_auth_unavailable"),{status:503});}
 if(!authResponse.ok)throw Object.assign(new Error("supabase_auth_rejected"),{status:authResponse.status===401||authResponse.status===403?401:503});
 const user=await authResponse.json();
 if(!user||!uuid(user.id))throw new Error("supabase_user_invalid");
 const membershipUrl=new URL(base+"/rest/v1/organization_members");
 membershipUrl.searchParams.set("select","role,department_id,status");
 membershipUrl.searchParams.set("organization_id","eq."+tenantId);
 membershipUrl.searchParams.set("user_id","eq."+user.id);
 membershipUrl.searchParams.set("limit","2");
 let membershipResponse;
 try{membershipResponse=await fetch(membershipUrl.toString(),{headers});}catch{throw Object.assign(new Error("supabase_membership_lookup_unavailable"),{status:503});}
 if(!membershipResponse.ok)throw Object.assign(new Error("supabase_membership_lookup_failed"),{status:membershipResponse.status===401||membershipResponse.status===403?403:503});
 const memberships=await membershipResponse.json();
 if(!Array.isArray(memberships)||memberships.length!==1)throw new Error("organization_membership_not_unique");
 const membership=memberships[0];
 const allowedRoles=["owner","admin","manager","operator","viewer"];
 if(membership.status!=="active"||!allowedRoles.includes(membership.role))throw new Error("organization_membership_inactive_or_invalid");
 if(membership.department_id!==null&&membership.department_id!==undefined&&!uuid(membership.department_id))throw new Error("organization_department_invalid");
 return {userId:user.id,role:membership.role,departmentId:membership.department_id??null,issuer:base+"/auth/v1"};
}
async function signGatewayProof(env,identity,tenantId,idempotencyKey){
 if(!env.DANG_GATEWAY_HMAC_KEY||!/^[0-9a-f]{64}$/i.test(env.DANG_GATEWAY_HMAC_KEY))throw new Error("gateway_signing_key_unconfigured");
 const keyId="dang-gateway-test-key-20261128",issuedAt=Math.floor(Date.now()/1000),expiresAt=issuedAt+120,jti=crypto.randomUUID();
 const claims={version:1,keyId,issuer:identity.issuer,userId:identity.userId,tenantId,role:identity.role,departmentId:identity.departmentId,idempotencyKey,issuedAt,expiresAt,jti};
 const key=await crypto.subtle.importKey("raw",Uint8Array.from(env.DANG_GATEWAY_HMAC_KEY.match(/.{2}/g),x=>parseInt(x,16)),{name:"HMAC",hash:"SHA-256"},false,["sign"]);
 const payload=["v1",keyId,identity.issuer,identity.userId,tenantId,identity.role,identity.departmentId??"",idempotencyKey,String(issuedAt),String(expiresAt),jti].join("|");
 const signature=hex(await crypto.subtle.sign("HMAC",key,new TextEncoder().encode(payload)));
 return {...claims,signature};
}
async function runWithIdentity(env,claims,tenantId,traceId,work){
 if(!env.DANG_GATEWAY_HMAC_KEY||!/^[0-9a-f]{64}$/i.test(env.DANG_GATEWAY_HMAC_KEY))throw new Error("gateway_signing_key_unconfigured");
 const keyId="dang-branch-test-key-20261126", iat=Math.floor(Date.now()/1000), exp=iat+120, jti=crypto.randomUUID();
 const payload=["v1",keyId,claims.iss,claims.sub,tenantId,String(iat),String(exp),jti].join("|");
 const cryptoKey=await crypto.subtle.importKey("raw",Uint8Array.from(env.DANG_GATEWAY_HMAC_KEY.match(/.{2}/g),x=>parseInt(x,16)),{name:"HMAC",hash:"SHA-256"},false,["sign"]);
 const signature=hex(await crypto.subtle.sign("HMAC",cryptoKey,new TextEncoder().encode(payload)));
 if(!env.DANG_TEST_DB?.connectionString)throw new Error("database_binding_missing");
 const sql=postgres(env.DANG_TEST_DB.connectionString,{max:1,fetch_types:false,prepare:false,connect_timeout:10,connection:{application_name:"dang-gateway-test"}});
 try{
  return await sql.begin(async tx=>{
   const accepted=await tx.unsafe("select dang.accept_gateway_context($1,$2,$3,$4::uuid,$5::bigint,$6::bigint,$7,$8) as accepted",[keyId,claims.iss,claims.sub,tenantId,iat,exp,jti,signature]);
   if(!accepted[0]?.accepted)throw new Error("gateway_context_rejected");
   return await work(tx,traceId);
  });
 }finally{await sql.end({timeout:2}).catch(()=>{});}
}
export default {async fetch(request,env){
 const url=new URL(request.url), traceId=request.headers.get("x-request-id")||crypto.randomUUID();
 if(request.method==="GET"&&url.pathname==="/health")return json({ok:true,service:"dang-gateway-test",status:"healthy"});
 if(request.method==="GET"&&url.pathname==="/ready"){
  if(!env.DANG_TEST_DB?.connectionString)return json({ok:false,status:"database_binding_missing"},503);
  let db;try{db=postgres(env.DANG_TEST_DB.connectionString,{max:1,fetch_types:false,prepare:false});const r=await db.unsafe("select 1::int as ok");return json({ok:r[0]?.ok===1,status:"database_connected"});}catch{return json({ok:false,status:"database_unavailable"},503);}finally{if(db)await db.end({timeout:1}).catch(()=>{});}
 }

 if(url.pathname==="/v1/agent/execute"){
  if(request.method!=="POST")return json({ok:false,error:"method_not_allowed",trace_id:traceId},405);
  const auth=request.headers.get("authorization")||"", tenantId=request.headers.get("x-dang-tenant-id"), idem=request.headers.get("idempotency-key");
  if(!auth.startsWith("Bearer ")||!uuid(tenantId)||typeof idem!=="string"||!/^[A-Za-z0-9:_-]{16,128}$/.test(idem))return json({ok:false,error:"invalid_request_headers",trace_id:traceId},400);
  const length=Number(request.headers.get("content-length")||0);if(length>24000)return json({ok:false,error:"payload_too_large",trace_id:traceId},413);
  let body,identity;try{body=await readJsonLimited(request,24000);if(!body||typeof body!=="object"||Array.isArray(body))throw Object.assign(new Error("invalid_json"),{status:400});identity=await verifySupabaseMembership(env,auth.slice(7),tenantId);}catch(error){const status=error?.status??401;return json({ok:false,error:status===503?"identity_provider_unavailable":status===413?"payload_too_large":"invalid_auth_membership_or_json",trace_id:traceId},status);}
  const task=String(body.request??body.message??body.task??"").trim();
  if(!task||task.length>12000)return json({ok:false,error:"invalid_request_text",trace_id:traceId},400);
  try{
   const gatewayProof=await signGatewayProof(env,identity,tenantId,idem);
   if(!env.DANG_N8N_WEBHOOK_KEY)throw new Error("n8n_gateway_secret_missing");
   const safeArray=(value,max)=>Array.isArray(value)?value.filter(x=>typeof x==="string"&&x.length<=100).slice(0,max):[];
   const envelope={
    request:task,
    requestId:idem,
    operation:typeof body.operation==="string"?body.operation.slice(0,80):null,
    requestedWorkflowIds:safeArray(body.requestedWorkflowIds,20),
    requiresKnowledge:body.requiresKnowledge===true,
    requestedTools:safeArray(body.requestedTools,20),
    payload:body.payload&&typeof body.payload==="object"&&!Array.isArray(body.payload)?body.payload:{},
    securityContext:{verified:true,tenantId,userId:identity.userId,roles:[identity.role],departmentId:identity.departmentId},
    gatewayProof,
    gatewayStatus:"VERIFIED_GATEWAY",
    traceId
   };
   const response=await fetch("https://ata66.app.n8n.cloud/webhook-test/dang-agent-core",{
    method:"POST",
    headers:{"Content-Type":"application/json","X-DANG-Gateway-Key":env.DANG_N8N_WEBHOOK_KEY,"X-DANG-Gateway-Key-Id":gatewayProof.keyId,"X-DANG-Gateway-Signature":gatewayProof.signature,"X-Request-Id":traceId},
    body:JSON.stringify(envelope)
   });
   const responseText=await response.text();
   if(!response.ok)return json({ok:false,error:"n8n_webhook_rejected",upstream_status:response.status,trace_id:traceId},502);
   let result;try{result=JSON.parse(responseText);}catch{result={response:responseText.slice(0,2000)};}
   return json({ok:true,gateway_status:"verified",n8n_status:"accepted",data:result,trace_id:traceId},200);
  }catch(error){
   return json({ok:false,error:"agent_gateway_failed",trace_id:traceId},502);
  }
 }
 
 const match=url.pathname.match(/^\/v1\/conversations(?:\/([0-9a-f-]{36})\/messages)?$/i);
 if(!match)return json({ok:false,error:"not_found",trace_id:traceId},404);
 if(request.method!=="POST")return json({ok:false,error:"method_not_allowed",trace_id:traceId},405);
 const auth=request.headers.get("authorization")||"", tenantId=request.headers.get("x-dang-tenant-id"), idem=request.headers.get("idempotency-key");
 if(!auth.startsWith("Bearer ")||!uuid(tenantId)||!idem||idem.length<16||idem.length>128)return json({ok:false,error:"invalid_request_headers",trace_id:traceId},400);
 const length=Number(request.headers.get("content-length")||0);if(length>24000)return json({ok:false,error:"payload_too_large",trace_id:traceId},413);
 let body,claims;try{body=await request.json();if(!body||typeof body!=="object"||Array.isArray(body))throw 0;claims=await verifyJwt(auth.slice(7));}catch{return json({ok:false,error:"invalid_auth_or_json",trace_id:traceId},401);}
 try{
  const result=await runWithIdentity(env,claims,tenantId,traceId,async(tx,trace)=>{
   if(match[1]){
    if(typeof body.body!=="string"||body.body.trim().length===0||body.body.length>20000)return {bad:true};
    const rows=await tx.unsafe("select dang.append_message($1::uuid,$2,'user',$3,$4) as result",[match[1],body.body,idem,trace]);
    return rows[0].result;
   }
   const title=body.title===undefined?null:body.title, department=body.department_id??null;
   if(title!==null&&(typeof title!=="string"||title.trim().length===0||title.length>200))return {bad:true};
   if(department!==null&&!uuid(department))return {bad:true};
   const rows=await tx.unsafe("select dang.create_conversation($1,$2::uuid,$3,$4) as result",[title,department,idem,trace]);
   return rows[0].result;
  });
  if(result?.bad)return json({ok:false,error:"invalid_payload",trace_id:traceId},400);
  return json({ok:true,data:result,trace_id:traceId},200);
 }catch(error){
  const message=error instanceof Error?error.message:"request_failed";
  const denied=/42501|permission|context|membership|replay|tenant|not found|closed/i.test(message);
  return json({ok:false,error:denied?"forbidden_or_context_rejected":"request_failed",trace_id:traceId},denied?403:400);
 }
}};