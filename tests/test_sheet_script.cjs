/* Node-only Apps Script simulation: no Google/TicketVault/network access. */
const fs = require('node:fs');
const vm = require('node:vm');
const assert = require('node:assert/strict');
const code = fs.readFileSync('google-apps-script/ArsenalLinks.gs', 'utf8');
const id = '1OXV7UCfwwcUi7pCNzxA5juUUyTGNOinbdMeHYbQAdro', gid = 649772671;
const fingerprint = 'a'.repeat(64), key = 'arsenal.row.5';
function fixture(dispatch) {
  const properties = new Map([['arsenal.editTrigger', 'edit-test'], ['arsenal.pollTrigger', 'poll-test']]);
  const cells = new Map(), rules = new Map(), formulas = new Map(), calls = [], triggers = [], alerts = [], toasts = [], logs = [];
  cells.set('1:32','Generate');cells.set('1:33','Link status');
  let written = null;
  const props = {getProperty: k=>properties.get(k)||null, setProperty:(k,v)=>properties.set(k,v), deleteProperty:k=>properties.delete(k), getProperties:()=>Object.fromEntries(properties)};
  let sheet, book;
  const range = (row,col,nr=1,nc=1)=>({
    getSheet:()=>sheet, getRow:()=>row, getColumn:()=>col, getNumRows:()=>nr, getNumColumns:()=>nc,
    getValues:()=>Array.from({length:nr},(_,i)=>Array.from({length:nc},(_,j)=>cells.get(`${row+i}:${col+j}`)??'')),
    getFormulas:()=>Array.from({length:nr},(_,i)=>Array.from({length:nc},(_,j)=>formulas.get(`${row+i}:${col+j}`)||'')),
    getDataValidations:()=>Array.from({length:nr},(_,i)=>Array.from({length:nc},(_,j)=>rules.get(`${row+i}:${col+j}`)||null)),
    getDisplayValues:()=>Array.from({length:nr},(_,i)=>[row+i===5?'demo@example.com':'']),
    getDataValidation:()=>rules.get(`${row}:${col}`)||{getCriteriaType:()=> 'CHECKBOX'},
    setValue(v){cells.set(`${row}:${col}`,v);return this;},
    clearDataValidations(){rules.delete(`${row}:${col}`);return this;},
    setDataValidation(v){rules.set(`${row}:${col}`,v);return this;}
  });
  sheet={getName:()=> 'Arsenal 26/27',getSheetId:()=>gid,getMaxRows:()=>8,getRange:range};
  book={getId:()=>id,getSheetById:()=>sheet,getActiveRange:()=>range(5,32),toast:(...args)=>toasts.push(args)};
  const menu={addItem(){return this},addToUi(){}};
  const context={
    console:{log:message=>logs.push(message)},
    SpreadsheetApp:{openById:()=>book,getActiveSpreadsheet:()=>book,DataValidationCriteria:{CHECKBOX:'CHECKBOX'},getUi:()=>({alert:t=>{alerts.push(t);throw Error('Blocking setup dialogs are forbidden');},createMenu:()=>menu}),newDataValidation:()=>({requireValueInList(values){this.values=values;return this},setAllowInvalid(){return this},build(){return {choices:this.values}}})},
    PropertiesService:{getDocumentProperties:()=>props},
    ScriptApp:{getOAuthToken:()=> 'test-oauth-not-for-storage',getProjectTriggers:()=>[],deleteTrigger:()=>{},newTrigger:function(name){return {forSpreadsheet(){return this},onEdit(){return this},onOpen(){return this},timeBased(){return this},everyMinutes(){return this},create(){const trigger={getUniqueId:()=>name+'-uid'};triggers.push(name);return trigger}}}},
    LockService:{getDocumentLock:()=>({tryLock:()=>true,releaseLock:()=>{}}),getScriptLock:()=>({tryLock:()=>true,releaseLock:()=>{}})},
    UrlFetchApp:{fetch:(url,args)=>{
      assert.equal(args.followRedirects,false);
      assert.equal(args.headers.Authorization,'Bearer test-oauth-not-for-storage');
      const payload=JSON.parse(args.payload);
      if(url.startsWith('https://sheets.googleapis.com/v4/spreadsheets/'+id+':batchUpdate')) {written=payload;return {getResponseCode:()=>200,getContentText:()=> '{}'};}
      const prefix='https://dagvsheet-production.up.railway.app/api/arsenal/sheet/';
      assert(url.startsWith(prefix),'Only the fixed Railway/Google API destinations may be called');
      const path=url.slice(prefix.length);calls.push({path,body:payload});
      const result=dispatch(path,payload);
      return {getResponseCode:()=>200,getContentText:()=>JSON.stringify(result)};
    }}
  };
  vm.createContext(context);vm.runInContext(code,context);
  return {context,properties,cells,rules,formulas,calls,triggers,alerts,toasts,logs,get written(){return written},range,book,props,
    save:item=>properties.set(key,JSON.stringify(item)),load:()=>JSON.parse(properties.get(key)||'null'),
    edit:(column,value,triggerUid='edit-test')=>context.arsenalSheetEdited({source:book,range:range(5,column),value,triggerUid})};
}
const finished={id:'job-1',state:'finished',sheetSaved:true};
{
  const f=fixture((path,body)=>{
    if(path==='prepare')return {fingerprint};
    if(path==='start'){assert.equal(body.confirmed,true);assert.equal(body.sourceRow,5);return {id:'job-1',state:'importing'};}
    if(path==='jobs/job-1/sync')return finished;
    throw Error(path);
  });
  f.edit(32,'TRUE');
  assert.deepEqual(f.calls.map(c=>c.path),['prepare','start','jobs/job-1/sync']);
  assert.equal(f.load(),null);assert.match(f.cells.get('5:33'),/Links ready/);
  assert.equal(f.cells.get('5:32'),false);
  assert(!JSON.stringify([...f.properties]).includes('test-oauth'));
  assert(f.calls.every(c=>!('credentials' in c.body)&&!('password' in c.body)));
}
{
  let recovering=false;
  const f=fixture(path=>{
    if(path==='prepare')return {fingerprint};
    if(path==='start')throw Error('Unconfirmed network result');
    if(path==='lookup'){assert(recovering);return {job:{id:'job-1'}};}
    if(path==='jobs/job-1/sync')return finished;
    throw Error(path);
  });
  f.edit(32,'TRUE');
  assert.equal(f.load().phase,'submitting');assert.equal(f.load().paused,true);
  f.context.pollArsenalLinks();assert.equal(f.calls.length,2,'Clock must not retry an uncertain POST');
  recovering=true;f.edit(32,'TRUE');
  assert.equal(f.calls.filter(c=>c.path==='start').length,1);
  assert.equal(f.load(),null);
}
{
  let chosen=false;
  const f=fixture((path,body)=>{
    assert.equal(path,'jobs/job-1/sync');
    if(!chosen)return {id:'job-1',state:'choose_member',candidates:[{member:'123456',holder:'Demo A'},{member:'654321',holder:'Demo B'}]};
    assert.deepEqual(body,{selectedMember:'654321',confirmed:true});return finished;
  });
  f.save({row:5,phase:'running',jobId:'job-1',paused:false});f.context.pollArsenalLinks();
  assert.equal(f.load().phase,'choose_member');assert.equal(f.calls.length,1);
  assert.equal(f.cells.get('5:33'),'Choose membership…');assert.equal(f.rules.get('5:33').choices.length,3);
  f.context.pollArsenalLinks();assert.equal(f.calls.length,1,'No member may be guessed');
  chosen=true;f.edit(33,'654321 — Demo B');assert.equal(f.load(),null);
}
{
  const f=fixture(()=>{throw Error('No request expected')});
  f.context.pollArsenalLinks();f.edit(32,'FALSE');f.edit(12,'TRUE');f.edit(32,'TRUE','old-duplicate-trigger');
  assert.equal(f.calls.length,0);assert.equal(f.load(),null);
}
{
  const f=fixture(path=>{assert.equal(path,'check');return {ready:true}});
  f.cells.set('1:32','Generate links');f.cells.set('1:33','');f.context.setupArsenalLinks();
  assert.equal(f.calls.length,1);assert.equal(f.triggers.length,3);assert.equal(f.alerts.length,0);
  assert.equal(f.toasts.length,1);assert.match(f.toasts[0][0],/Installed/);
  assert.match(f.logs.at(-1),/Arsenal setup complete/);
  assert(!JSON.stringify(f.logs).includes('test-oauth'));
  const valueRequests=f.written.requests.filter(r=>r.updateCells);
  assert.equal(valueRequests.length,2);
  assert(valueRequests.every(r=>r.updateCells.range.startColumnIndex===31&&r.updateCells.range.endColumnIndex<=33));
  const controls=valueRequests[1].updateCells;
  assert.equal(controls.rows[3].values[0].userEnteredValue.boolValue,false);
  assert.equal(controls.rows[3].values[0].dataValidation.condition.type,'BOOLEAN');
  assert.deepEqual(controls.rows[0].values[0],{});
  assert.equal(f.written.requests.some(r=>r.updateCells&&r.updateCells.range.startColumnIndex<31),false);
}
{
  const f=fixture(()=>({ready:true}));f.cells.set('1:33','');f.cells.set('4:33','Existing unrelated data');
  assert.throws(()=>f.context.setupArsenalLinks(),/AG contains existing/);assert.equal(f.written,null);assert.equal(f.triggers.length,0);
}
{
  const f=fixture(()=>{throw Error('No request expected')});f.cells.set('1:33','Unrelated moved column');
  f.save({row:5,phase:'queued',paused:false});
  assert.throws(()=>f.context.pollArsenalLinks(),/columns moved/);assert.equal(f.calls.length,0);
}
console.log('Apps Script: click, completion, uncertain POST recovery, family dropdown, edit filtering and installation checks passed');
