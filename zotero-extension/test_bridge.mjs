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
    constructor() { this.id=nextID++; this.key='KEY'+String(this.id).padStart(5,'0'); this.fields={}; this.tags=new Set(); this.collections=new Set(); this.attachments=[]; }
    setField(k,v) { this.fields[k]=v; }
    getField(k) { return this.fields[k] || ''; }
    setCreators(v) { this.creators=v; }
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
assert.ok(!items.get(1).tags.has('文献桥：等待全文'));
await assert.rejects(()=>ctx.execute({...attach,item_key:'MISSING1'}),/zotero_item_changed/);
await assert.rejects(()=>ctx.execute({...attach,collection:'MISSING1'}),/zotero_collection_changed/);
await assert.rejects(()=>ctx.execute({...attach,metadata:{...meta,doi:'10.1234/wrong'}}),/zotero_item_changed/);
await assert.rejects(()=>ctx.execute({...attach,sha256:'b'.repeat(64)}),/zotero_attachment_conflict/);
await assert.rejects(()=>ctx.execute({action:'delete_all'}),/zotero_extension_required/);
const duplicate=new Item(); duplicate.setField('DOI',meta.doi); await duplicate.saveTx();
await assert.rejects(()=>ctx.execute({action:'ensure',metadata:meta,collection:'TESTKEY1'}),/zotero_duplicates_review/);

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
