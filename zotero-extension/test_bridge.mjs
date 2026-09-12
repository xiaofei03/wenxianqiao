// Isolated contract tests of the actual extension, with an in-memory Zotero API.
// Does not install the extension or access the user's Zotero profile/library.
import fs from 'node:fs';
import vm from 'node:vm';
import assert from 'node:assert/strict';

const code = fs.readFileSync(new URL('./bootstrap.js',import.meta.url),'utf8');
const items = new Map();
let imports = 0;
let nextID = 1;
const collection = {id:29,key:'TESTKEY1',isEditable:()=>true};
class Item {
    constructor(type='journalArticle') { this.itemTypeID=type; this.id=nextID++; this.key='KEY'+String(this.id).padStart(5,'0'); this.fields={}; this.tags=new Set(); this.collections=new Set(); this.attachments=[]; }
    setType(type) { this.itemTypeID=type; }
    setField(k,v) { this.fields[k]=v; }
    getField(k) { return this.fields[k] || ''; }
    setCreators(v) { this.creators=v; }
    getCreators() { return this.creators || []; }
    isEditable() { return true; }
    isRegularItem() { return !this.attachment; }
    addToCollection(id) { this.collections.add(id); }
    addTag(tag) { this.tags.add(tag); }
    removeTag(tag) { this.tags.delete(tag); }
    async saveTx() { items.set(this.id,this); }
    getAttachments() { return this.attachments; }
}
const Zotero = {
    initializationPromise:Promise.resolve(), version:'9.0.6', DataDirectory:{dir:'/isolated/library'},
    Libraries:{userLibraryID:1}, Item, Server:{Endpoints:{}},
    ItemTypes:{getID:type=>type,getName:type=>type},
    ItemFields:{isValidForType:(key,type)=>!(['volume','issue','publicationTitle'].includes(key) && type !== 'journalArticle')},
    Collections:{getByLibraryAndKeyAsync:async (library,key)=>key===collection.key ? collection : false},
    Items:{
        getByLibraryAndKeyAsync:async (library,key)=>[...items.values()].find(i=>i.key===key),
        getAsync:async ids=>Array.isArray(ids) ? ids.map(id=>items.get(id)) : items.get(ids)
    },
    Search:class { addCondition(k,op,v) { this.doi=v; } async search() { return [...items.values()].filter(i=>i.fields?.DOI?.toLowerCase().includes(this.doi)).map(i=>i.id); } },
    File:{pathToFile:path=>({path})},
    Attachments:{importFromFile:async ({parentItemID})=>{
        imports++;
        const child={id:nextID++,key:'ATTACH01',attachment:true,attachmentContentType:'application/pdf',
            isImportedAttachment:()=>true,getFilePathAsync:async()=>'/isolated/storage/paper.pdf'};
        items.set(child.id,child); items.get(parentItemID).attachments.push(child.id); return child;
    }}
};
function load() {
    const context=vm.createContext({console,Zotero,Promise});
    vm.runInContext(code,context);
    context.Zotero=Zotero;
    context.checkedFile=path=>({path});
    context.digestFile=()=> 'a'.repeat(64);
    return context;
}
const meta={doi:'10.1234/demo',title:'Bridge integration contract',authors:['Smith']};
let ctx=load();
const probe=await ctx.execute({action:'probe',collection:'TESTKEY1'});
assert.equal(probe.instance,'/isolated/library');
const first=await ctx.execute({action:'ensure',metadata:meta,collection:'TESTKEY1'});
assert.equal(items.size,1);
assert.ok(items.get(1).tags.has('文献桥：等待全文'));
assert.ok(items.get(1).collections.has(29));
const second=await ctx.execute({action:'ensure',metadata:meta,collection:'TESTKEY1'});
assert.equal(first.item_key,second.item_key);
ctx=load(); // Simulated process/extension restart, no saved connector session.
const attach={action:'attach',metadata:meta,collection:'TESTKEY1',item_key:first.item_key,path:'/isolated/paper.pdf',sha256:'a'.repeat(64)};
await ctx.execute(attach);
await ctx.execute(attach); // Lost reply/retry must not import twice.
assert.equal(imports,1);
assert.equal(items.size,2);
await ctx.execute({action:'repair',item_key:first.item_key,collection:'TESTKEY1',metadata:{...meta,volume:'15',issue:'3',page_range:'30-73',creators:[]}});
assert.equal(items.get(1).getField('pages'),'30-73');
assert.equal(items.get(1).getField('volume'),'15');
assert.equal(items.get(1).getCreators()[0].lastName,'Smith');
await ctx.execute({action:'repair',item_key:first.item_key,collection:'TESTKEY1',metadata:{...meta,volume:'99',title:'Changed title',creators:[{lastName:'Other'}]}});
assert.equal(items.get(1).getField('volume'),'15');
assert.equal(items.get(1).getField('title'),meta.title);
assert.equal(items.get(1).getCreators()[0].lastName,'Smith');
assert.equal(imports,1);
await assert.rejects(()=>ctx.execute({action:'repair',metadata:meta,collection:'TESTKEY1'}),/zotero_item_changed/);
const preprint=new Item();preprint.setField('DOI','10.48550/arxiv.1234.56789');preprint.setField('title','Preprint fixture');await preprint.saveTx();
await ctx.execute({action:'repair',item_key:preprint.key,collection:'TESTKEY1',metadata:{doi:preprint.getField('DOI'),title:'Preprint fixture',authors:['Example'],creators:[]}});
assert.equal(preprint.itemTypeID,'preprint');
assert.equal(preprint.getCreators()[0].lastName,'Example');
assert.equal(preprint.getField('archiveID'),'1234.56789');
assert.ok(!items.get(1).tags.has('文献桥：等待全文'));
await assert.rejects(()=>ctx.execute({...attach,item_key:'MISSING1'}),/zotero_item_changed/);
await assert.rejects(()=>ctx.execute({...attach,collection:'MISSING1'}),/zotero_collection_changed/);
await assert.rejects(()=>ctx.execute({...attach,metadata:{...meta,doi:'10.1234/wrong'}}),/zotero_item_changed/);
await assert.rejects(()=>ctx.execute({...attach,sha256:'b'.repeat(64)}),/zotero_attachment_conflict/);
await assert.rejects(()=>ctx.execute({action:'delete_all'}),/zotero_extension_required/);
const duplicate=new Item(); duplicate.setField('DOI',meta.doi); await duplicate.saveTx();
await assert.rejects(()=>ctx.execute({action:'ensure',metadata:meta,collection:'TESTKEY1'}),/zotero_duplicates_review/);

// Dedicated article identifier mapping, exact-match legacy migration, no PDFs.
assert.equal(probe.metadata_schema,3);
const numbered={doi:'10.1234/numbered',title:'Numbered fixture',article_number:'113160',page_range:'113160',metadata_source:'Crossref'};
const numberResult=await ctx.execute({action:'ensure',metadata:numbered,collection:'TESTKEY1'});
const numberedItem=await Zotero.Items.getByLibraryAndKeyAsync(1,numberResult.item_key);
assert.equal(numberedItem.getField('pages'),'');
assert.equal(numberedItem.getField('extra'),'Number: 113160');
assert.equal(numberedItem.getField('section'),'');
numberedItem.setField('pages','113160');
numberedItem.setField('extra','User note\nCitation Key: kept');
const migration=await ctx.execute({action:'repair',item_key:numberedItem.key,metadata:numbered,collection:'TESTKEY1'});
assert.equal(migration.locator_mapping.pages_before,'113160');
assert.equal(migration.locator_mapping.pages_after,'');
assert.equal(numberedItem.getField('extra'),'User note\nCitation Key: kept\nNumber: 113160');
await ctx.execute({action:'repair',item_key:numberedItem.key,metadata:numbered,collection:'TESTKEY1'});
assert.equal(numberedItem.getField('extra').match(/Number:/g).length,1);
numberedItem.setField('pages','30-73');
await ctx.execute({action:'repair',item_key:numberedItem.key,metadata:numbered,collection:'TESTKEY1'});
assert.equal(numberedItem.getField('pages'),'30-73');
numberedItem.setField('pages','113160');
await ctx.execute({action:'repair',item_key:numberedItem.key,metadata:{...numbered,page_range:'20-25'},collection:'TESTKEY1'});
assert.equal(numberedItem.getField('pages'),'20-25');
for (const extra of ['Number: other','number: 113160\nNumber: 113160','{:number:other}']) {
    numberedItem.setField('extra',extra);
    const snapshot=JSON.stringify(numberedItem.fields);
    await assert.rejects(()=>ctx.execute({action:'repair',item_key:numberedItem.key,metadata:numbered,collection:'TESTKEY1'}),/zotero_locator_conflict/);
    assert.equal(JSON.stringify(numberedItem.fields),snapshot);
}
numberedItem.setField('extra','');numberedItem.setField('pages','113160');
await assert.rejects(()=>ctx.execute({action:'repair',item_key:numberedItem.key,metadata:{...numbered,metadata_source:'OpenAlex'},collection:'TESTKEY1'}),/zotero_locator_conflict/);
assert.equal(numberedItem.getField('pages'),'113160');
assert.equal(numberedItem.getField('extra'),'');
const unlabelled=await ctx.execute({action:'ensure',metadata:{doi:'10.1234/large',title:'Single page',page_range:'113160'},collection:'TESTKEY1'});
const unlabelledItem=await Zotero.Items.getByLibraryAndKeyAsync(1,unlabelled.item_key);
assert.equal(unlabelledItem.getField('pages'),'113160');
assert.equal(unlabelledItem.getField('extra'),'');
assert.equal(imports,1);

// Verify startup endpoint auth, CSRF defense and shutdown unregister, without disk.
let token='c'.repeat(64);
ctx.ChromeUtils={importESModule:()=>({Zotero})};
ctx.Components={interfaces:{nsIFile:{}}};
ctx.Services={dirsvc:{get:()=>({path:'/isolated-home'})}};
ctx.PathUtils={join:(...parts)=>parts.join('/')};
ctx.IOUtils={makeDirectory:async()=>{},readUTF8:async()=>token,setPermissions:async()=>{}};
await ctx.startup({});
const endpoint=new Zotero.Server.Endpoints['/wenxianqiao/v1']();
const request={headers:{'x-wenxianqiao-token':token},data:{action:'probe',collection:'TESTKEY1'}};
assert.equal((await endpoint.init(request))[0],200);
assert.equal((await endpoint.init({...request,headers:{}}))[0],403);
assert.equal((await endpoint.init({...request,headers:{...request.headers,origin:'https://evil.example'}}))[0],403);
ctx.shutdown();
assert.equal(Zotero.Server.Endpoints['/wenxianqiao/v1'],undefined);
console.log(JSON.stringify({passed:true,checks:19,live_zotero_writes:0}));
