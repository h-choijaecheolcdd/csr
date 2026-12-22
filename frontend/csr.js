export function mountCsr(root) {
  const path = location.pathname.replace(/\/$/, '') || '/dashboard'
  const query = new URLSearchParams(location.search)
  const states = {
    RECEIVED:'접수',CHECKING:'확인 중',ANSWERED:'답변 완료',CLOSED:'종료',TECH_REVIEW:'기술 검토',
    APPROVED:'승인',DEV_WAITING:'개발 대기',DEVELOPING:'개발 중',DEV_DONE:'개발 완료',UAT:'현업 검수',
    DEPLOYED:'운영 반영',ACCESS_REVIEW:'권한 검토',DATA_PROCESSING:'데이터 처리',DRAFT:'임시저장',
    HOLD:'보류',REJECTED:'반려 종료',CANCELLED:'취소',ACTIVE:'활성',INVITED:'초대',DISABLED:'비활성'
  }
  let kinds, types, intake
  const roles = {REQUESTER:'현업',CS_AGENT:'고객지원',PM:'접수·관리',BO:'현업 책임자',TECH_LEAD:'기술 책임자',DEVELOPER:'개발·운영 담당',CTO:'IT 승인권자',CEO:'경영진',ADMIN:'시스템 관리자'}
  const gates = {CS_APPROVAL:'문의 처리 승인',DEV_APPROVAL:'개발 승인',UAT:'현업 검수 승인',DEPLOYMENT:'배포 승인',DATA_APPROVAL:'데이터 처리 승인'}
  const detailLabels = {
    inquiry_context:'현재 상황',desired_answer:'희망 답변',answer:'답변 내용',delivery_method:'안내 방법',delivery_confirmed:'고객 안내 확인',
    result_summary:'처리 결과',as_is:'현재 상태',to_be:'목표 상태',reproduction:'재현 절차',
    acceptance_criteria:'인수 조건',estimate_md:'예상 공수 (MD)',impact:'영향도',scope:'승인 범위',test_result:'테스트 증빙',
    deployment_result:'배포 결과',technical_verification:'기술 검증 결과',stability_check:'운영 안정성 확인',operation_kind:'처리 구분',
    purpose:'요청 목적',environment:'대상 환경',date_from:'조회 시작일',date_to:'조회 종료일',target_scope:'대상 공고 및 범위',
    requested_fields:'요청 필드 (쉼표 구분)',recipient:'제공 대상',authority_reference:'권한 근거',verification_criteria:'검증 기준',
    rollback_plan:'백업 및 복구 계획',privacy_review:'개인정보 검토',processing_plan:'처리 계획',processed_count:'실제 처리 건수',
    actual_scope:'실제 처리 범위',verification_result:'검증 결과',delivery_reference:'전달 이력',disposal_reference:'폐기 이력'
  }
  const formatter = new Intl.DateTimeFormat('ko-KR',{dateStyle:'medium',timeStyle:'short',timeZone:'Asia/Seoul'})
  const stageClock = new Intl.DateTimeFormat('ko-KR',{
    month:'2-digit',day:'2-digit',hour:'2-digit',minute:'2-digit',hourCycle:'h23',timeZone:'Asia/Seoul'
  })
  const dateLabel = value => value ? formatter.format(new Date(value)) : '—'
  const statusLabel = row => row.lifecycle==='ACTIVE' && row.status!=='CLOSED' && row.processing_completed_at
    ? '최종확인 대기' : states[row.lifecycle==='ACTIVE' ? row.status : row.lifecycle] || row.status
  let auth
  let currentView

  function el(tag, attrs={}, ...children) {
    const node = document.createElement(tag)
    for (const [key,value] of Object.entries(attrs)) {
      if (key.startsWith('on')) node.addEventListener(key.slice(2),value)
      else if (key==='class') node.className=value
      else if (value!==false && value!=null) node.setAttribute(key,value===true?'':value)
    }
    for (const child of children.flat(Infinity)) if (child!==null && child!==undefined) node.append(child)
    return node
  }
  const a = (label,href,attrs={}) => el('a',{href,...attrs},label)
  const button = (label,secondary=false) => el('button',{class:secondary?'secondary':null},label)
  const panel = (...children) => el('section',{class:'panel'},children)
  const pill = label => el('span',{class:'pill'},label)
  const empty = label => el('p',{class:'empty'},label)
  const fields = (...children) => el('div',{class:'fields'},children)
  const actions = (...children) => el('div',{class:'actions'},children)
  const heading = (title,link) => el('header',{class:'page-header'},el('h1',{},title),link)
  const createLink = () => a('＋ 요청 등록','/requests/new',{class:'button'})
  const options = (items,selected='') => Object.entries(items).map(([value,label])=>el('option',{value,selected:value===String(selected)},label))

  function field(label,name,{type='text',value='',choices,full=false,required=false,...attrs}={}) {
    const props = {name,required,...attrs}
    const control = choices ? el('select',props,options(choices,value))
      : type==='textarea' ? el('textarea',props,value)
      : el('input',{...props,type,value:type==='checkbox'?'yes':value,checked:type==='checkbox' && value===true})
    const classes = ['field',full && 'full',type==='checkbox' && 'checkbox-field'].filter(Boolean).join(' ')
    return el('label',{class:classes},label,control)
  }
  function form(handler, ...children) {
    const feedback = el('p',{class:'form-error',role:'alert',hidden:true})
    return el('form',{class:'form',async onsubmit(event) {
      event.preventDefault()
      const current = event.currentTarget
      const controls = [...current.querySelectorAll('button')]
      controls.forEach(control=>control.disabled=true)
      feedback.hidden=true
      try {
        await handler(new FormData(current),event.submitter,current)
      } catch (error) {
        feedback.hidden=false
        feedback.textContent=error.message
      } finally {
        controls.forEach(control=>control.disabled=false)
      }
    }},children,feedback)
  }
  async function api(pathname,method='GET',data) {
    const headers = {}
    if (data !== undefined && !(data instanceof FormData)) headers['Content-Type']='application/json'
    if (auth && method!=='GET') headers['X-CSRF-Token']=auth.csrf_token
    if (method==='POST' && pathname.startsWith('/requests')) headers['Idempotency-Key']=crypto.randomUUID()
    const response = await fetch('/api/v1'+pathname,{method,headers,body:data instanceof FormData?data:data!==undefined?JSON.stringify(data):undefined})
    const result = await response.json()
    if (!response.ok) {
      const lines = Object.entries(result.field_errors || {}).map(([key,value])=>key+'행 '+value)
      const error = new Error([result.message,...lines].join('\n'))
      error.status=response.status
      throw error
    }
    return result
  }
  const brand = () => a([el('span',{class:'brand-mark','aria-hidden':'true'},'H'),'HUSTATION CSR'],'/dashboard',{class:'brand'})

  function shell(content) {
    const nav = {'/dashboard':'대시보드','/requests':'전체 요청','/my/requests':'내 요청','/my/work':'내 처리 업무','/approvals':'승인함','/notifications':'알림'}
    const admin = {'/admin/users':'사용자','/admin/master-data':'기준정보','/admin/audit':'감사로그','/admin/slack-delivery':'Slack 발송'}
    const links = entries => Object.entries(entries).map(([href,label])=>a(label,href,{'aria-current':path===href?'page':null}))
    const sidebar = el('aside',{class:'sidebar'},brand(),el('nav',{'aria-label':'주 메뉴'},links(nav),
      auth.user.roles.includes('ADMIN') ? [el('p',{class:'nav-heading'},'관리자'),links(admin)] : null))
    const search = path==='/dashboard' ? null : el('form',{class:'search-form',method:'get',action:'/requests'},
      el('input',{type:'search',name:'q',placeholder:'제목 또는 요청번호 검색','aria-label':'요청 검색'}),button('검색',true))
    const profile = el('div',{class:'profile'},el('span',{},auth.user.name),form(async()=>{
      await api('/auth/logout','POST',{})
      location.assign('/login')
    },button('로그아웃',true)))
    root.replaceChildren(el('div',{class:'layout'},sidebar,el('div',{},el('header',{class:'topbar'},search,profile),el('main',{id:'main',tabindex:'-1'},content))))
  }
  function login() {
    const route = { '/activate':['계정 활성화','/auth/activate'], '/reset-password':['비밀번호 재설정','/auth/password/reset'] }
    const token = new URLSearchParams(location.hash.slice(1)).get('token')
    if (token) history.replaceState(null,'',location.pathname)
    let content
    if (route[path]) {
      const [title,endpoint] = route[path]
      content = [el('h1',{},title),form(async data=>{
        if (!token) throw new Error('일회용 링크를 다시 열어 주세요.')
        if (data.get('password')!==data.get('confirmation')) throw new Error('비밀번호 확인이 일치하지 않습니다.')
        await api(endpoint,'POST',{token,password:data.get('password')})
        location.replace('/login')
      },el('div',{class:'stack'},field('새 비밀번호 (12자 이상)','password',{type:'password',minlength:12,required:true,autocomplete:'new-password'}),
        field('새 비밀번호 확인','confirmation',{type:'password',required:true,autocomplete:'new-password'}),button('비밀번호 설정'))),a('로그인으로 이동','/login')]
    } else {
      content = [el('h1',{},'사내 업무 요청'),form(async data=>{
        await api('/auth/login','POST',Object.fromEntries(data))
        const next = query.get('next')
        const canReturn = /^\/(?:dashboard|notifications|approvals|my\/(?:requests|work)|requests(?:\/(?:new|[a-f0-9-]+(?:\/data-delivery)?))?)(?:[?#]|$)/.test(next||'')
        location.replace(canReturn ? next : '/dashboard')
      },el('div',{class:'stack'},field('이메일','email',{type:'email',required:true,autocomplete:'username'}),
        field('비밀번호','password',{type:'password',required:true,autocomplete:'current-password'}),button('로그인'))),
      el('details',{},el('summary',{},'비밀번호 재설정 요청'),form(async (data,_,node)=>{
        const result = await api('/auth/password/forgot','POST',Object.fromEntries(data))
        node.replaceChildren(el('p',{role:'status'},result.message))
      },el('div',{class:'stack'},field('계정 이메일','email',{type:'email',required:true}),button('재설정 안내 요청',true))))]
    }
    root.replaceChildren(el('div',{class:'login-layout'},el('main',{class:'panel login-card',id:'main'},brand(),content)))
  }

  function table(headers, rows) {
    return rows.length ? el('div',{class:'table-wrap'},el('table',{},el('thead',{},el('tr',{},headers.map(label=>el('th',{scope:'col'},label)))),
      el('tbody',{},rows.map(cells=>el('tr',{},cells.map(cell=>el('td',{},cell))))))) : empty('표시할 항목이 없습니다.')
  }
  function requestLink(label,id) {
    const href = '/requests/'+id
    return a(label,href,{'aria-haspopup':'dialog',onclick(event) {
      if (event.defaultPrevented || event.button!==0 || event.metaKey || event.ctrlKey || event.shiftKey || event.altKey) return
      event.preventDefault()
      openRequestDialog(id,event.currentTarget)
    }})
  }
  function openRequestDialog(id,trigger) {
    const close = el('button',{type:'button',class:'secondary',autofocus:true,onclick:()=>dialog.close()},'닫기')
    const toolbar = el('div',{class:'actions request-action-buttons'},close)
    const content = el('div',{class:'request-dialog-content'})
    const dialog = el('dialog',{class:'request-dialog','aria-labelledby':'request-dialog-title'},
      el('div',{class:'request-dialog-toolbar'},el('h2',{id:'request-dialog-title'},'CSR 상세'),toolbar),content)
    let changed = false
    async function render() {
      toolbar.replaceChildren(close)
      content.replaceChildren(el('p',{role:'status'},'요청을 불러오는 중입니다.'))
      try {
        const detail = await requestView(id,async()=>{
          changed = true
          if (dialog.open) await render()
          else await refreshBackground()
        })
        if (dialog.open) {
          toolbar.replaceChildren(...detail.buttons,close)
          content.replaceChildren(...detail.content)
          if (!dialog.contains(document.activeElement)) close.focus({preventScroll:true})
        }
      } catch (error) {
        if (dialog.open) content.replaceChildren(el('p',{role:'alert'},error.message))
      }
    }
    async function refreshBackground() {
      try {
        const updated = await currentView()
        if (root.querySelector('.request-dialog[open]')) return
        const main = root.querySelector('#main')
        const restoreFocus = document.activeElement===trigger
        main.replaceChildren(...updated)
        const link = [...main.querySelectorAll('a[aria-haspopup="dialog"]')].find(link=>link.href===trigger.href)
        if (restoreFocus) (link || main).focus({preventScroll:true})
      } catch {
        // Keep the current view if refreshing its data fails.
      }
    }
    dialog.addEventListener('close',()=>{
      dialog.remove()
      trigger.focus({preventScroll:true})
      if (changed) refreshBackground()
    },{once:true})
    root.append(dialog)
    dialog.showModal()
    render()
  }
  function ledger(rows,showAssignee=false) {
    const headers = ['요청번호','제목','유형','상태',...(showAssignee?['처리자']:[]),'확정 기한']
    return table(headers,rows.map(row=>[
      row.request_no,requestLink(row.title||'제목 없는 임시저장',row.id),kinds[row.type],pill(statusLabel(row)),
      ...(showAssignee?[row.assignee_name||'—']:[]),dateLabel(row.committed_due_at)
    ]))
  }
  function pagination(result,pageSizes,selection=result.page_size) {
    const pageUrl = (number,size) => {
      const updated = new URLSearchParams(query)
      updated.set('page',number)
      if (size) updated.set('page_size',size)
      return path+'?'+updated
    }
    const pageLink = (number,label) => a(label,pageUrl(number,pageSizes && selection),{class:'button secondary'})
    const sizeControl = pageSizes ? el('label',{class:'page-size'},'페이지당',
      el('select',{name:'page_size',onchange:event=>{
        const value = event.currentTarget.value
        if (value!==String(selection)) location.assign(pageUrl(1,value))
      }},
        options(pageSizes,selection))) : null
    const last = Math.max(1,Math.ceil(result.total/result.page_size))
    return el('nav',{class:'pagination','aria-label':'페이지 이동'},sizeControl,result.page>1?pageLink(result.page-1,'이전'):null,
      el('span',{},result.page+' / '+last),result.page<last?pageLink(result.page+1,'다음'):null)
  }
  async function dashboard() {
    const data = await api('/dashboard/summary')
    const [year,month] = data.month.split('-')
    const monthLabel = el('time',{datetime:data.month,class:'dashboard-month'},`${year}년 ${Number(month)}월`)
    const kpi = {received:'신규 접수',in_progress:'진행 중',overdue:'기한 초과',closed:'완료'}
    const metric = Object.entries(kpi).map(([key,label])=>el('section',{class:'panel metric '+key},
      el('span',{class:'muted'},label),el('strong',{},String(data[key]))))
    const typeCounts = Object.entries(data.types).filter(([key])=>!types[key].legacy)
    const maxCount = Math.max(1,...typeCounts.map(([,count])=>count))
    const typeChart = el('ul',{class:'request-type-chart',role:'list'},typeCounts.map(([key,count])=>el('li',{},
      el('span',{},kinds[key]),
      el('span',{class:'request-type-track','aria-hidden':'true'},el('span',{style:`width:${count/maxCount*100}%`})),
      el('span',{class:'request-type-count'},`${count.toLocaleString('ko-KR')}건`))))
    return [heading(['대시보드 ',monthLabel]),el('div',{class:'metrics'},metric),
      el('div',{class:'split'},panel(el('h2',{},'최근 업무'),ledger(data.recent)),
        panel(el('h2',{},'유형별 요청'),typeChart,
          el('p',{},a('내 결재 대기 '+data.pending_approvals+'건','/approvals')),
          el('p',{class:'muted'},'평균 완료 소요일 '+(data.lead_time_days??'—')))),
      data.executive?panel(el('h2',{},'전사 업무 집계'),table(['유형','접수 및 진행','완료'],
        data.executive.filter(item=>!types[item.kind].legacy)
          .map(item=>[kinds[item.kind],String(item.total-item.closed),String(item.closed)]))):null,
      el('div',{class:'split'},panel(el('h2',{},'지연 업무'),ledger(data.delayed)),
        panel(el('h2',{},'담당자별 미완료'),table(['담당자','건수'],data.workloads.map(item=>[item.name,String(item.count)]))))]
  }
  function fitRequestList(view,rows,footer,fetchPage,result,requestedPage,pageSizes) {
    let total = result.total
    let pending = ''
    let displayed = `1:${result.page_size}`
    const observer = new ResizeObserver(async()=>{
      if (!view.isConnected) {
        observer.disconnect()
        return
      }
      const header = rows.querySelector('thead')
      const row = rows.querySelector('tbody tr')
      if (!row) return
      const wrap = header.closest('.table-wrap')
      const scrollbarHeight = wrap.offsetHeight - wrap.clientHeight
      const available = rows.clientHeight - header.getBoundingClientRect().height - scrollbarHeight - 1
      const size = Math.max(1,Math.min(100,Math.floor(available/row.getBoundingClientRect().height)))
      const page = Math.min(requestedPage,Math.max(1,Math.ceil(total/size)))
      const key = `${page}:${size}`
      if (key===pending) return
      pending = key
      if (key===displayed) return
      try {
        let result = await fetchPage(page,size)
        const last = Math.max(1,Math.ceil(result.total/size))
        if (page>last) result = await fetchPage(last,size)
        if (pending!==key || !view.isConnected) return
        total = result.total
        displayed = `${result.page}:${size}`
        rows.replaceChildren(ledger(result.items,true))
        footer.replaceChildren(pagination(result,pageSizes,'auto'))
      } catch (error) {
        if (pending!==key || !view.isConnected) return
        pending = ''
        footer.replaceChildren(el('p',{role:'alert',class:'form-error'},error.message))
      }
    })
    observer.observe(rows)
  }
  async function list() {
    const scope = {'/my/requests':'mine','/my/work':'work'}[path]
    const statusChoices = {'':'전체',RECEIVED:states.RECEIVED,CLOSED:states.CLOSED,APPROVED:states.APPROVED,
      DEVELOPING:states.DEVELOPING,UAT:states.UAT,REJECTED:'반려처리'}
    const pageSizes = {10:'10건',50:'50건',100:'100건',auto:'화면에 맞춤'}
    const params = new URLSearchParams(query)
    const selection = query.get('page_size')
    const pageSize = Object.hasOwn(pageSizes,selection)?selection:'auto'
    const auto = pageSize==='auto'
    const page = Number(query.get('page'))
    const requestedPage = Number.isSafeInteger(page) && page>0?page:1
    params.delete('page')
    params.delete('page_size')
    if (scope) params.set('scope',scope)
    const fetchPage = (page,size) => api('/requests?'+new URLSearchParams([...params,['page',page],['page_size',size]]))
    const [result, catalog] = await Promise.all([fetchPage(auto?1:requestedPage,auto?1:pageSize),api('/master-data')])
    const names = {mine:'내 요청',work:'내 처리 업무'}
    const filter = disclosure('검색 조건',
      el('form',{class:'filter-form',method:'get',action:path},
        el('input',{type:'hidden',name:'page_size',value:pageSize}),
        el('div',{class:'toolbar filter-toolbar'},
          field('제목·번호','q',{value:query.get('q')||''}),
          field('유형','type',{choices:{'':'전체',...newTypeChoices()},value:query.get('type')||''}),
          field('상태','status',{choices:statusChoices,value:query.get('status')||''}),
          field('기관','organization_id',{choices:catalogChoices(catalog.organizations,'전체'),value:query.get('organization_id')||''})),
        el('div',{class:'toolbar filter-toolbar'},
          field('담당자명','assignee_name',{value:query.get('assignee_name')||''}),
          field('등록 시작일','from',{type:'date',value:query.get('from')||''}),
          field('등록 종료일','to',{type:'date',value:query.get('to')||''}),
          field('정렬','sort',{choices:{newest:'최신순',oldest:'오래된순',due:'기한순'},value:query.get('sort')||'newest'}),
          actions(button('적용'),a('초기화',path,{class:'button secondary'}),
            a(query.get('organization_id')?'기관 이력 CSV':'CSV 내보내기','/api/v1/requests/export?'+params,{class:'button secondary'})))))
    filter.open = !matchMedia('(max-width:700px), (max-height:600px)').matches
    const rows = el('div',{class:'request-list-rows'},ledger(result.items,true))
    const footer = el('div',{class:'request-list-footer'},pagination(result,pageSizes,pageSize))
    const view = el('div',{class:auto?'request-list request-list-fit':'request-list'},
      heading(names[scope] || '전체 요청',createLink()),panel(filter,rows,footer))
    if (auto && result.total) fitRequestList(view,rows,footer,fetchPage,result,requestedPage,pageSizes)
    return [view]
  }
  function catalogChoices(items,label) {
    return {'':label,...Object.fromEntries(items.map(item=>[item.id,item.name]))}
  }
  async function directoryItems() {
    const first = await api('/directory?page_size=100')
    const remaining = Array.from({length:Math.ceil(first.total/100)-1},(_,index)=>
      api('/directory?page_size=100&page='+(index+2)))
    return first.items.concat((await Promise.all(remaining)).flatMap(page=>page.items))
  }
  function newTypeChoices(exclude) {
    return Object.fromEntries(Object.values(types).filter(item=>!item.legacy && item.code!==exclude)
      .map(item=>[item.code,item.label]))
  }
  function intakeFields(kind,values={},enforce=true) {
    const nodes = new Map(types[kind].fields.map(({key,label,required,required_when:condition,control,choices})=>{
      const value = values[key]??''
      const suffix = required?' *':condition?' (변경 시 필수)':''
      return [key,field(label+suffix,key,{
        value:Array.isArray(value)?value.join(', '):value,required:enforce && required,type:control,
        choices:choices?{'':'선택',...choices}:undefined,full:control==='textarea',maxlength:20000
      })]
    }))
    for (const {key,required_when:condition} of types[kind].fields) {
      if (!condition || !enforce) continue
      const [[source,expected]] = Object.entries(condition)
      const choice = nodes.get(source).querySelector('select')
      const input = nodes.get(key).querySelector('[name]')
      const setRequired = () => { input.required = choice.value===expected }
      choice.addEventListener('change',setRequired)
      setRequired()
    }
    return [...nodes.values()]
  }
  function detailFields(keys,values={}) {
    return keys.split(' ').map(key=>{
      const value = values[key]??''
      if (key==='operation_kind') return field(detailLabels[key],key,{value,choices:{'':'선택',EXTRACT:'추출',UPDATE:'변경'}})
      return field(detailLabels[key],key,{value:Array.isArray(value)?value.join(', '):value,
        type:['estimate_md','processed_count'].includes(key)?'number':key.startsWith('date_')?'date':'text',
        min:['estimate_md','processed_count'].includes(key)?0:null,step:key==='estimate_md'?'0.01':null})
    })
  }
  function readDetails(data,keys,includeEmpty=false) {
    return Object.fromEntries(keys.split(' ').filter(key=>data.has(key) && (includeEmpty || data.get(key)!=='')).map(key=>{
      const value = data.get(key)
      if (key==='requested_fields') return [key,value.split(',').map(item=>item.trim()).filter(Boolean)]
      if (['estimate_md','processed_count'].includes(key)) return [key,Number(value)]
      return [key,value]
    }))
  }
  const referenceLink = (row,attrs={}) => a(row.request_no+' · '+row.title,'/requests/'+row.id,{class:'pre',...attrs})

  function referencePicker(parent) {
    const selected = new Map()
    const selectedList = el('ul',{class:'reference-list','aria-label':'선택한 참고 CSR',hidden:true})
    const resultList = el('ul',{class:'reference-list','aria-label':'참고 CSR 검색 결과',hidden:true})
    const feedback = el('p',{class:'muted',role:'status',hidden:true})
    const queryField = field('CSR 번호 또는 제목','reference_query',{type:'search'})
    const input = queryField.querySelector('input')
    const openReference = {target:'_blank',rel:'noopener'}
    let results = []
    const show = () => {
      selectedList.hidden = !selected.size && !parent
      selectedList.replaceChildren(
        ...(parent?[el('li',{},referenceLink(parent,openReference))]:[]),
        ...Array.from(selected.values(),row=>el('li',{},referenceLink(row,openReference),
          el('button',{type:'button',class:'secondary','aria-label':row.request_no+' 연결 제거',onclick() {
            selected.delete(row.id)
            show()
          }},'제거'))))
      const available = results.filter(row=>row.id!==parent?.id && !selected.has(row.id))
      resultList.hidden = !available.length
      resultList.replaceChildren(...available.map(row=>el('li',{},referenceLink(row,openReference),
        el('button',{type:'button',class:'secondary','aria-label':row.request_no+' 연결',onclick() {
          selected.set(row.id,row)
          show()
        }},'연결'))))
    }
    const searchButton = el('button',{type:'button',class:'secondary',onclick:search},'참고 CSR 찾기')
    async function search() {
      if (searchButton.disabled) return
      const term = input.value.trim()
      feedback.hidden = false
      if (!term) {
        feedback.textContent = 'CSR 번호 또는 제목을 입력하세요.'
        return
      }
      searchButton.disabled = true
      feedback.textContent = '검색 중입니다.'
      try {
        const result = await api('/requests?'+new URLSearchParams({q:term,page_size:'10'}))
        results = result.items
        feedback.textContent = results.length?'검색 결과에서 참고할 요청을 연결하세요.':'일치하는 요청이 없습니다.'
      } catch (error) {
        results = []
        feedback.textContent = error.message
      } finally {
        searchButton.disabled = false
        show()
      }
    }
    input.addEventListener('keydown',event=>{
      if (event.key==='Enter' && !event.isComposing) {
        event.preventDefault()
        search()
      }
    })
    show()
    return {
      content:el('section',{class:'reference-picker'},el('h2',{},'참고 CSR'),selectedList,
        el('div',{class:'toolbar reference-search'},queryField,searchButton),feedback,resultList),
      ids:()=>[...selected.keys()]
    }
  }

  async function newRequest() {
    const parentId = query.get('parent_id')
    const [catalog,parent] = await Promise.all([api('/master-data'),parentId?api('/requests/'+encodeURIComponent(parentId)):null])
    const choices = newTypeChoices()
    const typeField = field('요청 유형 *','type',{required:true,choices,value:query.get('type')||'NEW'})
    const dynamic = fields()
    const type = typeField.querySelector('select')
    const switchType = () => {
      const inputs=intakeFields(type.value)
      dynamic.classList.toggle('paired',inputs.length>4)
      dynamic.replaceChildren(...inputs)
      if (type.value==='DAT') {
        const start=dynamic.querySelector('[name=date_from]').closest('label')
        start.before(dynamic.querySelector('[name=recipient]').closest('label'))
      }
    }
    type.addEventListener('change',switchType)
    switchType()
    const references = referencePicker(parent)
    const picker=el('dialog',{class:'reference-dialog','aria-label':'참고 CSR'},
      references.content,actions(el('button',{type:'button',onclick:()=>picker.close()},'닫기')))
    const linkButton=el('button',{type:'button',class:'secondary','aria-haspopup':'dialog',onclick:()=>picker.showModal()})
    function updateCount() {
      const count=references.ids().length+(parent?1:0)
      linkButton.textContent=count?'참고 CSR ('+count+')':'참고 CSR 연결'
    }
    picker.addEventListener('close',updateCount)
    updateCount()
    const saveDraft = el('button',{class:'secondary',value:'draft',formnovalidate:true},'임시저장')
    const common=fields(typeField,
      field('대상 서비스 *','service_id',{choices:catalogChoices(catalog.services,'서비스 선택'),required:true}),
      field('제목 *','title',{maxlength:200,full:true,required:true}),
      field('요청 배경 및 내용 *','description',{type:'textarea',maxlength:20000,full:true,required:true}),
      field('연락 창구 *','contact_channel',{maxlength:200,required:true}),
      field('기관','organization_id',{choices:catalogChoices(catalog.organizations,'내부 업무')}),
      field('외부 티켓 또는 채널톡 ID','channel_ref',{maxlength:200}),
      field('희망 완료일 (서울)','desired_due_at',{type:'datetime-local'}),
      actions(field('긴급','urgent',{type:'checkbox'}),field('개인정보 포함','contains_personal_data',{type:'checkbox'})))
    const editor=form(async(data,submitter)=>{
      const result = await api('/requests','POST',{
        type:type.value,title:data.get('title'),description:data.get('description'),contact_channel:data.get('contact_channel'),
        organization_id:data.get('organization_id')||null,service_id:data.get('service_id')||null,
        contains_personal_data:data.has('contains_personal_data'),urgent:data.has('urgent'),
        channel_ref:data.get('channel_ref'),
        desired_due_at:data.get('desired_due_at')?data.get('desired_due_at')+':00+09:00':null,
        draft:submitter?.value==='draft',
        parent_id:parentId,reference_ids:references.ids(),details:readDetails(data,intake[type.value])
      })
      location.assign('/requests/'+result.id)
    },el('div',{class:'intake-columns'},
      el('section',{},el('h2',{},'기본 정보'),common),
      el('section',{},el('h2',{},'유형별 정보'),dynamic)),
      el('footer',{},linkButton,actions(saveDraft,button('제출'))))
    return [heading('요청 등록',el('small',{},'* 필수 입력')),el('div',{class:'panel intake'},editor),picker]
  }
  function disclosure(title,...children) {
    return el('details',{},el('summary',{},title),children)
  }
  function approvalStatus(status) {
    const columns = {request:'요청',approval:'승인',processing:'처리',confirmation:'최종확인 (요청자)'}
    const labels = {
      DRAFT:'임시저장',REQUESTED:'요청 완료',APPROVED:'승인 완료',REJECTED:'반려',NOT_REQUIRED:'해당 없음',
      PROCESSED:'처리 완료',IN_PROGRESS:'처리 중',UNRECORDED:'이력 없음',PENDING:'대기',READY:'확인 대기',
      CONFIRMED:'확인 완료',ON_HOLD:'보류',STOPPED:'종료',CANCELLED:'취소'
    }
    const time = value => {
      if (!value) return '—'
      const parts = Object.fromEntries(stageClock.formatToParts(new Date(value)).map(({type,value})=>[type,value]))
      return el('time',{datetime:value,title:dateLabel(value)},parts.month+'/'+parts.day+' '+parts.hour+':'+parts.minute)
    }
    const keys = Object.keys(columns)
    const line = (label,cells) => el('tr',{},el('th',{scope:'row'},label),keys.map(key=>el('td',{},cells(key))))
    return el('section',{class:'request-approval','aria-labelledby':'request-approval-title'},
      el('h2',{id:'request-approval-title'},'사내 결재 현황'),
      el('div',{class:'table-wrap',tabindex:0,role:'region','aria-labelledby':'request-approval-title'},
        el('table',{class:'approval-status'},el('thead',{},el('tr',{},['구분',...Object.values(columns)].map(label=>
          el('th',{scope:'col'},label)))),
        el('tbody',{},
          line('담당자',key=>status[key].actor_name||'—'),
          line('일시',key=>time(status[key].occurred_at)),
          line('상태',key=>el('span',{class:'pill phase-'+status[key].status.toLowerCase()},labels[status[key].status]))))))
  }
  function requestActions(row,update) {
    const editor = el('div',{class:'request-action-editor',hidden:true})
    const buttons = []
    function open(label,title,submit,input,handler) {
      const trigger = el('button',{type:'button',class:label==='승인'?'':'secondary',onclick:()=>{
        const cancel = el('button',{type:'button',class:'secondary',onclick:()=>{
          editor.hidden = true
          editor.replaceChildren()
          trigger.focus()
        }},'취소')
        editor.replaceChildren(panel(el('h2',{},title),form(handler,input,actions(button(submit),cancel))))
        editor.hidden = false
        input.querySelector('textarea').focus()
      }},label)
      buttons.push(trigger)
    }
    if (row.can_edit_description) open('수정','요청 내용 수정','저장',
      field('요청 내용','description',{type:'textarea',value:row.description,required:true,maxlength:20000}),
      data=>update('','PATCH',{description:data.get('description')}))
    const [gate] = row.approval_gates
    if (gate) {
      for (const [decision,label] of [['APPROVE','승인'],['REJECT','반려']]) {
        open(label,gates[gate],label,field(label+' 사유','reason',{type:'textarea',required:true,maxlength:2000}),
          data=>update('/approvals','POST',{gate,decision,scope_version:row.scope_version,reason:data.get('reason'),advance:true}))
      }
    }
    if (row.can_complete) buttons.push(form(()=>update('/complete','POST',{}),button('처리완료')))
    if (row.approval_status.can_confirm) buttons.push(form(()=>update('/confirm','POST',{}),button('최종확인')))
    return {buttons,editor}
  }
  async function deliveryView(id) {
    const data = await api('/requests/'+id+'/delivery-document')
    const details = data.details
    const label = value => Array.isArray(value)?value.join(', '):value==null || value===''?'—':String(value)
    const datedStage = stage => stage.occurred_at?[stage.actor_name,dateLabel(stage.occurred_at)].filter(Boolean).join(' · '):'—'
    const section = (title,entries) => el('section',{},el('h2',{},title),
      el('dl',{class:'delivery-fields'},entries.map(([key,value])=>
        el('div',{},el('dt',{},key),el('dd',{},label(value))))))
    const classification = {INTERNAL:'내부',RESTRICTED:'제한',SECRET:'기밀'}
    const operation = {EXTRACT:'추출',UPDATE:'변경'}
    return el('main',{class:'delivery-view',id:'main'},
      el('nav',{class:'document-actions actions','aria-label':'문서 작업'},
        a('요청 상세','/requests/'+id,{class:'button secondary'}),
        el('button',{type:'button',onclick:()=>window.print()},'인쇄')),
      el('article',{class:'panel delivery-document'},
        el('header',{},el('p',{},'HUSTATION CSR'),el('h1',{},'데이터 자료 전달서'),
          el('p',{},classification[data.classification],details.delivery_reference?.trim()?' · 전달 기록 있음':' · 작성본')),
        section('요청 정보',[
          ['CSR 번호',data.request_no],['기관',data.organization_name||'내부 업무'],['대상 서비스',data.service_name],
          ['처리 구분',operation[details.operation_kind]],['요청자 및 접수 일시',datedStage(data.request)],
          ['개인정보 포함',data.contains_personal_data?'예':'아니요']
        ]),
        section('자료 범위',[
          ['처리 목적',details.purpose],['대상 데이터 및 범위',details.target_scope],
          ['요청 필드',details.requested_fields],['조회 시작일',details.date_from],['조회 종료일',details.date_to],
          ['제공 대상',details.recipient]
        ]),
        section('결재·처리 및 전달 기록',[
          ['결재',({APPROVED:'승인',REJECTED:'반려'})[data.approval.status] || '대기'],
          ['결재자 및 일시',datedStage(data.approval)],['처리자 및 일시',datedStage(data.processing)],
          ['실제 처리 범위',details.actual_scope],['처리 건수',details.processed_count],
          ['검증 결과',details.verification_result],['전달 기록',details.delivery_reference]
        ])))
  }
  async function requestView(id,refresh=()=>location.reload()) {
    const endpoint='/requests/'+id
    const [row,comments,events,approvals,files,catalog] = await Promise.all(
      ['', '/comments','/events','/approvals','/attachments'].map(tail=>api(endpoint+tail+'?page_size=100')).concat(api('/master-data')))
    const version = {expected_version:row.version}
    const workflow = row.workflow_type
    const owned = row.requester_id===auth.user.id
    const assigned = row.assignee_id===auth.user.id
    const manager = auth.user.roles.some(role=>['PM','TECH_LEAD'].includes(role))
    const anyRole = names => names.some(role=>auth.user.roles.includes(role))
    const editable = !row.processing_completed_at && ['ACTIVE','HOLD','DRAFT'].includes(row.lifecycle)
      && !['DEPLOYED','CLOSED'].includes(row.status)
    const update = async(tail,method,data)=>{
      await api(endpoint+tail,method,{...version,...data})
      await refresh()
    }
    const display = (value) => Array.isArray(value)?value.join(', '):String(value)
    const requestType = kinds[row.type]
    const serviceName = row.service_name || '—'
    const pairs = [['기관',catalog.organizations.find(item=>item.id===row.organization_id)?.name||'내부 업무'],
      ['서비스',serviceName],['연락 창구',row.contact_channel],
      ['우선순위',row.priority],['위험도',row.risk],['확정 기한',dateLabel(row.committed_due_at)],
      ['희망 완료일',dateLabel(row.desired_due_at)],['외부 티켓',row.channel_ref],
      ['개인정보 포함',row.contains_personal_data?'예':'아니요'],['긴급',row.urgent?'예':'아니요']]
    const schema = Object.fromEntries(types[row.type].fields.map(item=>[item.key,item]))
    const typeFields = Object.entries(row.details).map(([key,value])=>[
      schema[key]?.label||detailLabels[key]||key,schema[key]?.choices?.[value]||display(value)])
    const details = el('table',{class:'request-details-table','aria-label':'요청 정보'},el('tbody',{},
      [...pairs,...typeFields].map(([label,value])=>el('tr',{},
        el('th',{scope:'row'},label),el('td',{class:'pre'},value||'—')))))
    const requested = panel(el('p',{class:'muted'},row.request_no),el('h2',{},'요청 내용'),el('p',{class:'pre'},row.description||'—'),details,
      row.legacy?disclosure('이전 원장 이력',el('p',{},row.legacy.source+' · '+row.legacy.reference+' · '+row.legacy.source_status),
        table(['일시','이력'],row.legacy.history.map(item=>[dateLabel(item.at),item.summary]))):null,
      row.parent_id?el('div',{class:'request-detail-links'},a('원 요청 보기','/requests/'+row.parent_id)):null)
    const references = row.references.length?panel(el('h2',{},'참고 CSR'),
      el('ul',{class:'reference-list'},row.references.map(reference=>el('li',{},referenceLink(reference))))):null
    const commentPanel = panel(el('h2',{},'댓글'),comments.items.map(item=>el('div',{class:'panel'},el('small',{},dateLabel(item.created_at)),el('p',{class:'pre'},item.body))),
      form(async data=>{await api(endpoint+'/comments','POST',{body:data.get('body')}); await refresh()},
        field('댓글 작성','body',{type:'textarea',required:true,maxlength:10000}),button('등록')))
    const attachments = panel(el('h2',{},'첨부파일'),files.items.length?el('ul',{},files.items.map(item=>el('li',{},
      actions(a(item.name,'/api/v1'+endpoint+'/attachments/'+item.id+'/download',{class:'pre'}),
        item.uploaded_by===auth.user.id || anyRole(['PM']) ? form(async()=>{
          await api(endpoint+'/attachments/'+item.id,'DELETE')
          await refresh()
        },button('삭제',true)):null)))):empty('등록된 파일이 없습니다.'),
      row.classification==='INTERNAL'?form(async data=>{await api(endpoint+'/attachments','POST',data);await refresh()},
        field('보안 검사 대상 파일','file',{type:'file',required:true,accept:'.pdf,.png,.jpg,.jpeg,.txt'}),button('파일 첨부',true)):null)
    const timeline = panel(disclosure('변경 이력',
      table(['일시','작업','상태','사유'],events.items.map(item=>[dateLabel(item.occurred_at),eventLabel(item.event_type),states[item.to_status]||'—',item.reason||'—']))))
    const controls = panel()
    if (row.transitions.length) controls.append(form(data=>update('/transition','POST',Object.fromEntries(data)),
      field('다음 상태','target_status',{choices:Object.fromEntries(row.transitions.map(value=>[value,states[value]]))}),
      field('상태 변경 기록','reason',{required:true}),button('상태 변경')))
    if (row.approval_waiting_for_evidence) controls.append(el('p',{class:'muted'},'기술 또는 권한 검토 증빙이 저장되면 결재할 수 있습니다.'))
    if (row.lifecycle==='DRAFT' && owned) controls.append(disclosure('임시저장 내용 수정',form(data=>{
      const patch=Object.fromEntries([...data.entries()].filter(([key])=>['title','description','contact_channel','service_id','organization_id'].includes(key) && data.get(key)!==String(row[key]??'')))
      const changes=readDetails(data,intake[row.type],true)
      const modified=Object.fromEntries(Object.entries(changes).filter(([key,value])=>
        JSON.stringify(value)!==JSON.stringify(row.details[key]??(Array.isArray(value)?[]:''))))
      if (Object.keys(modified).length) patch.details=modified
      return update('','PATCH',patch)
    },field('제목','title',{value:row.title}),field('내용','description',{type:'textarea',value:row.description}),
      field('연락 창구','contact_channel',{value:row.contact_channel}),
      field('기관','organization_id',{choices:catalogChoices(catalog.organizations,'내부 업무'),value:row.organization_id||''}),
      field('서비스','service_id',{choices:catalogChoices(catalog.services,'서비스 선택'),value:row.service_id||''}),
      fields(intakeFields(row.type,row.details,false)),button('저장',true))))
    const evidence = {
      CS:{CHECKING:'answer delivery_method',ANSWERED:'delivery_confirmed result_summary'},
      DEV:{TECH_REVIEW:'estimate_md impact scope',DEVELOPING:'test_result result_summary',DEV_DONE:'technical_verification',
        UAT:row.deployment_approved?'deployment_result':null,DEPLOYED:'stability_check result_summary'},
      DATA:{ACCESS_REVIEW:row.type==='DAT'?'scope privacy_review':'scope privacy_review rollback_plan',
        APPROVED:'processing_plan',DATA_PROCESSING:'processed_count actual_scope'}
    }
    const verifier = workflow==='DATA' && auth.user.id===row.verifier_id
    const evidenceKeys = workflow==='DATA' && row.status==='DATA_PROCESSING'
      ? verifier?'verification_result delivery_reference disposal_reference':assigned?evidence.DATA.DATA_PROCESSING:null
      : evidence[workflow][row.status]
    if (!row.processing_completed_at && ['ACTIVE','HOLD'].includes(row.lifecycle) && evidenceKeys
      && (assigned || manager || verifier || (workflow==='CS' && anyRole(['CS_AGENT'])))) {
      controls.append(disclosure('처리·검토 증빙',form(data=>update('','PATCH',{details:readDetails(data,evidenceKeys)}),
        fields(detailFields(evidenceKeys,row.details)),button('증빙 저장',true))))
    }
    if (editable && row.lifecycle!=='DRAFT' && (manager || (workflow==='CS' && anyRole(['CS_AGENT'])))) {
      const directory = await directoryItems()
      const names = catalogChoices(directory,'지정하지 않음')
      const due = row.committed_due_at ? new Date(Date.parse(row.committed_due_at)+9*3600000).toISOString().slice(0,16) : ''
      controls.append(disclosure('담당자와 일정',form(data=>{
        const payload=Object.fromEntries(data)
        if (payload.committed_due_at) payload.committed_due_at += ':00+09:00'
        return update('/assign','POST',payload)
      },field('담당자','assignee_id',{choices:names,value:row.assignee_id||''}),
      fields(field(workflow==='DATA'?'지정 승인자':workflow==='CS'?'문의 승인자 (CTO)':'개발·배포 결재자 (CTO)','approver_id',{
        choices:workflow==='DATA'?names:catalogChoices(directory.filter(item=>item.roles.includes('CTO')),'CTO 역할 및 접근 권한 사용'),
        value:row.approver_id||''
      }),workflow==='CS'?null:field(workflow==='DATA'?'검증자':'현업 검수자 (BO)','verifier_id',{
          choices:workflow==='DATA'?names:catalogChoices(directory.filter(item=>item.roles.includes('BO')),'BO 역할 및 접근 권한 사용'),
          value:row.verifier_id||''
        })),
      field('확정 기한 (서울)','committed_due_at',{type:'datetime-local',value:due}),manager?field('우선순위','priority',{value:row.priority,choices:{P0:'P0',P1:'P1',P2:'P2',P3:'P3',P4:'P4'}}):null,
      button('배정 저장',true))))
      if (manager) controls.append(disclosure('개별 접근 권한',form(data=>update('/acl','PUT',{user_ids:data.get('user_ids').split(',').map(value=>value.trim()).filter(Boolean)}),
        field('허용할 사용자 ID (쉼표 구분, 전체 교체)','user_ids',{value:row.acl_user_ids.join(', ')}),button('권한 저장',true))))
    }
    if (editable && !manager && ['ACTIVE','HOLD'].includes(row.lifecycle) && row.status!=='DATA_PROCESSING' && anyRole(['CTO'])) {
      controls.append(disclosure('우선순위',form(data=>update('/assign','POST',Object.fromEntries(data)),
        field('우선순위','priority',{value:row.priority,choices:{P0:'P0',P1:'P1',P2:'P2',P3:'P3',P4:'P4'}}),
        button('우선순위 저장',true))))
    }
    if (row.lifecycle==='DRAFT' && owned) controls.append(form(()=>update('/submit','POST',{}),button('임시저장 제출')))
    if (editable && anyRole(['PM']) && row.lifecycle!=='DRAFT' && ['RECEIVED','CHECKING','TECH_REVIEW','ACCESS_REVIEW'].includes(row.status)) {
      const choice=field('변경 유형','type',{choices:newTypeChoices(row.type)})
      const select=choice.querySelector('select')
      const dynamic=fields()
      const redraw=()=>dynamic.replaceChildren(...intakeFields(select.value))
      select.addEventListener('change',redraw)
      redraw()
      controls.append(disclosure('유형 변경',form(data=>update('/reclassify','POST',{type:select.value,reason:data.get('reason'),details:readDetails(data,intake[select.value])}),
        choice,dynamic,field('변경 사유','reason',{required:true}),button('유형 변경',true))))
    }
    const delivery = workflow==='DATA'?a('자료 전달서','/requests/'+id+'/data-delivery',{class:'button secondary'}):null
    const approvalHistory = panel(el('h2',{},'결재 이력'),table(['단계','결정','사유','처리 시각'],approvals.items.map(item=>[
      gates[item.gate],item.invalidated_at?'무효':item.decision==='APPROVE'?'승인':'반려',item.reason,dateLabel(item.decided_at)])))
    const {buttons,editor} = requestActions(row,update)
    const content = [editor,el('div',{class:'request-detail-header'},heading(row.title||'임시저장 요청',delivery),
      approvalStatus(row.approval_status)),
      el('p',{class:'request-detail-summary'},requestType+' / '+serviceName),
      el('div',{class:'split'},el('div',{},requested,references),
        el('div',{},approvalHistory,controls.childElementCount?controls:null,attachments,commentPanel,timeline))]
    return {buttons,content}
  }
  function eventLabel(value) {
    return {CREATED:'등록',TRANSITION:'상태 변경',UPDATED:'내용 수정',ASSIGNED:'담당자 배정',REASSIGNED:'재배정',
      APPROVAL_APPROVE:'승인',APPROVAL_REJECT:'반려',DATA_PROCESSED:'데이터 처리 결과 기록',PROCESSING_COMPLETED:'처리완료',FINAL_CONFIRMED:'요청자 최종 확인',
      COMMENTED:'댓글 등록',ATTACHED:'첨부 등록',LEGACY_IMPORTED:'이전 원장 이관',
      ATTACHMENT_DELETED:'첨부 삭제',SUBMITTED:'제출',ACL_UPDATED:'접근 권한 변경',RECLASSIFIED:'유형 변경',
      LIFECYCLE_HOLD:'보류',LIFECYCLE_ACTIVE:'재개',LIFECYCLE_CANCELLED:'취소',LIFECYCLE_REJECTED:'반려'}[value]||value
  }
  async function approvalsView() {
    const decided = query.get('view')==='decided'
    const result = await api('/approvals/'+(decided?'decided':'pending')+'?'+query)
    const headers = ['요청번호','제목','결재 단계',decided?'결정':'상태']
    if (decided) headers.push('처리 시각')
    const rows = result.items.map(row=>{
      const status = row.invalidated_at?'무효':row.decision==='APPROVE'?'승인':'반려'
      const cells = [row.request_no,requestLink(row.title,row.id),gates[row.gate],pill(decided?status:statusLabel(row))]
      if (decided) cells.push(dateLabel(row.decided_at))
      return cells
    })
    return [heading('승인함'),panel(
      el('nav',{class:'toolbar','aria-label':'승인함 분류'},
        a('결재 대기','/approvals',{'aria-current':!decided?'page':null,class:'button secondary'}),
        a('처리한 결재','/approvals?view=decided',{'aria-current':decided?'page':null,class:'button secondary'})),
      table(headers,rows),pagination(result))]
  }
  async function notifications() {
    const result=await api('/notifications?'+query)
    return [heading('알림'),panel(table(['일시','알림','읽음'],result.items.map(item=>[
      dateLabel(item.created_at),requestLink(item.safe_message,item.request_id),item.read_at?'읽음':form(async()=>{
        await api('/notifications/'+item.id+'/read','POST',{})
        location.reload()
      },button('읽음 처리',true))
    ])),pagination(result))]
  }
  function showLinks(container, users) {
    container.replaceChildren(el('div',{class:'banner',role:'status'},el('p',{},'계정별 일회용 링크를 사내 채널로 전달하세요.'),
      users.map(user=>el('p',{class:'pre'},user.email?user.email+' · ':null,a(user.link,user.link,{rel:'noreferrer'})))))
  }
  async function usersView() {
    const [result,catalog,delivery] = await Promise.all([api('/admin/users?'+query),api('/master-data'),api('/admin/account-delivery?page_size=100')])
    const links=el('div',{})
    const choices=catalogChoices(catalog.departments,'부서 미지정')
    const active=catalogChoices(result.items.filter(item=>item.status==='ACTIVE'),'대체 담당자 선택 (필요 시)')
    const invitation=form(async(data,_,node)=>{
      const values=Object.fromEntries(data)
      values.roles=data.getAll('roles')
      showLinks(links,[await api('/admin/users','POST',values)])
      node.reset()
    },fields(field('이메일','email',{type:'email',required:true}),field('이름','name',{required:true}),field('사번','employee_no'),
      field('부서','department_id',{choices}),field('기본 역할','roles',{choices:{REQUESTER:roles.REQUESTER,CS_AGENT:roles.CS_AGENT,PM:roles.PM,BO:roles.BO,TECH_LEAD:roles.TECH_LEAD,DEVELOPER:roles.DEVELOPER}})),
      button('초대 링크 생성'))
    const preview=el('div',{})
    const template='employee_no,email,name,department_code,roles\nE001,user@example.test,가상 사용자,OPS,REQUESTER\n'
    const imports=form(async data=>{
      const result=await api('/admin/user-imports/preview','POST',data)
      if (!result.id) throw new Error(Object.entries(result.field_errors).map(([number,error])=>number+'행 '+error).join('\n'))
      preview.replaceChildren(el('p',{role:'status'},result.total_count+'행 검증 완료'),
        form(async()=>{
          const response=await api('/admin/user-imports/'+result.id+'/commit','POST',{file_hash:result.file_hash})
          showLinks(links,response.users)
          preview.replaceChildren(el('p',{role:'status'},response.users.length+'개 계정을 등록했습니다.'))
        },button('일괄 등록 확정')))
    },field('CSV 또는 XLSX','file',{type:'file',required:true,accept:'.csv,.xlsx'}),actions(button('미리보기'),a('CSV 템플릿',URL.createObjectURL(new Blob(['\ufeff',template],{type:'text/csv'})),{download:'users-template.csv'})))
    function accountOptions(user) {
      const endpoint='/admin/users/'+user.id
      const update=async(tail,method,data)=>{await api(endpoint+tail,method,data);location.reload()}
      return disclosure('계정 관리',form(data=>update('','PATCH',Object.fromEntries(data)),
        fields(field('이름','name',{value:user.name,required:true}),field('부서','department_id',{choices,value:user.department_id||''})),button('프로필 저장',true)),
      form(data=>update('/roles','PUT',{roles:data.getAll('roles')}),
        fields(Object.entries(roles).map(([value,label])=>el('label',{class:'field checkbox-field'},label,
          el('input',{type:'checkbox',name:'roles',value,checked:user.roles.includes(value)})))),
        button('역할 저장',true)),
      form(data=>update('/departments','PUT',{department_ids:data.getAll('department_ids')}),
        fields(catalog.departments.map(department=>el('label',{class:'field checkbox-field'},department.name,
          el('input',{type:'checkbox',name:'department_ids',value:department.id,checked:user.department_access?.includes(department.id)})))),
        button('조회 가능 부서 전체 저장',true)),
      user.status==='INVITED'?actions(
        form(async()=>showLinks(links,[{email:user.email,...await api(endpoint+'/reinvite','POST',{})}]),button('링크 재발급',true)),
        form(async()=>{await api(endpoint+'/email-invite','POST',{});location.reload()},button('SMTP 발송 등록',true))):null,
      user.status!=='DISABLED' && user.id!==auth.user.id?form(data=>update('/disable','POST',Object.fromEntries(data)),
        field('미완료 업무 대체 담당자','replacement_id',{choices:active}),button('비활성화',true)):null)
    }
    return [heading('사용자 관리'),el('div',{class:'split'},panel(el('h2',{},'개별 등록'),invitation),
      panel(el('h2',{},'일괄 등록'),imports,preview)),links,
      panel(el('h2',{},'사용자'),table(['이메일','이름','역할','상태','관리'],result.items.map(user=>[
        user.email,user.name,user.roles.map(role=>roles[role]).join(' · '),pill(states[user.status]),accountOptions(user)
      ])),pagination(result)),
      panel(el('h2',{},'계정 통보 상태'),table(['이메일','유형','상태','발송 관리'],delivery.items.map(job=>[
        job.email,job.kind==='activate'?'활성화':'재설정',({PENDING:'대기',SENDING:'발송 중',FAILED:'실패',SENT:'발송 완료',MANUAL:'직접 통보',CANCELLED:'취소'})[job.status],
        ['FAILED','PENDING'].includes(job.status)?actions(form(async()=>{
          const result=await api('/admin/account-delivery/'+job.id+'/manual','POST',{})
          showLinks(links,[{email:job.email,...result}])
        },button('직접 통보 링크',true)),job.status==='FAILED'?form(async()=>{
          await api('/admin/account-delivery/'+job.id+'/retry','POST',{})
          location.reload()
        },button('발송 재시도',true)):null):'—'
      ])))]
  }
  async function masterView() {
    query.set('page_size','10')
    const endpoint='/admin/services'
    const result=await api(endpoint+'?'+query)
    function popup(title,content,submit,save,danger=false) {
      const dialog=el('dialog',{class:'service-dialog','aria-labelledby':'service-title'},
        el('h2',{id:'service-title'},title),
        form(save,content,actions(
          el('button',{type:'button',class:'secondary',autofocus:danger,onclick:()=>dialog.close()},'취소'),
          el('button',{type:'submit',class:danger?'danger':null},submit))))
      dialog.addEventListener('close',()=>dialog.remove())
      root.append(dialog)
      dialog.showModal()
    }
    function edit(item) {
      popup(item?'서비스 수정':'서비스 등록',[
        field('서비스 코드','code',{required:true,readonly:!!item,value:item?.code,maxlength:80}),
        field('서비스명','name',{required:true,value:item?.name,maxlength:100,autofocus:!!item}),
        field('활성','active',{type:'checkbox',value:item?Boolean(item.active):true})
      ],item?'저장':'등록',async data=>{
        const values={name:data.get('name'),active:data.has('active')}
        if (item) await api(endpoint+'/'+item.id,'PATCH',values)
        else await api(endpoint,'POST',{...values,code:data.get('code')})
        location.reload()
      })
    }
    const selected=()=>result.items.filter((_,index)=>checks[index].checked)
    function sync() {
      const count=selected().length
      all.checked=count===checks.length
      all.indeterminate=count>0 && !all.checked
      remove.disabled=!count
      remove.textContent=count?'선택 삭제 ('+count+')':'선택 삭제'
    }
    const checks=result.items.map(item=>el('input',{type:'checkbox','aria-label':item.name+' 선택',onchange:sync}))
    const all=el('input',{type:'checkbox','aria-label':'현재 페이지 전체 선택',onchange:()=>{
      checks.forEach(check=>check.checked=all.checked)
      sync()
    }})
    const remove=el('button',{class:'secondary danger',disabled:true,onclick:()=>{
      const items=selected()
      popup('서비스 '+items.length+'건을 삭제할까요?',[
        el('ul',{},items.map(item=>el('li',{},item.name+' ('+item.code+')'))),
        el('p',{},'기존 요청 이력은 유지됩니다. 삭제한 서비스 코드는 다시 사용할 수 없습니다.')
      ],'삭제',async()=>{
        await api(endpoint+'/bulk-delete','POST',{ids:items.map(item=>item.id)})
        const last=Math.max(1,Math.ceil((result.total-items.length)/result.page_size))
        if (result.page>last) query.set('page',last)
        location.assign(path+'?'+query)
      },true)
    }},'선택 삭제')
    return [heading('기준정보관리'),el('section',{class:'panel admin-list service-list'},
      el('div',{class:'toolbar'},el('h2',{},'서비스 ',el('small',{},'총 '+result.total+'건')),
        actions(remove,el('button',{onclick:()=>edit()},'서비스 등록'))),
      table([all,'서비스 코드','서비스명','상태','관리'],result.items.map((item,index)=>[
        checks[index],item.code,item.name,pill(item.active?'활성':'비활성'),
        el('button',{class:'secondary','aria-label':item.name+' 수정',onclick:()=>edit(item)},'수정')
      ])),pagination(result))]
  }
  async function audits() {
    const sizes={10:'10건',50:'50건',100:'100건'}
    if (!Object.hasOwn(sizes,query.get('page_size'))) query.set('page_size','10')
    const params=new URLSearchParams(query)
    params.set('scope','csr')
    const result=await api('/admin/audit-logs?'+params)
    function auditRow(item) {
      const time=dateLabel(item.occurred_at)
      const action=item.action==='REQUEST_FINAL_CONFIRMED'?'CSR 완료':'CSR 등록'
      const actor=item.actor_name||'—'
      function showDetails() {
        const fields=[['일시',time],['작업',action],['작업자',actor],['대상',item.request_no],
          ['사용자 ID',item.actor_id],['대상 ID',item.resource_id],['추적 ID',item.correlation_id]]
        const dialog=el('dialog',{class:'audit-dialog','aria-labelledby':'audit-title'},
          el('h2',{id:'audit-title'},'감사로그 상세'),
          el('dl',{},fields.map(([label,value])=>[el('dt',{},label),el('dd',{},value||'—')])),
          actions(el('button',{type:'button',autofocus:true,onclick:()=>dialog.close()},'닫기')))
        dialog.addEventListener('close',()=>dialog.remove(),{once:true})
        root.append(dialog)
        dialog.showModal()
      }
      return [time,action,el('span',{title:actor},actor),item.request_no,
        el('button',{class:'secondary','aria-haspopup':'dialog',onclick:showDetails},'보기')]
    }
    return [heading('감사로그',el('span',{class:'muted'},'총 '+result.total+'건')),
      el('section',{class:'panel admin-list audit-list'},
        table(['일시','작업','작업자','대상','상세'],result.items.map(auditRow)),pagination(result,sizes))]
  }
  async function slackDelivery() {
    const result = await api('/admin/slack-delivery?'+query)
    const labels = {PENDING:'대기',SENDING:'발송 중',SENT:'발송 완료',FAILED:'실패',CANCELLED:'취소'}
    const messages = {REQUESTED:'결재 요청',APPROVE:'승인 완료',REJECT:'반려'}
    return [heading('Slack 발송'),panel(el('p',{role:'status'},result.configured?'웹훅 설정됨':'웹훅 설정 필요'),
      table(['등록 시각','이벤트','상태','시도','실패 코드','관리'],result.items.map(item=>[
        dateLabel(item.created_at),messages[item.kind],pill(labels[item.status]),String(item.attempts),item.last_error||'—',
        item.status==='FAILED' && result.configured?form(async()=>{
          await api('/admin/slack-delivery/'+item.id+'/retry','POST',{})
          location.reload()
        },button('다시 발송',true)):'—'
      ])),pagination(result))]
  }
  async function main() {
    if (['/login','/activate','/reset-password'].includes(path)) {
      login()
      return
    }
    try {
      auth = await api('/auth/me')
      const delivery = path.match(/^\/requests\/([a-f0-9-]+)\/data-delivery$/)
      if (delivery) {
        root.replaceChildren(await deliveryView(delivery[1]))
        return
      }
      const schema = await api('/request-types')
      types = Object.fromEntries(schema.items.map(item=>[item.code,item]))
      kinds = Object.fromEntries(schema.items.map(item=>[item.code,item.label]))
      intake = Object.fromEntries(schema.items.map(item=>[item.code,item.fields.map(({key})=>key).join(' ')]))
      const views={'/dashboard':dashboard,'/requests':list,'/my/requests':list,'/my/work':list,'/requests/new':newRequest,
        '/approvals':approvalsView,'/notifications':notifications,'/admin/users':usersView,
        '/admin/master-data':masterView,'/admin/audit':audits,'/admin/slack-delivery':slackDelivery}
      const request = path.match(/^\/requests\/([a-f0-9-]+)$/)
      currentView = views[path]
      if (request) {
        const {buttons,content} = await requestView(request[1])
        shell([buttons.length?el('div',{class:'actions request-action-buttons request-page-actions'},buttons):null,...content])
      } else {
        shell(currentView?await currentView():[heading('페이지를 찾을 수 없습니다.'),a('대시보드','/dashboard')])
      }
    } catch (error) {
      if (error.status===401) location.replace('/login?next='+encodeURIComponent(path+location.search+location.hash))
      else if (auth) shell([heading('화면을 열 수 없습니다.'),el('p',{role:'alert'},error.message)])
      else root.replaceChildren(el('main',{id:'main'},heading('접속 오류'),el('p',{role:'alert'},error.message)))
    }
  }
  main()
}
