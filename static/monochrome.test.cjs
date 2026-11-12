const test=require('node:test');const assert=require('node:assert/strict');const fs=require('node:fs');const path=require('node:path');
for(const file of ['index.html','ai.html'])test(file+' retains real IDs and adds local theme/status controls',()=>{
 const html=fs.readFileSync(path.join(__dirname,file),'utf8');const ids=[...html.matchAll(/\bid="([^"]+)"/g)].map(m=>m[1]);assert.equal(new Set(ids).size,ids.length);
 for(const id of ['themeSwitch','themeName','roundNumber','roundTotal','roundSegments','taskLabel','mode','patrolRound','patrolRounds','map','start','pause','reset','target','steps','checked','fireCount','devices','logs','replayControls','incidents'])assert.equal(ids.filter(v=>v===id).length,1,id);
 assert.match(html,file==='ai.html'?/<title>AURORA Lite · AI 1.7B 实验版<\/title>/:/AURORA LITE/);assert.doesNotMatch(html,/data-demo|data-scene|02\s*\/\s*05/);assert.match(html,/map-viewport[^>]+tabindex="0"/);
 const routes=[...html.matchAll(/(?:src|href)="([^"#]+)"/g)].map(m=>m[1]);assert.ok(routes.every(r=>['/style.css','/app.js','/assistant.css','/assistant.js'].includes(r)));
 assert.equal(html.includes('assistantForm'),file==='ai.html');
});
