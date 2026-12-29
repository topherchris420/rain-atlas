// Run against a new local test installation. No persistent customer or remote deployments.
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const os = require("node:os");
const net = require("node:net");
const crypto = require("node:crypto");
const {pathToFileURL} = require("node:url");
const {spawn, spawnSync} = require("node:child_process");
const playwright = require("playwright");

const temp = fs.mkdtempSync(path.join(os.tmpdir(), "atlas-ui-"));
const local = !process.env.ATLAS_QA_ORIGIN;
const env = Object.fromEntries(Object.entries(process.env).filter(([k]) => !k.startsWith("ATLAS_AUDIT_")));
env.ATLAS_AUDIT_HOME = path.join(temp, "installation");
const binary = process.env.ATLAS_QA_EXE || "atlas-audit";
const clientRoot = process.env.ATLAS_QA_CLIENT || path.resolve(__dirname,"..");
const engine = process.env.ATLAS_QA_BROWSER || "chromium";
const names = ["jordan","olivia","leah","cameron"];
const passwords = Object.fromEntries(names.map((name) => [
  name, local ? crypto.randomBytes(22).toString("hex") :
    fs.readFileSync(path.join(process.env.ATLAS_QA_ACCOUNTS, name), "utf8").trim(),
]));
const slug = "qa-" + crypto.randomBytes(6).toString("hex");
const pin = path.join(temp, "verification.pem");
const bytes = crypto.randomBytes(256 * 1024);
const artifact = "sha256:" + crypto.createHash("sha256").update(bytes).digest("hex");
const waitFor = (ms) => new Promise(resolve => setTimeout(resolve, ms));
let base, server;
function cli(args, code=0, token="", input="") {
  const result = spawnSync(binary,args,{encoding:"utf8",input,env:{...env,ATLAS_AUDIT_TOKEN:token},timeout:55000});
  assert.equal(result.status,code,"CLI " + args[0] + " returned " + result.status + " · " + result.stderr?.slice(-350));
  return result.stdout;
}
async function setup() {
  if (!local) {
    assert.match(process.env.ATLAS_QA_ORIGIN,/^http:\/\/127\.0\.0\.1:\d{1,5}$/);
    base = process.env.ATLAS_QA_ORIGIN;
    fs.copyFileSync(process.env.ATLAS_QA_PUBLIC_KEY,pin);
    return;
  }
  const port = await new Promise(resolve => {
    const s = net.createServer();
    s.listen(0,"127.0.0.1", () => {const port=s.address().port; s.close(()=>resolve(port));});
  });
  base = env.ATLAS_AUDIT_ORIGIN = "http://127.0.0.1:" + port;
  for (const name of names) {
    cli([...(name === "jordan" ? ["init","--example"] : ["account","add"]),
         "--username",name,"--password-file","-"],0,"",passwords[name]+"\n");
  }
  fs.writeFileSync(pin,cli(["public-key"]));
  server = spawn(binary,["serve","--port",String(port)],{env,stdio:["ignore","ignore","pipe"]});
  server.stderr.on("data", data => { if (process.env.ATLAS_QA_LOG) process.stderr.write(data); });
  for(let i=0;i<100;i++){
    try { if ((await fetch(base+"/health/ready")).ok) return; } catch {}
    if (server.exitCode !== null) break;
    await waitFor(120);
  }
  assert.fail("Server did not start.");
}
const failures = [];
const action = (p,name) => p.getByRole("button",{name,exact:true}).click();
const field = (p,name) => p.locator('[name="'+name+'"]');
const save = async (p,button,name) => {
  const file = path.join(temp,name);
  const [download] = await Promise.all([p.waitForEvent("download"), action(p,button)]);
  await download.saveAs(file);
  return file;
};
async function account(br,name,phone=false){
  const p=await br.newPage({viewport:phone ? {width:390,height:844} : {width:1366,height:920}});
  p.setDefaultTimeout(30000);
  p.on("pageerror", err => failures.push("script " + err.message));
  p.on("request", req=>{if(!req.url().startsWith(base))failures.push("external request");});
  p.on("response", res=>{if(res.status()>=500)failures.push(res.url()+" HTTP "+res.status());});
  await p.goto(base+"/login/");
  await field(p,"username").fill(name);
  await field(p,"password").fill(passwords[name]);
  await Promise.all([p.waitForURL(url=>!url.pathname.startsWith("/login")), action(p,"Sign in")]);
  return p;
}
async function health(p){
  await p.locator("h1").first().waitFor();
  assert.equal(await p.evaluate(()=>document.documentElement.scrollWidth>window.innerWidth),false,"Horizontal overflow on "+p.url());
  if(process.env.ATLAS_QA_AXE){
    await p.evaluate(fs.readFileSync(process.env.ATLAS_QA_AXE,"utf8"));
    const issues=await p.evaluate(async()=> (await axe.run()).violations.map(v=>[v.id,v.nodes[0].target]));
    if(issues.length)failures.push([p.url(),issues]);
  }
}
async function sellerOrder(br,workspace,key,month){
  const page=await br.newPage({viewport:{width:1300,height:940}});
  page.setDefaultTimeout(10000);
  page.on("request",req=>{
    if(!req.url().startsWith("file:") && !req.url().startsWith("blob:"))failures.push("order form external request");
  });
  page.on("pageerror",e=>failures.push("order form "+e.message));
  await page.goto(pathToFileURL(path.join(clientRoot,"ATLAS-Orders.html")).href);
  await health(page);
  const input=id=>page.locator("#"+id);
  await input("workspace").fill(workspace);
  await input("key").fill("sha256:"+"0".repeat(64));
  await input("pem").setInputFiles(pin);
  await page.getByText(/Public key mismatch/).waitFor();
  await action(page,"Save order JSON");
  assert.match(await input("status").innerText(),/Verify/);
  await input("key").fill(key);
  await page.getByText(/Public key matches/).waitFor();
  for(const [name,value] of Object.entries({customer:"cus_QATest",purchase:"PO-55",start:month,end:month,base:"10.045"})){
    await input(name).fill(value);
  }
  await action(page,"Save order JSON");
  assert.match(await input("status").innerText(),/USD/);
  await input("base").fill("10.45");
  assert.equal(await input("amount").innerText(),"$10.45");
  await input("mode").selectOption("live");
  await action(page,"Save order JSON");
  assert.match(await input("status").innerText(),/Confirm the live terms/);
  await input("confirm").check();
  await input("base").fill("10.00");
  assert(!await input("confirm").isChecked());
  await input("plan").selectOption("metered");
  for(const [name,value] of Object.entries({included:"2",rate:"0.08",cap:"10.45",forecast:"12"})){
    await input(name).fill(value);
  }
  await page.setViewportSize({width:390,height:844});
  await health(page);
  assert.equal(await input("amount").innerText(),"$10.45");
  assert.match(await input("cost-note").innerText(),/cap/);
  const expected={customer:"cus_QATest",purchase_order:"PO-55",workspace,key,start:month,end:month,currency:"USD"};
  const variable=await save(page,"Save order JSON","metered-order.json");
  assert.deepEqual(JSON.parse(fs.readFileSync(variable,"utf8")),{
    ...expected,schema:"atlas.audit/order/v1",monthly_cents:1000,included_units:2,unit_cents:8,monthly_cap_cents:1045,
  });
  await input("plan").selectOption("fixed");
  assert.equal(await input("mode").inputValue(),"test");
  await input("base").fill("10.45");
  const fixed=await save(page,"Save order JSON","service-order.json");
  assert.deepEqual(JSON.parse(fs.readFileSync(fixed,"utf8")),{
    ...expected,schema:"atlas.audit/service-order/v1",monthly_cents:1045,live:false,
  });
  await action(page,"Clear");
  assert.equal(await input("key").inputValue(),"");
  await page.waitForFunction(()=>document.querySelector("#amount").textContent==="—");
  assert.equal(await input("preview-customer").innerText(),"—");
  assert(await input("next").isHidden());
  await page.close();
  console.log("Offline order form checked buyer key, test mode, integer amounts and usage cap");
  return fixed;
}
async function offlineViewer(br, session, packet, summary, full) {
  const viewer=path.join(temp,"verifier.html");
  const response=await session.request.get(base+"/offline-verifier.html");
  assert.equal(response.status(),200);
  assert.match(response.headers()["content-disposition"],/attachment/);
  fs.writeFileSync(viewer,await response.body());
  if(local){
    const fromCLI=path.join(temp,"export.html");
    cli(["verifier","--out",fromCLI]);
    assert(fs.readFileSync(viewer).equals(fs.readFileSync(fromCLI)));
  }
  const page=await br.newPage({viewport:{width:390,height:844}});
  page.on("pageerror",err=>failures.push(err.message));
  page.on("request",r=>{if(!r.url().startsWith("file:"))failures.push("Verifier accessed the network");});
  await page.goto(pathToFileURL(viewer).href);
  await page.setInputFiles("#pem",pin);
  async function inspect(file,state){
    await page.setInputFiles("#evidence",file);
    assert(!await page.isVisible("#review"));
    await action(page,"Verify evidence");
    await page.waitForFunction(()=>document.querySelector("#status").textContent && !document.querySelector("#check").disabled);
    assert.equal(await page.isVisible("#review"),Boolean(state),await page.innerText("#status"));
    if(state)assert.equal(await page.innerText("#decision"),state);
    else assert.equal(await page.locator("#status.bad").count(),1);
  }
  await inspect(packet,"On hold");
  await health(page);
  await inspect(summary,"On hold");
  await inspect(full,null);
  const file=fs.readFileSync(packet);
  file[Math.floor(file.length/2)]^=1;
  await inspect({name:"changed.zip",mimeType:"application/zip",buffer:file},null);
  const modified=JSON.parse(fs.readFileSync(summary,"utf8"));
  modified.receipt.body.data.state="APPROVED";
  await inspect({name:"changed.json",mimeType:"application/json",buffer:Buffer.from(JSON.stringify(modified)+"\n")},null);
  const unknown=crypto.generateKeyPairSync("ed25519").publicKey.export({format:"pem",type:"spki"});
  await page.setInputFiles("#pem",{name:"other.pem",mimeType:"application/x-pem-file",buffer:Buffer.from(unknown)});
  await inspect(packet,null);
  await page.setInputFiles("#pem",pin);
  console.log("Offline reviewer verified original files and refused changed, private or untrusted input");
  return inspect;
}
async function intakeWorkflow(admin,root,artifactPath) {
  const sample=path.join(clientRoot,"integrations","intake");
  const key=path.join(temp,"intake.key");
  const reference=path.join(temp,"expected.csv");
  const answers=path.join(temp,"observed.csv");
  cli(["intake-key","--out",key]);
  const prepare=["prepare","--key-file",key,"--profile",path.join(sample,"profile.json")];
  const ref=[...prepare,"--kind","reference","--source",path.join(sample,"reference.csv")];
  const digest=JSON.parse(cli([...ref,"--out",reference])).sha256;
  const score=JSON.parse(cli([...prepare,"--kind","answers","--source",path.join(sample,"candidate.jsonl"),
    "--against",reference,"--out",answers])).preview;
  assert.equal(score.correct,3);
  await admin.goto(root+"suites/");
  await field(admin,"name").fill("returns-v1");
  await field(admin,"reference").setInputFiles(reference);
  await field(admin,"reference").evaluate(el=>el.form.requestSubmit());
  await admin.waitForURL(/\/suites\/[a-f0-9-]{36}\/$/);
  await admin.getByText(digest,{exact:true}).waitFor();
  await admin.getByRole("link",{name:"Check a build"}).click();
  await field(admin,"build").fill("import-test");
  await field(admin,"model").fill("candidate");
  await field(admin,"answers").setInputFiles(answers);
  await admin.locator("#hash-file").setInputFiles(artifactPath);
  await admin.waitForFunction(d=>document.querySelector("#artifact").value===d,artifact);
  await action(admin,"Run checks");
  await admin.getByText("Checks failed",{exact:true}).waitFor();
  await field(admin,"finding").selectOption("wrong_citation");
  await action(admin,"Filter");
  await admin.waitForURL("**/*finding=wrong_citation*");
  await admin.setViewportSize({width:390,height:844});
  await health(admin);
  const row=admin.locator("#cases tbody tr");
  assert.equal(await row.count(),1);
  const id=await row.locator("td code").first().textContent();
  const located=JSON.parse(cli([...ref,"--locate",id]));
  assert.equal(located.source_record,4);
  assert.equal(located.sha256,digest);
  const evidence=fs.readFileSync(await save(admin,"Full evidence","prepared.json"),"utf8");
  for(const name of ["North /", "Shipping v3", "Internal notes", "Fictional example"])assert(!evidence.includes(name));
  await admin.setViewportSize({width:1366,height:920});
  console.log("Private CSV and JSONL intake, held build, mobile findings and local source lookup OK");
}
async function run(br){
  const root=base+"/w/"+slug+"/";
  const admin=await account(br,"jordan");
  await admin.goto(base+"/w/practice/");
  await health(admin);
  const samples={};
  for(const name of ["reference.csv","corrected.csv","candidate.csv","baseline.csv","catalog.json","proposals.json"]){
    const response=await admin.request.get(base+"/w/practice/examples/"+name);
    assert.equal(response.status(),200);
    samples[name]=await response.body();
    fs.writeFileSync(path.join(temp,name),samples[name]);
  }
  await admin.goto(base+"/workspaces/");
  await field(admin,"name").fill("QA Assurance");
  await field(admin,"slug").fill(slug);
  await action(admin,"Create workspace");
  await admin.waitForURL(root);
  await health(admin);
  await admin.goto(root+"access/");
  for(const [name,role] of [["olivia","reviewer"],["leah","engineer"],["cameron","auditor"]]){
    await field(admin,"username").fill(name);
    await field(admin,"role").selectOption(role);
    await action(admin,"Update membership");
    await admin.getByText(name,{exact:true}).first().waitFor();
  }
  await field(admin,"name").fill("ci-worker");
  await field(admin,"scope").selectOption("submit");
  await action(admin,"Issue credential");
  const token=await admin.locator(".secret code").innerText();
  assert.match(token,/^ata_/);
  await admin.goto(root+"access/");
  assert.equal((await admin.content()).includes(token),false);
  await admin.goto(root+"suites/");
  await field(admin,"name").fill("support-v1");
  for (const n of ["reference","baseline"]) await field(admin,n).setInputFiles(path.join(temp,n+".csv"));
  await field(admin,"reference").evaluate(el=>el.form.requestSubmit());
  await admin.waitForURL(/\/suites\/[a-f0-9-]{36}\/$/);
  await health(admin);
  const [suiteId,suitePin]=await admin.locator("dd .pin code").allTextContents();
  assert.match(suitePin,/^sha256:/);
  console.log("Provisioning, membership, one-time credentials and immutable suite OK");

  const engineer=await account(br,"leah",true);
  await engineer.goto(root);
  await health(engineer);
  await action(engineer,"Open navigation");
  await engineer.getByRole("navigation").getByRole("link",{name:"Build reviews"}).click();
  await engineer.getByRole("link",{name:"Check a build"}).click();
  await field(engineer,"build").fill("beta");
  await field(engineer,"model").fill("pilot-v1");
  await field(engineer,"answers").setInputFiles(path.join(temp,"candidate.csv"));
  const artifactPath=path.join(temp,"release.dat");
  fs.writeFileSync(artifactPath,bytes);
  await engineer.locator("#hash-file").setInputFiles(artifactPath);
  await engineer.waitForFunction(d=>document.querySelector("#artifact").value===d,artifact);
  // Chromium may omit a multipart request body from network diagnostics. Inspect the native form.
  const files=await engineer.locator("#hash-file").evaluate(el =>
    [...new FormData(el.form)].filter(([,value])=>value instanceof File).map(([name])=>name));
  assert.deepEqual(files,["answers"],"Only the answer CSV may leave the browser");
  await action(engineer,"Run checks");
  await engineer.getByText("Checks failed",{exact:true}).waitFor();
  assert.equal(await engineer.locator("#cases").count(),0);
  const hold=engineer.url();
  await admin.goto(hold);
  await admin.locator('select[name=change]').selectOption("regression");
  await action(admin,"Filter");
  await admin.waitForURL("**/*change=regression*");
  assert.equal(await admin.locator("#cases tbody tr").count(),2);
  const findings=fs.readFileSync(await save(admin,"All findings CSV","findings.csv"),"utf8");
  assert.equal(findings.trim().split("\n").length,13);
  const bundle=await save(admin,"Full evidence","full.json");
  const verified=JSON.parse(cli(["verify",bundle,"--public-key",pin]));
  assert(verified.replayed && verified.status_at_export==="HOLD");

  const auditor=await account(br,"cameron");
  await auditor.goto(hold);
  await health(auditor);
  assert.equal(await auditor.locator("#cases").count(),0);
  const summary=await save(auditor,"Signed summary","summary.json");
  assert(!fs.readFileSync(summary,"utf8").includes("ticket-01"));
  assert(!JSON.parse(cli(["verify",summary,"--public-key",pin])).replayed);
  const packet=await save(auditor,"Review packet","review.zip");
  const report=path.join(temp,"review.html");
  assert(JSON.parse(cli(["verify",packet,"--public-key",pin,"--report",report])).report_verified);
  assert(!fs.readFileSync(report,"utf8").includes("ticket-01"));
  const inspect = await offlineViewer(br,auditor,packet,summary,bundle);
  assert.equal((await auditor.request.get(root+"access/")).status(),403);
  console.log("Phone upload, local hashing, regression filter, evidence replay and redaction OK");

  const common=["--origin",base,"--public-key",pin,"--artifact",artifactPath,"--build","release-1","--suite-pin",suitePin];
  const submit=["submit",...common,"--suite-id",suiteId,"--model","pilot-v2","--answers",path.join(temp,"corrected.csv"),"--idempotency-key","b-01"];
  const result=JSON.parse(cli(submit,3,token));
  assert.equal(JSON.parse(cli(submit,3,token)).sha256,result.sha256);
  const id=result.body.resource;
  const {AtlasAudit, artifactDigest} = await import(pathToFileURL(path.join(clientRoot,"integrations/node/index.js")).href);
  const js = new AtlasAudit({origin:base,token,publicKey:fs.readFileSync(pin,"utf8")});
  const signedArtifact=await artifactDigest(artifactPath);
  assert.equal(signedArtifact,artifact);
  const rows=samples["corrected.csv"].toString().trim().split("\n").slice(1).map(line=>{
    const [caseId,action,evidenceId]=line.split(",");
    return {caseId,action,evidenceId};
  });
  const jsInput={build:"release-1",artifact:signedArtifact,suitePin};
  const jsReceipt=await js.submit({...jsInput,suiteId,model:"pilot-v2",rows,idempotencyKey:"b-01"});
  assert.equal(jsReceipt.runId,id);
  assert.equal(jsReceipt.runPin,result.sha256);
  assert.equal(jsReceipt.status,"PENDING");
  const jsGate={...jsInput,runId:id};
  await assert.rejects(js.requireRelease(jsGate),/no active release approval/);
  const gate=["gate",...common,"--run-id",id];
  assert(!JSON.parse(cli(gate,1,token)).body.allowed);
  const reviewer=await account(br,"olivia");
  await reviewer.goto(root+"builds/"+id+"/");
  await health(reviewer);
  await field(reviewer,"ticket").fill("CHG-55");
  await field(reviewer,"reason").selectOption("accepted");
  await action(reviewer,"Approve");
  await reviewer.locator(".pill.APPROVED").first().waitFor();
  assert(JSON.parse(cli(gate,0,token)).body.allowed);
  await inspect(await save(reviewer,"Review packet","approved.zip"),"Approved");
  assert.equal((await js.requireRelease(jsGate)).artifact,artifact);
  const previousPage=reviewer.url();
  await reviewer.goto(root+"controls/");
  await reviewer.getByLabel("Incident ID").fill("INC-491");
  await action(reviewer,"Pause releases and drafts");
  await reviewer.getByText("Release pause · INC-491").waitFor();
  await health(reviewer);
  assert.equal(JSON.parse(cli(gate,1,token)).body.status,"PAUSED");
  await assert.rejects(js.requireRelease(jsGate),/no active release approval/);
  await admin.goto(root+"controls/");
  await admin.getByLabel("Change ticket",{exact:true}).fill("CHG-805");
  await action(admin,"Request removal");
  await admin.getByText("Removal requested",{exact:true}).waitFor();
  await reviewer.reload();
  await health(reviewer);
  await action(reviewer,"Confirm removal of INC-491");
  await reviewer.getByText("No active restrictions.").waitFor();
  assert.equal((await js.requireRelease(jsGate)).artifact,artifact);
  await reviewer.goto(previousPage);
  console.log("Paused approval blocked both clients until a countersigned removal");
  const untrusted = new AtlasAudit({origin:base,token,publicKey:crypto.generateKeyPairSync("ed25519").publicKey.export({format:"pem",type:"spki"})});
  await assert.rejects(untrusted.requireRelease(jsGate),/Invalid ATLAS evidence/);
  fs.appendFileSync(artifactPath,"changed");
  cli(gate,2,token);
  await assert.rejects(js.requireRelease({...jsGate,artifact:await artifactDigest(artifactPath)}),/HTTP 409/);
  fs.writeFileSync(artifactPath,bytes);
  await reviewer.locator("summary",{hasText:"Revoke approval"}).first().click();
  await field(reviewer,"ticket").fill("CHG-56");
  await action(reviewer,"Revoke approval");
  await reviewer.locator(".pill.REVOKED").first().waitFor();
  await inspect(await save(reviewer,"Signed summary","revoked.json"),"Revoked");
  assert.equal(JSON.parse(cli(gate,1,token)).body.status,"REVOKED");
  await assert.rejects(js.requireRelease(jsGate),/no active release approval/);
  console.log("Python and Node submission, retry, approval, key pin, changed artifact and revocation OK");

  await admin.goto(root+"support/");
  const catalog=JSON.parse(samples["catalog.json"]);
  catalog.workspace=slug;
  const proposals=JSON.parse(samples["proposals.json"]);
  proposals.requests.forEach(r=>{r.workspace=slug;});
  const upload=async (name,value)=>field(admin,name).setInputFiles({name:name+".json",buffer:Buffer.from(JSON.stringify(value)),mimeType:"application/json"});
  await upload("catalog",catalog);
  await action(admin,"Publish catalog");
  await upload("proposals",proposals);
  await action(admin,"Run preflight");
  await admin.waitForURL(/\/support\/[a-f0-9-]{36}\/$/);
  await reviewer.goto(admin.url());
  await health(reviewer);
  assert.equal(await field(reviewer,"selected").count(),2);
  await field(reviewer,"selected").first().check();
  await field(reviewer,"ticket").fill("CHG-57");
  await action(reviewer,"Record review");
  await reviewer.getByText("1 · CHG-57",{exact:true}).waitFor();

  await auditor.goto(root+"usage/");
  const statement=await save(auditor,"Signed statement","usage.json");
  assert.equal(JSON.parse(cli(["verify",statement,"--public-key",pin])).units,30);
  await auditor.goto(root+"events/");
  await action(auditor,"Verify history");
  await auditor.locator(".notice.success").waitFor();
  const monthly=await save(auditor,"Download report","month.html");
  const detail=fs.readFileSync(monthly,"utf8");
  const reportId=detail.match(/<dt>Report ID<\/dt><dd>([0-9a-f-]{36})<\/dd>/)[1];
  assert(!detail.includes("ticket-01") && !detail.includes("Fictional shipping template"));
  const log=await save(auditor,"Export JSONL","events.jsonl");
  await auditor.reload();
  const [workspace,head]=await auditor.locator("dd .pin code").allTextContents();
  const verifiedLog=JSON.parse(cli(["verify-history",log,"--workspace",workspace,"--head",head,"--public-key",pin]));
  assert(verifiedLog.verified_events>=15);
  const checked=path.join(temp,"reproduced.html");
  const logArgs=["verify-history",log,"--workspace",workspace,"--public-key",pin,"--report-id",reportId,"--report",checked,"--head"];
  cli([...logArgs,"sha256:"+"0".repeat(64)],2);
  assert(!fs.existsSync(checked));
  assert.equal(JSON.parse(cli([...logArgs,head])).report_id,reportId);
  assert.deepEqual(fs.readFileSync(checked),fs.readFileSync(monthly));
  console.log("Monthly report reproduced byte for byte from the signed log and independent checkpoint");
  if(local){
    const seller=path.join(temp,"seller");
    const offer=path.join(temp,"offer.json");
    const sellerKey=JSON.parse(cli(["seller-init","--directory",seller])).seller_key;
    cli(["trust-seller","--fingerprint",sellerKey],0,"",fs.readFileSync(path.join(seller,"seller-public.pem")));
    await admin.goto(root+"usage/");
    await health(admin);
    const [buyer,key]=await admin.locator("dd .pin code").allTextContents();
    assert.equal(buyer,workspace);
    const month=new Date().toISOString().slice(0,7);
    const order=await sellerOrder(br,workspace,key,month);
    cli(["offer","--order",order,"--public-key",pin,"--notice-key",path.join(seller,"seller.pem"),"--out",offer]);
    await field(admin,"offer").setInputFiles(offer);
    await action(admin,"Review offer");
    await admin.getByText("USD $10.45",{exact:true}).waitFor();
    await health(admin);
    const request=await save(admin,"Download signed request","request.json");
    assert.equal(JSON.parse(cli(["verify",request,"--public-key",pin])).period,month);
    const subtotal=JSON.parse(cli(["invoice","--request",request,"--order",order,"--public-key",pin]));
    assert.equal(subtotal.subtotal_cents,1045);
    assert.equal(subtotal.units,null);
    assert.equal(subtotal.live,false);
    console.log("Service offer, owner confirmation, private request and fixed fee verified offline");
  }
  if(local)cli(["doctor"]);
  await admin.goto(root+"access/");
  await action(admin,"Revoke");
  await admin.getByText("Revoked",{exact:true}).waitFor();
  cli(submit,2,token);
  await field(admin,"name").fill("archive-worker");
  await field(admin,"scope").selectOption("archive");
  await action(admin,"Issue credential");
  const archiveToken=await admin.locator(".secret code").innerText();
  const segment=path.join(temp,"archive");
  const trust=["--workspace",workspace,"--public-key",pin];
  const saved=JSON.parse(cli(["archive",...trust,"--origin",base,"--out",segment],0,archiveToken));
  assert.deepEqual(JSON.parse(cli(["verify-archive",...trust,segment])),saved);
  assert(saved.events>verifiedLog.verified_events);
  assert(!fs.readFileSync(path.join(segment,"events.jsonl"),"utf8").includes(archiveToken));
  const delta=JSON.parse(cli(["archive",...trust,"--origin",base,"--out",segment+"-delta",
      "--since",path.join(segment,"checkpoint.json")],0,archiveToken));
  assert.equal(delta.events,0);
  console.log("Separate archive credential, external checkpoint, signed JSONL and incremental export OK");
  await intakeWorkflow(admin,root,artifactPath);
  await action(admin,"Sign out");
  await admin.waitForURL("**/login/");
  assert.deepEqual(failures,[]);
  console.log("Support workflow, monthly metering, history, key revocation and logout OK on "+engine);
}
(async()=>{
  await setup();
  const browser=await playwright[engine].launch({headless:true});
  try {await run(browser);} finally {await browser.close();}
})().catch(err=>{console.error(err.message.split("\n").slice(0,9).join("\n"),err.stack?.split("\n").filter(s=>s.includes("browser.cjs")).slice(-2));process.exitCode=1;})
.finally(()=>{
  if(server)server.kill("SIGTERM");
  fs.rmSync(temp,{recursive:true,force:true});
});
