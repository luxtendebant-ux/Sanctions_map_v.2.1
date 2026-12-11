// Run with Playwright installed. Optional local keys are read only from CM_KEY_DIR.
const assert = require('node:assert/strict');
const fs = require('node:fs/promises');
const http = require('node:http');
const path = require('node:path');
const { chromium } = require('playwright');

const documentPath = path.resolve(process.argv[2] || path.join(__dirname, '..', 'index.html'));
const keyDir = process.env.CM_KEY_DIR;
const channel = process.env.CM_BROWSER_CHANNEL;
const screenshotDir = process.env.CM_SCREENSHOT_DIR;
const wrongPassword = 'smoke-test-invalid-input';

async function run() {
  const html = await fs.readFile(documentPath);
  const server = http.createServer(async (req, res) => {
    const pathname = new URL(req.url, 'http://localhost').pathname;
    if (['/', '/index.html'].includes(pathname)) {
      res.writeHead(200, {'Content-Type': 'text/html; charset=utf-8'}).end(html);
    } else if (pathname === '/favicon.ico') {
      res.writeHead(204).end();
    } else if (/^\/(?:assets\/[\w.\/-]+\.(?:webp|jpg|png|css|js)|(?:screen-index|status|map-data-open)\.json)$/.test(pathname) && !pathname.includes('..')) {
      try {
        const file = await fs.readFile(path.join(path.dirname(documentPath), pathname));
        const type = {webp:'image/webp',jpg:'image/jpeg',png:'image/png',css:'text/css',js:'text/javascript',json:'application/json'}[path.extname(pathname).slice(1)];
        res.writeHead(200, {'Content-Type':type}).end(file);
      } catch { res.writeHead(404).end(); }
    } else { res.writeHead(404).end(); }
  });
  await new Promise((ok, fail) => server.once('error', fail).listen(0,'127.0.0.1',ok));
  const origin = 'http://127.0.0.1:' + server.address().port;
  let browser;
  try {
    browser = await chromium.launch(channel ? {channel} : {});
    const context = await browser.newContext({viewport:{width:1440,height:960}, serviceWorkers:'block'});
    await context.route('**/*', route => {
      const u = new URL(route.request().url());
      return u.origin === origin || ['blob:', 'data:'].includes(u.protocol) ? route.continue() : route.abort();
    });
    const page = await context.newPage();
    const errors = [];
    page.on('pageerror', error => errors.push(error.name));
    page.setDefaultTimeout(12000);
    const loc = selector => page.locator(selector);
    const visible = selector => loc(selector).first().waitFor({state:'visible'});
    async function shot(name) {
      if (!screenshotDir) return;
      await fs.mkdir(screenshotDir,{recursive:true});
      // Preserve private layout for QA, never persist decrypted text or input values.
      const privacyStyle = await page.addStyleTag({content:`
        #viewRestricted, #viewRestricted *, #wsApp, #wsApp *, #evApp, #evApp * {
          color: transparent !important; -webkit-text-fill-color: transparent !important;
          text-shadow: none !important; background-image: none !important;
          transition: none !important; animation: none !important;
        }
        #viewRestricted *::before, #viewRestricted *::after,
        #wsApp *::before, #wsApp *::after, #evApp *::before, #evApp *::after {
          color: transparent !important; -webkit-text-fill-color: transparent !important;
        }`});
      await page.evaluate(() => {
        window.__cm21ShotStyles=[...document.querySelectorAll('#viewRestricted *, #wsApp *, #evApp *')].map(el=>[el,el.getAttribute('style')]);
        for(const [el] of window.__cm21ShotStyles){
          for(const [property,value] of [['transition','none'],['animation','none'],['color','transparent'],['-webkit-text-fill-color','transparent'],['text-shadow','none'],['background-image','none']]) el.style.setProperty(property,value,'important');
        }
      });
      try {
        const unsafePrivateStyles = await page.evaluate(() =>
          [...document.querySelectorAll('#viewRestricted *, #wsApp *, #evApp *')].flatMap(el => {
            if(!el.getClientRects().length) return [];
            if (![...el.childNodes].some(n => n.nodeType === Node.TEXT_NODE && n.textContent.trim())) return [];
            const style=getComputedStyle(el);
            return style.color==='rgba(0, 0, 0, 0)' && style.webkitTextFillColor==='rgba(0, 0, 0, 0)' ? [] : [{tag:el.tagName,color:style.color,fill:style.webkitTextFillColor}];
          }).slice(0,4));
        assert.deepEqual(unsafePrivateStyles,[],'private screenshot text must be hidden before capture: '+JSON.stringify(unsafePrivateStyles));
        await page.screenshot({timeout:60000,path:path.join(screenshotDir,name+'.png'),mask:[
          page.locator('input[type="password"]:visible'),
          page.locator('#viewRestricted input:visible, #viewRestricted textarea:visible, #viewRestricted img:visible, #viewRestricted canvas:visible, #viewRestricted svg:visible'),
          page.locator('#wsApp input:visible, #wsApp textarea:visible, #wsApp img:visible, #wsApp canvas:visible, #wsApp svg:visible'),
          page.locator('#evApp input:visible, #evApp textarea:visible, #evApp img:visible, #evApp canvas:visible, #evApp svg:visible')
        ]});
      } finally {
        await page.evaluate(() => {
          for(const [el,style] of window.__cm21ShotStyles || []){if(style===null)el.removeAttribute('style');else el.setAttribute('style',style);}
          delete window.__cm21ShotStyles;
        });
        await privacyStyle.evaluate(el=>el.remove());
      }
    }
    async function tab(name) {
      await page.waitForTimeout(60);
      const button = loc('.tabbtn[data-view="' + name + '"]');
      if (!(await button.isVisible())) {
        const menuOpen = await loc('#viewTabs').evaluate(el => el.classList.contains('open'));
        if (!menuOpen) await loc('#tabMenuBtn').click();
        await button.waitFor({state:'visible'});
      }
      await button.click({force:true});
    }
    await page.goto(origin);
    const cards = loc('#sectionsContainer .card[data-sec]');
    await cards.first().waitFor();
    assert.equal(await loc('#officerConclusionText').textContent(),await page.evaluate(()=>OFFICER_CONCLUSION.text));
    await shot('desktop-map');
    const total = await cards.count();
    await loc('#searchInput').fill('zzzzzz-test-no-results');
    assert.equal(await cards.count(), 0);
    await loc('#btnSearchClear').click();
    assert.equal(await cards.count(), total);
    await loc('#filterToggle').click();
    await loc('#jurChips button').first().click();
    assert.ok((await cards.count()) > 0 && (await cards.count()) < total);
    await loc('#clearFilters').click();
    assert.equal(await cards.count(), total);
    await cards.first().locator('h4, h3').first().click();
    await visible('#modalTitle');
    assert.ok((await loc('#modalSource a').count()) > 0);
    await loc('#modalClose').click();
    for (const [name, selector] of [['guide','#viewGuide'],['export','#viewExport'],['ru','#viewRu'],['justice','#viewJustice'],['fatca','#viewFatca'],['workplace','#wsLock'],['events','#evLock']]) {
      await tab(name); await visible(selector);
      await shot('desktop-'+name);
    }
    await tab('justice');
    const justiceCards = loc('#justiceContainer .card[data-justicesec]');
    assert.ok(await justiceCards.count() >= 15, 'bringing-to-justice cards are missing');
    await loc('#justiceSearchInput').fill('Суворов');
    assert.equal(await justiceCards.count(), 1);
    await justiceCards.first().click(); await visible('#modalTitle');
    assert.ok((await loc('#modalSource a').count()) > 0); await loc('#modalClose').click();
    await loc('#btnJusticeSearchClear').click();
    await tab('fatca');
    const fatcaUpdateCard = loc('#fatcaCardsContainer .card[data-fatcasec]');
    const fatcaTitles = await page.evaluate(() => FATCA_CARDS.flatMap(section => section.items.map(card => card.title)));
    assert.ok(fatcaTitles.length > 0, 'FATCA update data is missing');
    assert.equal(await fatcaUpdateCard.count(), fatcaTitles.length, 'all FATCA updates must be rendered');
    for (let i = 0; i < fatcaTitles.length; i++) {
      await fatcaUpdateCard.nth(i).click(); await visible('#modalTitle');
      assert.equal((await loc('#modalTitle').textContent()).trim(), fatcaTitles[i]);
      assert.ok((await loc('#modalSource a').count()) > 0, 'FATCA update source is missing');
      await loc('#modalClose').click();
    }
    await tab('map');
    const badChangeLinks = await page.evaluate(() => [...document.querySelectorAll('#changelogList button.lnk,#changelogRest button.lnk')].filter(b => !openCardByRef(b.dataset.refGroup,b.dataset.refSec,b.dataset.refTitle)).map(b => `${b.dataset.refGroup}/${b.dataset.refSec}/${b.dataset.refTitle}`));
    assert.deepEqual(badChangeLinks, [], 'changelog contains a link to a missing card');
    await loc('#modalClose').click();
    console.log('PASS open tabs, search, filters, card and source (' + total + ' initial cards)');

    async function gate(input, button, error, keyFile, success) {
      await loc(input).fill(wrongPassword);
      await loc(button).click();
      await visible(error);
      assert.match(await loc(error).innerText(), /неверн/i);
      if (keyDir) {
        const password = (await fs.readFile(path.join(keyDir, keyFile),'utf8')).trim();
        // No tracing, console logging of input, or network beyond the local test server.
        await loc(input).fill(password);
        await loc(button).click();
        await visible(success);
      }
    }
    await tab('events');
    await gate('#evPassInput','#evPassSubmit','#evPassError','cm-events-key.txt','#evApp');
    if(keyDir){
      assert.equal(await loc('#viewEvents .ev-root').evaluate(el=>Math.round(el.getBoundingClientRect().width)),1320,'events panel must share the main text width');
      await shot('desktop-events-unlocked');
    }
    if (keyDir) {
      for(let i=0; i<8; i++) await loc('#evApp .ev-nav button').nth(i).click();
      await page.getByRole('button',{name:'Администратор',exact:true}).click();
      await gate('#evAdm1','.ev-modal .ev-btn:not(.ghost)','.ev-modal .err','cm-events-key-admin.txt','.ev-admin');
      await page.getByRole('button',{name:'Закрыть раздел',exact:true}).click();
      await visible('#evLock');
    }
    await tab('workplace');
    await gate('#wsPassInput','#wsPassSubmit','#wsPassError','cm-key.txt','#wsApp');
    if(keyDir){
      assert.equal(await loc('#viewWorkplace .ws-root').evaluate(el=>Math.round(el.getBoundingClientRect().width)),1320,'workplace must share the main text width');
      await shot('desktop-workplace-unlocked');
    }
    if (keyDir) {

      // Provider tests use synthetic credentials only, never the operator's Qwen key.
      await loc('#wsNav button[data-t="ai"]').click();
      await loc('#wsBase-qwen').fill('https://workplace-test.invalid/v1');
      await loc('#wsModel-qwen').fill('synthetic-qwen');
      await loc('#wsKey-qwen').fill('synthetic-key-for-ui-test');
      await loc('#wsThink-qwen').selectOption('off');
      await loc('#wsKeySave').click();
      await loc('#wsKeyOut .ws-ok').waitFor();
      const sealed=await page.evaluate(()=>localStorage.getItem('cm21-workplace-ai-v1'));
      assert(!sealed.includes('synthetic-key-for-ui-test'),'vault must not contain plaintext API key');
      let requests=[];
      await context.route('https://workplace-test.invalid/**',async route=>{
        const body=route.request().postDataJSON();requests.push(body);
        await route.fulfill({contentType:'text/event-stream',body:'data: '+JSON.stringify({choices:[{delta:{content:'Проверенный ответ [1]'}}]})+'\n\ndata: [DONE]\n\n'});
      });
      await loc('#wsNav button[data-t="ask"]').click();
      await loc('#wsQ').fill('OFAC');await loc('#wsAsk').click();
      await loc('#wsAskAi .ws-ans').filter({hasText:'Проверенный ответ'}).waitFor();
      assert.equal(requests[0].model,'synthetic-qwen');
      assert.equal(requests[0].messages[0].role,'system');
      assert(requests[0].messages[1].content.includes('КАРТОЧКИ:'));
      await loc('#wsAskOut .ws-selc').first().check();
      await loc('#wsNav button[data-t="mail"]').click();
      await loc('#wsMCompose').click();
      await loc('#wsMBody').waitFor();
      assert.equal(await loc('#wsMBody').inputValue(),'Проверенный ответ [1]');
      assert(!await loc('#wsMAi').innerText().then(x=>x.includes('вставьте в поля')));
      await loc('#wsNav button[data-t="party"]').click();
      await loc('#wsPName').fill('Example synthetic counterparty');
      await loc('#wsPGo').click();
      await loc('#wsPFacts').fill('Тестовая поставка оборудования; банк и собственники требуют проверки.');
      await loc('#wsPDraft').click();
      await loc('#wsPDraftOut .ws-ans').filter({hasText:'Проверенный ответ'}).waitFor();
      assert(requests.at(-1).messages[1].content.includes('СКРИНИНГ ПО ОФИЦИАЛЬНЫМ СПИСКАМ'));
      // Persist through close/reopen without entering provider credentials again.
      await loc('#wsClose').click();
      await loc('#wsPassInput').fill((await fs.readFile(path.join(keyDir,'cm-key.txt'),'utf8')).trim());
      await loc('#wsPassSubmit').click();await visible('#wsApp');
      await loc('#wsNav button[data-t="ai"]').click();
      assert.equal(await loc('#wsModel-qwen').inputValue(),'synthetic-qwen');
      assert.equal(await loc('#wsKey-qwen').inputValue(),'synthetic-key-for-ui-test');
      for(const size of [['desktop',1440,960],['mobile',390,844]]){
        await page.setViewportSize({width:size[1],height:size[2]});
        for(const name of ['ask','queue','party','mail','ai','telegram']){
          await loc('#wsNav button[data-t="'+name+'"]').click();
          assert.ok(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth+1),'workplace '+name+' must fit mobile');
          await shot(size[0]+'-workplace-'+name);
        }
      }
      await page.setViewportSize({width:1440,height:960});
      console.log('PASS provider requests, encrypted persistence and all workplace desktop/mobile tabs');

      for(const name of ['queue','party','mail','ai','telegram','ask']) {
        await loc('#wsNav button[data-t="' + name + '"]').click();
        await visible('#wsApp section[data-p="' + name + '"]');
      }
      await loc('#wsClose').click();
      await visible('#wsLock');
    }
    await tab('restricted');
    await gate('#restrictedAuthPasswordInput','#restrictedAuthSubmit','#restrictedAuthError','cm-key.txt','#viewRestricted .card');
    if(keyDir){
      await shot('desktop-restricted-unlocked');
      await page.setViewportSize({width:390,height:844});
      await shot('mobile-restricted-unlocked');
      assert.ok(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth+1),'restricted mobile overflow');
      await page.setViewportSize({width:1440,height:960});
    }
    if (!keyDir) await loc('#restrictedAuthClose').click();
    await tab('map');
    await loc('#btnAuth').click();
    await gate('#authPasswordInput','#authSubmit','#authError','cm-digest-key.txt','#authStatus:not(:empty)');
    if (!keyDir) await loc('#authClose').click();
    console.log(keyDir ? 'PASS wrong and correct keys, including event administrator; workplace and event tabs' : 'PASS access gates reject wrong keys (private positive tests require CM_KEY_DIR)');
    await page.reload();
    assert.equal(await loc('#authStatus').innerText(), '');
    assert.equal(await loc('#evApp').innerHTML(), '');
    assert.equal(await loc('#wsApp').innerHTML(), '');
    const pixelsChange = await page.evaluate(async () => {
      const canvas = document.getElementById('waterBG');
      if (!canvas || canvas.width < 10 || canvas.height < 10) return false;
      const sample = () => {
        const tiny = document.createElement('canvas'); tiny.width = 64; tiny.height = 48;
        tiny.getContext('2d').drawImage(canvas,0,0,64,48); return tiny.toDataURL();
      };
      const first = sample(); await new Promise(resolve => setTimeout(resolve,450)); return first !== sample();
    });
    assert.ok(pixelsChange, 'background animation changes rendered pixels');
    const iceMotion = await page.evaluate(() => {
      const before = getComputedStyle(document.body,'::before');
      const after = getComputedStyle(document.body,'::after');
      return [before.animationName,before.animationPlayState,after.animationName,after.animationPlayState];
    });
    assert.notEqual(iceMotion[0], 'none'); assert.equal(iceMotion[1], 'running');
    assert.notEqual(iceMotion[2], 'none'); assert.equal(iceMotion[3], 'running');
    await page.setViewportSize({width:390,height:844});
    for(const name of ['guide','export','ru','justice','fatca','workplace','events','map']){
      await tab(name);await shot('mobile-'+name);
      const dimensions=await page.evaluate(()=>[document.documentElement.scrollWidth,innerWidth]);
      assert.ok(dimensions[0]<=dimensions[1]+1,name+' mobile overflow: '+dimensions);
    }
    await visible('#viewMap');
    const sizes = await page.evaluate(() => [document.documentElement.scrollWidth,window.innerWidth]);
    assert.ok(sizes[0] <= sizes[1] + 1, 'mobile document overflows horizontally: ' + sizes);
    assert.deepEqual(errors, [], 'unhandled page errors');
    console.log('PASS session reset, animated canvas, 390px navigation and overflow, no uncaught browser errors');
  } finally {
    if (browser) await browser.close();
    await new Promise(resolve => server.close(resolve));
  }
}
run().catch(error => { console.error(error.message.replace(/filling "[^"]*"/g,'filling [redacted]')); process.exitCode=1; });
