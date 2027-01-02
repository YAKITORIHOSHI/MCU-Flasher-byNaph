/* Firebase rules integration checks. Start only Auth + RTDB emulators in a
 * synthetic demo project, then execute this file through emulators:exec.
 * Explicit loopback emulator hosts are required; production hosts are refused.
 * No real credential, account, project or database is accepted by this verifier.
 */
'use strict';
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
function loopback(name) {
  const host = process.env[name];
  assert.match(host || '', /^(127\.0\.0\.1|localhost):[0-9]{2,5}$/, `${name} must be an explicit loopback emulator`);
  return 'http://' + host;
}
const db = loopback('FIREBASE_DATABASE_EMULATOR_HOST');
const auth = loopback('FIREBASE_AUTH_EMULATOR_HOST');
const ns = 'demo-mcu-cloud-rules-default-rtdb';
const clone = value => JSON.parse(JSON.stringify(value));
async function account(email) {
  const r = await fetch(auth+'/identitytoolkit.googleapis.com/v1/accounts:signUp?key=fixture', {
    method: 'POST', headers: {'Content-Type':'application/json'},
    body: JSON.stringify({email,password:'fixture-password',returnSecureToken:true}),
    signal: AbortSignal.timeout(5000),
  });
  assert.equal(r.status,200,'Synthetic emulator account creation');
  return r.json();
}
async function req(method, node, value, token) {
  const r = await fetch(db+'/'+node+'.json?ns='+ns+(token && token!=='owner'?'&auth='+encodeURIComponent(token):''), {
    method, headers:{'Content-Type':'application/json', ...(token==='owner'?{'Authorization':'Bearer owner'}:{})},
    body:value===undefined?undefined:JSON.stringify(value), signal:AbortSignal.timeout(5000),
  });
  return [r.status,await r.json()];
}
// An ID opens one shared sketch: to anyone signed in who has it, as often as its owner allowed, and nothing else.
async function sharedSketches(files) {
  const people = await Promise.all(['owner','friend','third'].map((name) => account(name+'-'+Date.now()+'@example.com')));
  const [owner, friend, third] = people;
  const id = (kind) => 'mc-flshr-'+kind+'-'+Math.random().toString(36).slice(2).padEnd(8,'x').slice(0,8);
  const share = (limit) => ({owner:owner.localId, used:0, files:clone(files),
    info:{name:'Sketch', file_count:2, created_at:Date.now(), limit}});
  const at = (key, part='') => 'shared_sketches/'+key+(part?'/'+part:'');
  const claim = (key, who) => req('PATCH', at(key), {used:{'.sv':{increment:1}}, ['claims/'+who.localId]:{'.sv':'timestamp'}}, who.idToken);
  const passes = async (what, call) => { const r = await call; assert.equal(r[0],200,what+' must pass: '+JSON.stringify(r[1])); return r[1]; };
  const fails = async (what, call) => assert.notEqual((await call)[0],200,what+' must fail');

  const twice = id('sktch');
  await fails('Sharing without an account', req('PUT',at(twice),share(2)));
  await fails('Sharing in another name', req('PUT',at(twice),share(2),friend.idToken));
  await passes('Sharing with its entry in the account', req('PATCH','',{[at(twice)]:share(2),
    ['users/'+owner.localId+'/shared_ids/'+twice]:{sketch_id:'fixture',created_at:Date.now()}},owner.idToken));
  await fails('Taking over an ID', req('PUT',at(twice),{...share(0),owner:friend.localId},friend.idToken));
  await fails('Deleting another person\'s ID', req('DELETE',at(twice),undefined,friend.idToken));
  await fails('Raising the limit of another person\'s ID', req('PUT',at(twice,'info/limit'),0,friend.idToken));
  await fails('Listing the IDs', req('GET','shared_sketches',undefined,friend.idToken));
  await fails('Listing the IDs without their contents', fetch(db+'/shared_sketches.json?shallow=true&ns='+ns+'&auth='+encodeURIComponent(friend.idToken)).then((r)=>[r.status]));
  await fails('Reading a whole entry', req('GET',at(twice),undefined,friend.idToken));
  await fails('Reading who shared it', req('GET',at(twice,'owner'),undefined,friend.idToken));
  await fails('Reading who used it', req('GET',at(twice,'claims'),undefined,owner.idToken));
  await fails('Reading the sketch in the owner\'s own cloud', req('GET','users/'+owner.localId+'/cloud_sketches',undefined,friend.idToken));
  await fails('Reading the owner\'s list of IDs', req('GET','users/'+owner.localId+'/shared_ids',undefined,friend.idToken));
  await fails('Reading the name without an account', req('GET',at(twice,'info')));
  assert.equal((await passes('Reading the name', req('GET',at(twice,'info'),undefined,friend.idToken))).name,'Sketch');
  assert.equal(await passes('Looking up an ID that is not there', req('GET',at(id('sktch'),'info'),undefined,friend.idToken)),null);
  await fails('Using an ID that is not there', claim(id('sktch'),friend));
  await fails('Reading the files without using the ID', req('GET',at(twice,'files'),undefined,friend.idToken));
  await fails('A use without its count', req('PUT',at(twice,'claims/'+friend.localId),{'.sv':'timestamp'},friend.idToken));
  await fails('A count without its use', req('PUT',at(twice,'used'),1,friend.idToken));
  await fails('A use in another name', req('PATCH',at(twice),{used:1,['claims/'+third.localId]:{'.sv':'timestamp'}},friend.idToken));
  await fails('A use dated ahead', req('PATCH',at(twice),{used:1,['claims/'+friend.localId]:Date.now()+86400000},friend.idToken));
  await fails('Setting the count back', req('PATCH',at(twice),{used:-5,['claims/'+friend.localId]:{'.sv':'timestamp'}},friend.idToken));
  await passes('The first use', claim(twice,friend));
  assert.deepEqual(await passes('Reading the files after a use', req('GET',at(twice,'files'),undefined,friend.idToken)),files);
  await fails('Reading the files on another person\'s use', req('GET',at(twice,'files'),undefined,third.idToken));
  await fails('Changing the files of another person\'s ID', req('PUT',at(twice,'files'),clone(files),friend.idToken));
  const rush = await Promise.all([third,third,owner,friend].map((who)=>claim(twice,who)));
  assert.equal(rush.filter(([status])=>status===200).length,1,'Of four uses at once, only the one that is left passes');
  assert.equal(await passes('Reading the count', req('GET',at(twice,'used'),undefined,third.idToken)),2);
  await fails('A use over the limit', claim(twice,third));
  await req('PUT',at(twice,'claims/'+friend.localId),Date.now()-180000,'owner');
  await fails('Reading the files some minutes after a use', req('GET',at(twice,'files'),undefined,friend.idToken));
  await passes('More uses from the owner', req('PUT',at(twice,'info/limit'),3,owner.idToken));
  await passes('A use under the new limit', claim(twice,third));

  const forever = id('simul');
  await passes('A permanent ID', req('PUT',at(forever),share(0),owner.idToken));
  for (let use=0;use<5;use++) await passes('Every use of a permanent ID', claim(forever,use%2?friend:third));
  await passes('Reading the files of a permanent ID', req('GET',at(forever,'files'),undefined,friend.idToken));
  await fails('Reading the files of a permanent ID without an account', req('GET',at(forever,'files')));
  await passes('The owner stops sharing', req('PATCH','',{[at(forever)]:null,['users/'+owner.localId+'/shared_ids/'+forever]:null},owner.idToken));
  assert.equal(await passes('Looking up a stopped ID', req('GET',at(forever,'info'),undefined,friend.idToken)),null);
  await fails('Using a stopped ID', claim(forever,friend));

  for (const [what, key, change] of [
    ['Another ID format', 'mc-flshr-other-abcdefgh', {}], ['A short ID', 'mc-flshr-sktch-abc', {}],
    ['A negative limit', id('sktch'), {info:{...share(0).info,limit:-1}}], ['Half a use', id('sktch'), {info:{...share(0).info,limit:1.5}}],
    ['An unknown field', id('sktch'), {note:'x'}], ['An entry without files', id('sktch'), {files:null}],
    ['A file outside the sketch', id('sktch'), {files:{x:{name:'../x.ino',content:'',sha256:'a'.repeat(64)}}}],
  ]) await fails(what, req('PUT',at(key),{...share(0),...change},owner.idToken));
}
(async()=>{
  const rules = JSON.parse(fs.readFileSync(path.join(__dirname,'cloud','database.rules.json'),'utf8'));
  const compilation = await req('PUT','.settings/rules',rules,'owner');
  assert.equal(compilation[0],200,JSON.stringify(compilation[1]));
  const one=await account('one-'+Date.now()+'@example.com'), two=await account('two-'+Date.now()+'@example.com');
  const node='users/'+one.localId+'/cloud_sketches/fixture';
  const now=Date.now();
  const files={
    U2tldGNoLmlubw:{name:'Sketch.ino',content:'void setup() {}',sha256:'a'.repeat(64)},
    bWFpbi5weQ:{name:'main.py',content:'from machine import Pin',sha256:'b'.repeat(64)},
  };
  const rec={schema:1,meta:{id:'fixture',name:'Sketch',owner_uid:one.localId,revision:1,created_at:now,updated_at:now,file_count:2},versions:{r1:{revision:1,created_at:now,files}}};
  assert.notEqual((await req('PUT',node,rec))[0],200,'Anonymous writes must fail');
  assert.equal((await req('PUT',node,rec,one.idToken))[0],200,'Own source write must pass');
  const own=await req('GET',node,undefined,one.idToken);
  assert.equal(own[0],200,'Own read must pass');
  assert.equal(Array.isArray(own[1].versions),false,'Revision history must remain a map on REST read');
  assert.deepEqual(own[1].versions.r1,rec.versions.r1);
  assert.notEqual((await req('GET',node,undefined,two.idToken))[0],200,'Other-user read must fail');
  assert.notEqual((await req('PUT',node,rec,two.idToken))[0],200,'Other-user write must fail');
  const ticket='users/'+one.localId+'/tickets/legacy';
  assert.equal((await req('PUT',ticket,{title:'existing user ticket'},one.idToken))[0],200,'Existing ticket path retained');
  const next=clone(rec); next.meta.revision=2; next.meta.updated_at=Date.now(); next.versions.r2={revision:2,created_at:Date.now(),files:clone(files)};
  assert.equal((await req('PUT',node,next,one.idToken))[0],200,'Revision increment must pass');
  const bad=clone(next); bad.meta.revision=3; bad.versions.r3={revision:3,created_at:Date.now(),files:clone(files)}; bad.versions.r1.files.U2tldGNoLmlubw.content='tampered retained version';
  assert.notEqual((await req('PUT',node,bad,one.idToken))[0],200,'Retained version mutation must fail');
  const traverse=clone(next); traverse.meta.revision=3; traverse.versions.r3={revision:3,created_at:Date.now(),files:clone(files)}; traverse.versions.r3.files.U2tldGNoLmlubw.name='../escape.ino';
  assert.notEqual((await req('PUT',node,traverse,one.idToken))[0],200,'Filename traversal must fail');
  const unknown=clone(next); unknown.meta.revision=3; unknown.versions.r3={revision:3,created_at:Date.now(),files:clone(files)}; unknown.private='extra';
  assert.notEqual((await req('PUT',node,unknown,one.idToken))[0],200,'Unknown cloud field must fail');
  const editedNode='users/'+one.localId+'/cloud_sketches/edited';
  const editedRec=clone(rec); editedRec.meta.id='edited'; editedRec.meta.edited_at='today';
  assert.notEqual((await req('PUT',editedNode,editedRec,one.idToken))[0],200,'A non-numeric edit time must fail');
  editedRec.meta.edited_at=now-86400000;
  assert.equal((await req('PUT',editedNode,editedRec,one.idToken))[0],200,'The saved sources\' edit time must pass');
  assert.equal((await req('DELETE',editedNode,undefined,one.idToken))[0],200,'Own edited sketch delete must pass');
  for(let version=3;version<=22;version++){
    next.meta.revision=version; next.meta.updated_at=Date.now(); next.versions['r'+version]={revision:version,created_at:Date.now(),files:clone(files)};
    if(version>20) delete next.versions['r'+(version-20)];
    assert.equal((await req('PUT',node,next,one.idToken))[0],200,'Bounded revision history must pass');
  }
  const history=await req('GET',node,undefined,one.idToken);
  assert.equal(history[0],200);
  assert.equal(Array.isArray(history[1].versions),false);
  assert.equal(Object.keys(history[1].versions).length,20);
  assert.equal(history[1].versions.r22.revision,22);
  assert.equal(history[1].versions.r1,undefined);
  assert.equal((await req('DELETE',node,undefined,one.idToken))[0],200,'Own cloud delete must pass');
  assert.equal((await req('GET',ticket,undefined,one.idToken))[0],200,'Legacy tickets survive cloud delete');
  await sharedSketches(files);
  console.log('Cloud rules compiled; anonymous/cross-user denial, owner writes, legacy tickets, prefixed revision REST reads, 20-version retention, immutable leaves, edit times, traversal, schema and shared sketch checks passed.');
})().catch(error=>{console.error(error);process.exitCode=1;});
