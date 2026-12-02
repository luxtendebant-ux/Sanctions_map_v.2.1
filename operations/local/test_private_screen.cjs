const assert=require('node:assert/strict');
const {matchEntities}=require('./private_screen.cjs');
const crypto=require('node:crypto'),sign=v=>crypto.createHmac('sha256','synthetic-test-secret').update(v).digest('hex');
const index={cols:['s','i','n','a','x','p','l'],e:[
 ['TEST','1','ООО Тестовая компания',['TEST COMPANY LLC'],['1234567890'],'P','2020-01-01'],
 ['TEST','2','Иван Иванович Тестов',[],[],'P','2020-01-01'],
 ['TEST','3','Пётр Иванович Тестов',[],[],'P','2020-01-01'],
]};
assert.equal(matchEntities([{name:'TEST COMPANY LLC',aliases:[],identifiers:[]}],index,sign).length,1);
assert.equal(matchEntities([{name:'АО Тестовая компания',aliases:[],identifiers:[]}],index,sign).length,1);
assert.equal(matchEntities([{name:'Другое название',aliases:[],identifiers:['1234567890']}],index,sign)[0].method,'identifier');
assert.equal(matchEntities([{name:'Иван Иванович Тестов',aliases:[],identifiers:[]}],index,sign).length,1);
assert.equal(matchEntities([{name:'Иван Тестов',aliases:[],identifiers:[]}],index,sign).length,0);
assert.equal(matchEntities([{name:'Наша Тестовая компания дочерняя',aliases:[],identifiers:[]}],index,sign).length,0);
const result=matchEntities([{name:'Иван Иванович Тестов',aliases:[],identifiers:[]}],index,sign);
assert.ok(!JSON.stringify(result).includes('Иван'));
console.log('PASS structured aliases and identifiers, no surname or substring match, opaque output');
