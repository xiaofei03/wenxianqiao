// Read-only compatibility test against the installed Zotero citation processor.
// All records are synthetic and rendered in memory; no Zotero library writes.
import assert from 'node:assert/strict';
import {execFileSync} from 'node:child_process';
import vm from 'node:vm';
const archive=process.argv[2] || '/Applications/Zotero.app/Contents/Resources/app/omni.ja';
const read=path=>execFileSync('/usr/bin/unzip',['-p',archive,path],{encoding:'utf8',maxBuffer:20*1024*1024});
const ctx=vm.createContext({console});
vm.runInContext(read('chrome/content/zotero/xpcom/citeproc.js'),ctx);
const utilities=read('chrome/content/zotero/xpcom/utilities/utilities_item.js');
const body=utilities.match(/extraToCSL: function \(extra\) \{([\s\S]*?)\n    \},/);
assert.ok(body,'Zotero Extra conversion is available');
const extraToCSL=vm.runInContext('(function(extra){'+body[1]+'\n})',ctx);
const locale=read('chrome/content/zotero/locale/csl/locales-en-US.xml');
const base={id:'fixture',type:'article-journal',title:'Synthetic article locator fixture',
    author:[{family:'Example',given:'Jane'}],issued:{'date-parts':[[2026]]},
    'container-title':'Fixture Journal',volume:'268'};
const results=[];
for (const style of ['apa','ieee']) {
    for (const [kind,locator] of [['number',{note:extraToCSL('Number: 113160')}],['pages',{page:'30-73'}]]) {
        const item={...base,...locator};
        const engine=new ctx.CSL.Engine({retrieveLocale:()=>locale,retrieveItem:()=>item},read('styles/'+style+'.csl'),'en-US');
        engine.setOutputFormat('text');engine.updateItems(['fixture']);
        const output=engine.makeBibliography()[1].join('').trim();
        if (kind === 'number') {
            assert.match(output,/113160/);
            assert.doesNotMatch(output,/\bpp?\.\s*113160/);
            assert.match(output,style==='apa' ? /Article 113160/ : /Art\. no\. 113160/);
        } else assert.match(output,/30[–-]73/);
        results.push({style,kind,output});
    }
}
console.log(JSON.stringify({passed:true,live_library_writes:0,results},null,2));
