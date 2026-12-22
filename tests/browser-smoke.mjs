import {mkdtempSync, existsSync, readFileSync, rmSync} from 'node:fs'
import {tmpdir} from 'node:os'
import {join} from 'node:path'
import {spawn, spawnSync} from 'node:child_process'
import {setTimeout as pause} from 'node:timers/promises'

const temporary = mkdtempSync(join(tmpdir(),'csr-browser-'))
const port = Number(process.env.CSR_TEST_PORT || 8173)
const base = 'http://localhost:'+port
const apiPort = Number(process.env.CSR_TEST_API_PORT || 8174)
const backend = 'http://127.0.0.1:'+apiPort
const environment = {...process.env,APP_BASE_URL:base,DATABASE_PATH:join(temporary,'smoke.sqlite3')}
const seed = `from contextlib import closing
from backend.store import *
migrate()
with closing(connect()) as db:
    for username,name,roles in [('browser','가상 관리자',['ADMIN','PM']),
                                ('developer','가상 개발자',['DEVELOPER']),
                                ('cto','가상 승인자',['CTO'])]:
        db.execute("INSERT INTO users VALUES(?,? ,NULL,?,NULL,?,'ACTIVE',?)",
            (new_id(),username+'@example.test',name,encode(roles),password_hash('Browser test password')))
    service,created = new_id(),utc()
    db.execute("INSERT INTO master(id,kind,code,name,active) VALUES(?,'services','TEST','가상 서비스',1)",(service,))
    db.executemany("INSERT INTO master(id,kind,code,name) VALUES(?,'services',?,?)",
                   [(new_id(),f'EXTRA{i}',f'추가 서비스 {i}') for i in range(3)])
    requester = db.execute("SELECT id FROM users WHERE email='browser@example.test'").fetchone()[0]
    developer = db.execute("SELECT id FROM users WHERE email='developer@example.test'").fetchone()[0]
    db.executemany("""INSERT INTO requests(id,request_no,type,status,lifecycle,requester_id,classification,risk,
                       title,description,service_id,contact_channel,priority,details,created_at,closed_at,assignee_id,committed_due_at)
                       VALUES(?,?,'DEV','CLOSED','ACTIVE',?,'INTERNAL','LOW',?,'가상 요청',?,'메일','P3','{}',?,?,?,'2030-01-01T04:00:00+00:00')""",
                   [(new_id(),f'SMOKE-{number:03}',requester,'화면 맞춤 테스트 요청',service,created,created,developer)
                    for number in range(1,26)])
    target = db.execute("SELECT id FROM requests WHERE request_no='SMOKE-001'").fetchone()[0]
    db.executemany("INSERT INTO audit VALUES(?,?,?,?,?,?)",
                   [(new_id(),requester,'REQUEST_CREATED',target,created,new_id()) for _ in range(120)])
`
let server, frontend, chrome, socket
try {
  const python = process.env.CSR_TEST_PYTHON || 'python3'
  const setup = spawnSync(python,['-c',seed],{env:environment,encoding:'utf8'})
  if (setup.status!==0) throw new Error(setup.stderr)
  server=spawn(python,['-m','uvicorn','backend.asgi:app','--host','127.0.0.1','--port',String(apiPort),'--no-proxy-headers'],
    {env:environment,stdio:['ignore','inherit','inherit']})
  frontend=spawn(process.execPath,['node_modules/next/dist/bin/next','dev','--hostname','localhost','--port',String(port)],
    {cwd:'frontend',env:{...process.env,CSR_API_URL:backend,NEXT_TELEMETRY_DISABLED:'1'},stdio:'inherit'})
  const profile=join(temporary,'profile')
  chrome=spawn(process.env.CHROME_BINARY || '/Applications/Google Chrome.app/Contents/MacOS/Google Chrome',
    ['--headless','--disable-gpu','--disable-background-networking','--no-first-run','--remote-debugging-port=0','--user-data-dir='+profile,'about:blank'],
    {stdio:'ignore'})
  const portFile=join(profile,'DevToolsActivePort')
  async function wait(condition) {
    for (let i=0;i<80;i++) {
      if (await condition()) return
      await pause(125)
    }
    throw new Error('Browser wait timed out')
  }
  await wait(()=>existsSync(portFile))
  const devtoolsPort=readFileSync(portFile,'utf8').split('\n')[0]
  const list=await fetch('http://127.0.0.1:'+devtoolsPort+'/json/list').then(response=>response.json())
  socket=new WebSocket(list.find(page=>page.type==='page').webSocketDebuggerUrl)
  await new Promise((resolve,reject)=>{socket.onopen=resolve;socket.onerror=reject})
  let sequence=0
  const pending=new Map()
  socket.onmessage=event=>{
    const data=JSON.parse(event.data)
    if (data.id && pending.has(data.id)) {
      pending.get(data.id)(data)
      pending.delete(data.id)
    }
  }
  const cdp=(method,params={})=>new Promise(resolve=>{
    pending.set(++sequence,resolve)
    socket.send(JSON.stringify({id:sequence,method,params}))
  })
  async function evaluate(expression) {
    const response=await cdp('Runtime.evaluate',{expression,returnByValue:true})
    if (response.result?.exceptionDetails) throw new Error(response.result.exceptionDetails.text)
    return response.result?.result?.value
  }
  const find = name => `document.querySelector('[name="${name}"]')`
  async function fillAndSubmit(anchor,values) {
    await wait(()=>evaluate(`!!${find(anchor)}`))
    await evaluate(`(() => {
      const form = ${find(anchor)}.form
      const section = form.closest('details')
      if (section) section.open = true
      for (const [name,value] of Object.entries(${JSON.stringify(values)})) {
        const input = form.elements[name]
        input.value = input.tagName==='SELECT' ? [...input.options].find(option=>option.value===value || option.text===value).value : value
        input.dispatchEvent(new Event('change'))
      }
      form.requestSubmit()
    })()`)
  }
  await wait(async()=>{
    try { return (await fetch(base+'/api/v1/health/ready')).ok }
    catch { return false }
  })
  const directPage = await fetch(backend+'/login')
  if (directPage.status!==404) throw new Error('Backend served a UI route')
  await cdp('Page.navigate',{url:base+'/login'})
  await fillAndSubmit('password',{email:'browser@example.test',password:'Browser test password'})
  await wait(()=>evaluate("document.querySelector('h1 .dashboard-month')?.textContent.endsWith('월')"))
  await cdp('Emulation.setDeviceMetricsOverride',{width:1440,height:900,deviceScaleFactor:1,mobile:false})
  await cdp('Page.navigate',{url:base+'/admin/master-data?kind=organizations'})
  await wait(()=>evaluate("document.querySelector('h1')?.textContent==='기준정보관리'"))
  await evaluate("document.querySelector('.service-list .actions button:last-child').click()")
  await fillAndSubmit('code',{code:'A-POPUP',name:'팝업 테스트'})
  await wait(()=>evaluate(`!!document.querySelector('[aria-label="팝업 테스트 수정"]')`))
  await evaluate(`document.querySelector('[aria-label="팝업 테스트 수정"]').click()`)
  await fillAndSubmit('name',{name:'변경됨'})
  await wait(()=>evaluate(`!!document.querySelector('[aria-label="변경됨 선택"]')`))
  for (const [width,height] of [[1280,640],[1366,720],[1024,768],[1440,900]]) {
    await cdp('Emulation.setDeviceMetricsOverride',{width,height,deviceScaleFactor:1,mobile:false})
    const fit = await evaluate(`({
      rows:document.querySelectorAll('.service-list tbody tr').length,
      height:document.documentElement.scrollHeight,
      bottom:document.querySelector('.service-list .pagination a').getBoundingClientRect().bottom
    })`)
    if (fit.rows!==10 || fit.height>height || fit.bottom>height) {
      throw new Error('Service list overflow at '+width+'x'+height+': '+JSON.stringify(fit))
    }
  }
  await evaluate(`document.querySelector('.service-list th input').click()`)
  if (!await evaluate(`document.querySelectorAll('.service-list tbody input:checked').length===10`)) throw new Error('Select all failed')
  await evaluate(`document.querySelector('.service-list th input').click(); document.querySelector('[aria-label="변경됨 선택"]').click(); document.querySelector('.service-list .danger').click(); document.querySelector('.service-dialog .danger').click()`)
  await wait(()=>evaluate("document.querySelectorAll('.service-list tbody tr').length===10 && !document.querySelector('.service-list .pagination a')"))
  await cdp('Page.navigate',{url:base+'/admin/audit'})
  await wait(()=>evaluate("document.querySelectorAll('.audit-list tbody tr').length===10"))
  for (const [width,height] of [[1280,640],[1366,720],[1024,768],[1440,900]]) {
    await cdp('Emulation.setDeviceMetricsOverride',{width,height,deviceScaleFactor:1,mobile:false})
    if (!await evaluate("document.documentElement.scrollHeight<=innerHeight && document.querySelector('.audit-list .pagination').getBoundingClientRect().bottom<=innerHeight")) {
      throw new Error('Audit list overflow at '+width+'x'+height)
    }
  }
  if (!await evaluate(`[...document.querySelectorAll('.audit-list th')].map(th=>th.textContent).join('/')==='일시/작업/작업자/대상/상세'
    && document.querySelector('.audit-list tbody tr').textContent.includes('CSR 등록가상 관리자SMOKE-001보기')`)) {
    throw new Error('Audit summary fields incorrect')
  }
  await evaluate("document.querySelector('.audit-list td button').click()")
  await wait(()=>evaluate(`[...document.querySelectorAll('.audit-dialog[open] dd')].slice(4).filter(dd=>dd.textContent.length===36).length===3`))
  await evaluate("document.querySelector('.audit-dialog button').click()")
  await wait(()=>evaluate("!document.querySelector('.audit-dialog')"))
  for (const size of [50,100,10]) {
    await evaluate(`(() => {
      const select=document.querySelector('.audit-list select')
      select.value='${size}'
      select.dispatchEvent(new Event('change'))
    })()`)
    await wait(()=>evaluate(`document.querySelectorAll('.audit-list tbody tr').length===${size} && document.querySelector('.audit-list select').value==='${size}'`))
    await evaluate("document.querySelector('.audit-list .pagination a').click()")
    await wait(()=>evaluate(`location.search.includes('page=2') && document.querySelector('.audit-list select')?.value==='${size}'`))
  }
  await cdp('Page.navigate',{url:base+'/requests'})
  await wait(()=>evaluate("!!document.querySelector('.filter-form .actions button')"))
  const aligned = await evaluate(`(() => {
    const button = document.querySelector('.filter-form .actions button').getBoundingClientRect()
    const sorting = document.querySelector('.filter-form select[name=sort]').getBoundingClientRect()
    return Math.abs(button.top-sorting.top)<1 && Math.abs(button.bottom-sorting.bottom)<1
  })()`)
  if (!aligned) throw new Error('Filter apply button is not aligned with the sort control')
  const listNumbers = "[...document.querySelectorAll('.request-list-rows tbody tr td:first-child')].map(cell=>cell.textContent)"
  await wait(()=>evaluate(`(${listNumbers}).length>1 && !!document.querySelector('.pagination a[href*="page=2"]')`))
  const firstPage = await evaluate(listNumbers)
  if (!await evaluate("document.documentElement.scrollHeight<=innerHeight && document.querySelector('.pagination').getBoundingClientRect().bottom<=innerHeight")) {
    throw new Error('The request list does not fit vertically')
  }
  const columnsFit = await evaluate(`(() => {
    const table = document.querySelector('.request-list-rows table')
    const headers = [...table.querySelectorAll('th')].slice(-3).map(cell=>cell.textContent)
    const due = table.querySelector('tbody td:last-child')
    return headers.join('/')==='상태/처리자/확정 기한' && due.previousElementSibling.textContent==='가상 개발자'
      && due.textContent.includes('2030') && due.scrollWidth<=due.clientWidth
  })()`)
  if (!columnsFit) throw new Error('Assignee or committed deadline is missing or clipped')
  await evaluate(`document.querySelector('.pagination a[href*="page=2"]').click()`)
  await wait(()=>evaluate("document.querySelector('.pagination span')?.textContent.startsWith('2 /')"))
  const secondPage = await evaluate(listNumbers)
  if (!secondPage.length || secondPage.some(number=>firstPage.includes(number))) {
    throw new Error('Automatic pagination repeated or lost the second page')
  }
  await cdp('Emulation.setDeviceMetricsOverride',{width:390,height:844,deviceScaleFactor:1,mobile:false})
  await cdp('Page.navigate',{url:base+'/requests'})
  await wait(()=>evaluate("innerWidth===390 && document.querySelector('.request-list details')?.open===false"))
  await wait(()=>evaluate(`(${listNumbers}).length>1`))
  if (!await evaluate("document.documentElement.scrollHeight<=innerHeight")) throw new Error('Collapsed filters do not fit the mobile viewport')
  await evaluate("document.querySelector('.request-list details').open=true")
  const mobileFits = await evaluate(`[...document.querySelectorAll('.filter-form input,.filter-form select,.filter-form .actions > *')]
    .every(control=>control.getBoundingClientRect().right<=innerWidth)`)
  if (!mobileFits) throw new Error('Request filters overflow the mobile viewport')
  await cdp('Emulation.clearDeviceMetricsOverride')
  await cdp('Page.navigate',{url:base+'/requests/new'})
  await wait(()=>evaluate("!!document.querySelector('select[name=type]')"))
  const typeFields = {NEW:'acceptance_criteria',ENH:'affected_features',BUG:'reproduction',DAT:'operation_kind',
    AI:'ai_component',INF:'infrastructure_target',SEC:'security_category',CS:'inquiry_context'}
  for (const [code,field] of Object.entries(typeFields)) {
    await evaluate(`{const type = ${find('type')}; type.value='${code}'; type.dispatchEvent(new Event('change'))}`)
    await wait(()=>evaluate(`!!${find(field)}`))
    for (const [width,height] of [[1280,640],[1366,720],[1024,768],[1440,900],[390,844]]) {
      await cdp('Emulation.setDeviceMetricsOverride',{width,height,deviceScaleFactor:1,mobile:false})
      const layout=await evaluate(`({
        height:document.documentElement.scrollHeight,width:document.documentElement.scrollWidth,
        bottom:document.querySelector('.intake footer').getBoundingClientRect().bottom,
        highlighted:[...document.querySelectorAll('.intake :required')].every(node=>getComputedStyle(node).backgroundColor==='rgb(255, 249, 217)')
      })`)
      if (layout.width>width || !layout.highlighted || (width>=1024 && (layout.height>height || layout.bottom>height))) {
        throw new Error(code+' at '+width+'x'+height+' '+JSON.stringify(layout))
      }
    }
    const removed = ['workspace_code','desired_due_reason','target_users','scope_of_work','expected_benefit']
    if (code==='NEW') removed.push('to_be')
    if (await evaluate(`!!(${removed.map(find).join(' || ')})`)) throw new Error(`Removed field found on ${code} form`)
  }
  await cdp('Emulation.setDeviceMetricsOverride',{width:1280,height:640,deviceScaleFactor:1,mobile:false})
  await evaluate("document.querySelector('.intake footer button').click()")
  await wait(()=>evaluate("!!document.querySelector('.reference-dialog[open] input[name=reference_query]')"))
  await evaluate("document.querySelector('.reference-dialog .actions button').click()")
  await cdp('Emulation.clearDeviceMetricsOverride')
  await evaluate(`{const type = ${find('type')}; type.value='BUG'; type.dispatchEvent(new Event('change'))}`)
  await fillAndSubmit('title',{title:'브라우저 테스트 요청',description:'가상 요청',contact_channel:'메일',service_id:'가상 서비스',
    reproduction:'가상 재현 조건',bug_environment:'시험 환경',actual_behavior:'가상 오류',expected_behavior:'정상 표기'})
  await wait(()=>evaluate("document.querySelector('h1')?.textContent==='브라우저 테스트 요청'"))
  if (await evaluate("[...document.querySelectorAll('.request-details-table th')].some(cell=>cell.textContent==='워크스페이스')")) {
    throw new Error('Workspace remains in the request details table')
  }
  await wait(()=>evaluate(`[...document.querySelectorAll('.approval-status thead th')].map(cell=>cell.textContent).join('/')
    ==='구분/요청/승인/처리/최종확인 (요청자)'`))
  if (!await evaluate("document.querySelector('.approval-status tbody td')?.textContent==='가상 관리자'")) {
    throw new Error('Approval status did not show the requester')
  }
  if (!await evaluate("document.querySelector('.request-detail-header + .request-detail-summary')?.textContent==='결함 수정 / 가상 서비스'")) {
    throw new Error('The request detail did not show the type and service after its header')
  }
  const detail = await evaluate('location.href')
  await cdp('Page.navigate',{url:base+'/requests?status=RECEIVED'})
  await wait(()=>evaluate("!!document.querySelector('td a[aria-haspopup=dialog]')"))
  await evaluate("document.querySelector('td a[aria-haspopup=dialog]').click()")
  await wait(()=>evaluate("document.querySelector('dialog[open] .request-detail-summary')?.textContent==='결함 수정 / 가상 서비스'"))
  if (await evaluate("[...document.querySelectorAll('dialog[open] summary')].some(node=>['추가 작업','보류·취소'].includes(node.textContent))")) {
    throw new Error('The request dialog still shows a removed section')
  }
  await evaluate("[...document.querySelectorAll('dialog[open] .request-dialog-toolbar button')].find(button=>button.textContent==='수정').click()")
  if (await evaluate("!!document.querySelector('dialog[open] .request-action-editor [name=title]')")) {
    throw new Error('Submitted request title is editable')
  }
  await fillAndSubmit('description',{description:'팝업에서 수정한 요청 내용'})
  await wait(()=>evaluate("[...document.querySelectorAll('dialog[open] p.pre')].some(node=>node.textContent==='팝업에서 수정한 요청 내용')"))
  await fillAndSubmit('body',{body:'팝업에서 작성한 댓글'})
  await wait(()=>evaluate("document.querySelector('dialog[open] .pre') && [...document.querySelectorAll('dialog[open] p.pre')].some(node=>node.textContent==='팝업에서 작성한 댓글')"))
  await evaluate("document.querySelector('dialog[open] .request-dialog-toolbar button[autofocus]').click()")
  await wait(()=>evaluate("!document.querySelector('dialog[open]') && document.activeElement.matches('td a[aria-haspopup=dialog]')"))
  if (!await evaluate("location.pathname==='/requests' && location.search==='?status=RECEIVED'")) {
    throw new Error('Opening and closing the request dialog changed the list URL')
  }
  await cdp('Page.navigate',{url:detail})
  await fillAndSubmit('assignee_id',{assignee_id:'가상 개발자',approver_id:'가상 승인자',committed_due_at:'2030-01-01T13:00'})
  await wait(()=>evaluate("[...document.querySelectorAll('.approval-status td')].some(node=>node.textContent==='가상 개발자')"))
  await fillAndSubmit('target_status',{target_status:'TECH_REVIEW',reason:'접수 완료'})
  await fillAndSubmit('estimate_md',{estimate_md:'1',impact:'시험 영역',scope:'브라우저 결함 검토'})
  await wait(()=>evaluate("document.querySelector('main')?.textContent.includes('브라우저 결함 검토')"))
  await evaluate("document.querySelector('.profile form').requestSubmit()")
  await wait(()=>evaluate("location.pathname==='/login'"))
  await cdp('Page.navigate',{url:detail})
  await wait(()=>evaluate("location.pathname==='/login' && location.search.includes('next=')"))
  await fillAndSubmit('password',{email:'cto@example.test',password:'Browser test password'})
  await wait(()=>evaluate("document.querySelector('h1')?.textContent==='브라우저 테스트 요청'"))
  await cdp('Page.navigate',{url:base+'/approvals?view=pending'})
  await wait(()=>evaluate("!!document.querySelector('td a[aria-haspopup=dialog]')"))
  await evaluate("document.querySelector('td a[aria-haspopup=dialog]').click()")
  await wait(()=>evaluate("[...document.querySelectorAll('dialog[open] .request-dialog-toolbar button')].map(button=>button.textContent).join('/')==='승인/반려/닫기'"))
  await evaluate("[...document.querySelectorAll('dialog[open] .request-dialog-toolbar button')].find(button=>button.textContent==='승인').click()")
  await fillAndSubmit('reason',{reason:'가상 결재 승인'})
  await wait(()=>evaluate("document.querySelector('dialog[open]')?.textContent.includes('가상 결재 승인')"))
  await wait(()=>evaluate("document.querySelector('.approval-status .phase-approved')?.textContent==='승인 완료'"))
  await cdp('Page.navigate',{url:base+'/approvals?view=decided'})
  await wait(()=>evaluate("document.querySelector('td a')?.textContent==='브라우저 테스트 요청'"))
  console.log('Chrome smoke passed: login return link, all seven forms, request, assignment, review, approval, decision inbox')
} finally {
  socket?.close()
  chrome?.kill()
  frontend?.kill()
  server?.kill()
  await pause(100)
  rmSync(temporary,{recursive:true,force:true})
}
