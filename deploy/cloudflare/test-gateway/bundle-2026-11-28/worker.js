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
 if(c.iss!==AUTH_ORIGIN||c.aud!==AUT --- TRUNCATED --- 9,089 chars