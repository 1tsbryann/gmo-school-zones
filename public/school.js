'use strict'
const $ = id => document.getElementById(id)
const repository = 'https://github.com/1tsbryann/gmo-school-zones'
const format = value => Number(value ?? 0).toLocaleString('en-US')
const countLabel = (n, name) => format(n) + ' ' + name + (n === 1 ? '' : 's')
const calendar = day => day ? new Date(day * 86400000).toISOString().slice(0, 10) : 'No successful check'
const eventTime = stamp => new Date(stamp).toLocaleString('en-US', {
  month:'short', day:'numeric', year:'numeric', hour:'numeric', minute:'2-digit', timeZone:'UTC'
}) + ' UTC'
const now = Math.floor(Date.now() / 86400000)
const svgNS = 'http://www.w3.org/2000/svg'
let report, states, mapVersion = 0, cached = {}, colors = [], filter = 'US'
const number = (scope, key) => report.coverage[scope]?.[key] ?? 0
const label = scope => scope === 'US' ? 'United States' : (states[scope] || report.names[scope] || scope)

function node(tag, text, host, cls) {
  const result = document.createElement(tag)
  if (text !== null) result.textContent = text
  if (cls) result.className = cls
  if (host) host.appendChild(result)
  return result
}
function link(host, text, href) {
  const a = node('a', text, host)
  a.href = href
  return a
}
function warning(text) {
  $('warning').hidden = false
  $('warning').textContent = text
}
async function read(path) {
  const response = await fetch(path, {credentials:'omit'})
  if (!response.ok) throw new Error('Data unavailable')
  return response.json()
}
function options(element, items, start, value = '') {
  const menu = $(element)
  menu.replaceChildren(new Option(start, value))
  for (const key of items.sort((a,b) => label(a).localeCompare(label(b), 'en-US'))) {
    menu.add(new Option(label(key), key))
  }
  menu.disabled = !items.length
}
function chooseState(key) {
  filter = key
  $('state').value = key
  const counties = Object.keys(report.names).filter(code => code.slice(0,2) === report.codes[filter])
  options('county',counties,'All counties')
  $('back').hidden = key === 'US'
  $('reset').disabled = key === 'US'
  detail()
  draw(key)
}
function chooseCounty(key) {
  $('county').value = key
  for (const outline of $('map').querySelectorAll('path')) {
    outline.classList.toggle('chosen', outline.dataset.scope === key)
  }
  detail()
  hint()
}
function detail() {
  const scope = $('county').value || filter
  schoolAudit(scope)
  const data = report.coverage[scope] ?? {}
  const n = key => data[key] || 0
  $('locationLabel').textContent = scope === 'US' ? 'National coverage' :
    (scope.length === 2 ? 'State coverage' : label(filter) + ' · County coverage')
  $('scope').textContent = label(scope)
  $('mainCount').textContent = format(n('traces'))
  const present = report.states.filter(s => number(s,'traces') > 0)
  const footprint = present.filter(s => s !== 'DC').length
  $('spread').textContent = scope === 'US' ?
    'Road traces in '+countLabel(footprint,'state')+(present.includes('DC') ? ' and D.C.' : '') :
    'Road traces in this area'
  $('summaryNote').textContent = n('traces') ?
    (n('speed') ? 'Verified speeds apply only to supported approaches. A restriction may be inactive.' :
      'No verified school speed is available in these records. Cautions are advisory.') :
    'This release has no accepted road traces in this area. Local school zones may still exist.'
  $('breakdown').replaceChildren()
  for (const [title,key] of [
    ['Agency-designated traces','designated'], ['Inferred cautions','inferred'],
    ['Community cautions','community'], ['Verified speed traces','speed'],
    ['Usable schedules','scheduled'], ['Generic alerts','generic']
  ]) {
    const div=node('div',null,$('breakdown'))
    node('dt',title,div)
    node('dd',format(n(key)),div)
  }
  $('local').textContent = label(scope) + ' · Evidence'
  $('details').replaceChildren()
  const fact = (name,value,notes) => {
    const div = node('div',null,$('details'))
    node('h3',name,div)
    node('b',value,div)
    node('small',notes,div)
  }
  fact('Public school records',data.schools === undefined ? 'Unavailable' : format(n('schools')),
     n('schoolExceptions') ? countLabel(n('schoolExceptions'),'state discrepancy').replace('discrepancys','discrepancies') + ' excluded' : 'NCES · 2024–25')
  fact('Named school roads',format(n('names')),'Agency designations by county')
  fact('Source observations',format(n('observations')),'Distinct supporting records')
  fact('Trace miles',Number(n('metres')/1609.344).toLocaleString('en-US',{maximumFractionDigits:1}),'Overlaps can remain')
  fact('Directed approaches',format(n('approaches')),format(n('verifiedApproaches'))+' with verified speeds')
  fact('Conditional speeds',format(n('conditional')),format(n('flashing'))+' depend on flashing lights')
  fact('Listed conditions',format(n('listed')),'Published times or conditions')
  fact('Permanent speeds', format(n('permanent')), 'Apply at all hours, no calendar needed')
  fact('Schedule completeness',n('conditional') ? (100*n('scheduled')/n('conditional')).toFixed(1)+'%' : '—',
    format(n('scheduled'))+' of '+format(n('conditional'))+' conditional speeds')
  coverage(scope)
}
function measure() { return $('measure').value }
function hint(scope) {
  const key = scope || $('county').value
  $('hover').textContent = key ?
    label(key) + ' · ' + format(number(key,measure())) + ' ' + $('measure').selectedOptions[0].text.toLowerCase() :
    (filter === 'US' ? 'Select a state to see its counties' : 'Select a county to inspect coverage')
}
function shade(n) {
  if (!n) return 't0'
  if (n <= colors[0]) return 't1'
  if (n <= colors[1]) return 't2'
  if (n <= colors[2]) return 't3'
  return 't4'
}
async function draw(code) {
  const gen = ++mapVersion
  const svg = $('map')
  svg.setAttribute('aria-busy','true')
  try {
    const geo = cached[code] ??= await read('areas/'+code+'.json')
    if (gen !== mapVersion) return
    const counts = Object.keys(geo).map(s => number(s,measure())).filter(Boolean).sort((a,b)=>a-b)
    colors = [.25,.5,.75].map(p => counts[Math.floor((counts.length-1)*p)] || 0)
    $('max').textContent = format(counts.at(-1))+' max'
    svg.replaceChildren()
    svg.setAttribute('aria-label',code === 'US' ? 'State coverage' : label(code)+' county coverage')
    const kind = $('measure').selectedOptions[0].text.toLowerCase()
    for (const [target,d] of Object.entries(geo)) {
      const value = number(target,measure())
      const title = label(target)+' · '+format(value)+' '+kind
      const path = document.createElementNS(svgNS,'path')
      path.setAttribute('d',d)
      path.dataset.scope=target
      path.setAttribute('class',shade(value))
      path.classList.toggle('chosen', $('county').value===target)
      path.setAttribute('role','button')
      path.setAttribute('tabindex',code === 'US' ? '0' : '-1')
      path.setAttribute('aria-label',title)
      const description=document.createElementNS(svgNS,'title')
      description.textContent=title
      path.appendChild(description)
      const select = () => code === 'US' ? chooseState(target) : chooseCounty(target)
      path.addEventListener('click',select)
      path.addEventListener('pointerenter',()=>hint(target))
      path.addEventListener('pointerleave',()=>hint())
      path.addEventListener('focus',()=>hint(target))
      path.addEventListener('blur',()=>hint())
      path.addEventListener('keydown',e=>{
        if (e.key === 'Enter' || e.key === ' ') {
          e.preventDefault()
          select()
          $('county').focus()
        }
      })
      svg.appendChild(path)
    }
    hint()
  } catch {
    if (gen === mapVersion) {
      svg.replaceChildren()
      $('hover').textContent='Map unavailable. Use the state and county menus.'
    }
  } finally {
    if (gen === mapVersion) svg.removeAttribute('aria-busy')
  }
}
function packages() {
  const rev = 'db-'+report.revision
  const url = repository + '/releases/download/' + rev + '/'
  $('version').textContent = rev
  $('revision').textContent = '· '+report.commit.slice(0,10)
  $('release').href = repository+'/releases/tag/'+rev
  $('manifest').href = url+'manifest.json'
  let change = 'First published edition.'
  if (report.prior) {
    const delta = key => (number('US',key) - (report.prior[key] || 0)).toLocaleString('en-US',{signDisplay:'always'})
    change = 'Since db-'+report.previous+' · '+delta('traces')+' traces · '+delta('speed')+' verified speed traces · '+delta('scheduled')+' schedules.'
  }
  $('previous').textContent = 'Published '+eventTime(report.published)+'. '+change
  const titles = {'open-fl':'Florida','open-east':'Eastern states','open-west':'Western & central','community-us':'U.S. community'}
  for (const [key,title] of Object.entries(titles)) {
    const packet=report.assets[key]
    const tile=node('div',null,$('packages'))
    node('h3',title,tile)
    node('p',countLabel(packet.count,'trace'),tile)
    node('small','Edition '+packet.sequence,tile)
    node('small','Issued '+calendar(packet.issued),tile)
    link(tile,'Signed ↓',url+key+'-'+packet.sequence+'.gmozones').setAttribute('aria-label','Download signed '+title)
    link(tile,'JSON ↓',url+key+'.json.gz').setAttribute('aria-label','Download '+title+' JSON')
  }
}
function issue(source) {
  if (source.error) return source.error
  if (!source.success || now > source.success + source.interval+3) return 'Check overdue'
  if (source.drift) return 'Schema difference'
  if (source.holds) return countLabel(source.holds,'change')
  return ''
}
function sourceTable() {
  const filterText=$('filter').value.trim().toLowerCase()
  const target=$('sources')
  target.replaceChildren()
  for (const src of report.sources.filter(x=>x.label.toLowerCase().includes(filterText))) {
    const problem=issue(src)
    if (!problem && $('issues').checked) continue
    const tr=node('tr',null,target)
    const title=node('td',null,tr)
    link(title,src.label,src.url)
    if (src.backup) {
      const backup=src.backup
      const detail=node('p',null,title)
      link(detail,backup.label,backup.url)
      detail.append(document.createTextNode(backup.usable ?
        ' · '+countLabel(backup.sites.length,'possible school match')+' · checked '+calendar(backup.success)+
        '. This reference cannot establish current enforcement.' : ' · needs review.'))
    }
    if (src.retryDay) node('p','Primary check eligible again '+calendar(src.retryDay)+'.',title)
    if (src.intake) {
      const details=node('details',null,title,'disposition')
      node('summary',format(src.intake.used)+' of '+format(src.seen)+' observations used',details)
      const list=node('ul',null,details)
      for (const [reason,n] of Object.entries(src.detail).sort((a,b)=>b[1]-a[1])) {
        node('li',format(n)+' '+reason,list)
      }
      if (src.added!==null) node('p',format(src.added)+' new IDs and '+format(src.disappeared)+' missing IDs at last comparison.',details)
    }
    node('td',calendar(src.success),tr)
    node('td',countLabel(src.interval,'day'),tr)
    node('td',src.seen===null?'—':format(src.seen),tr)
    node('span',problem || 'Checked',node('td',null,tr),'tag '+(problem?'issue-tag':'ok'))
  }
  if (!target.childElementCount) node('td','No matching sources',node('tr',null,target)).colSpan=5
}
function health() {
  const late = Date.now()-Date.parse(report.checked) > 72*3600000
  const expired = now>report.valid
  const issues = report.sources.filter(issue)
  $('run').href = repository+'/actions/runs/'+report.run
  $('status').textContent = expired?'Index expired':late?'Update overdue':
    issues.length ? countLabel(issues.length,'source issue') : 'Collection current'
  $('status').classList.toggle('issue',expired || late || issues.length>0)
  $('last').textContent='Last verified download '+eventTime(report.checked)+'. Index valid through '+calendar(report.valid)+'.'
  if (late || expired) warning('This report may be stale. Review the latest action run before relying on these records.')
  for (const [title,total] of [['failed checks',report.errors],['held records',report.held],
    ['traces removed since prior release',report.removed || 0],['duplicate traces removed',report.duplicates],['speed conflicts',report.collisions]]) {
    const chip=node('span',null,$('review'))
    node('strong',format(total)+' ',chip)
    chip.append(document.createTextNode(title))
  }
  if (report.discovery) {
    const added=report.discovery.new.length, changed=report.discovery.changed.length
    $('discovery').textContent='Weekly catalog scan found '+format(added)+' newly listed and '+format(changed)+
      ' updated items compared with the last scan. These are leads for review. They add no road coverage on their own.'
  }
  if (report.approachChecks) $('discovery').textContent+=' '+format(report.approachChecks)+
    ' agency-listed school approaches cross-checked by street and school. '+format(report.approachHolds)+
    ' need review. A match cannot confirm a camera, travel direction, speed or current activation.'
  const agency = report.sources.filter(x=>x.intake)
  if (agency.length) {
    const rows = agency.reduce((n,src)=>n+src.seen,0)
    const used = agency.reduce((n,src)=>n+(src.intake.used||0),0)
    $('balance').textContent=format(used)+' of '+format(rows)+' checked agency observations support published traces. Expand an agency for the breakdown. A trace may depend on several signs, and one sign can support several traces.'
  }
  $('filter').addEventListener('input',sourceTable)
  $('issues').addEventListener('change',sourceTable)
  sourceTable()
}
async function start() {
  [report,states] = await Promise.all([read('report.json'),read('areas/names.json')])
  options('state',Object.keys(states),'United States','US')
  $('state').addEventListener('change',e=>chooseState(e.target.value))
  $('county').addEventListener('change',e=>chooseCounty(e.target.value))
  $('measure').addEventListener('change',()=>draw(filter))
  for (const id of ['back','reset']) $(id).addEventListener('click',()=>chooseState('US'))
  const code = new URL(location.href).searchParams.get('area') || 'US'
  const county = /^[0-9]{5}$/.test(code) && Object.hasOwn(report.names,code)
  const state = county ? report.states.find(s=>report.codes[s]===code.slice(0,2)) : code
  chooseState(report.states.includes(state) ? state : 'US')
  if (county) chooseCounty(code)
  loadRoads()
  packages()
  health()
}
start().catch(()=>{
  $('status').textContent='Report unavailable'
  $('status').classList.add('issue')
  $('version').textContent=''
  warning('The latest report could not be loaded. Open GitHub Releases for prior validated editions.')
})

function coverage(scope) {
  const local = scope.length === 5
  const bars = $('reachBars')
  const area = new URL(location.href)
  if (scope === 'US') area.searchParams.delete('area')
  else area.searchParams.set('area',scope)
  if (area.href !== location.href) history.replaceState(null,'',area)
  $('reachLabel').textContent = label(scope) + ' · Coverage gaps'
  $('reachTitle').textContent = local ? 'How much evidence is available?' : 'Counties with at least one record'
  bars.replaceChildren()
  const row = (name,value,total) => {
    const box = node('div',null,bars)
    node('dt',name,box)
    const cell = node('dd',format(value)+' / '+format(total),box)
    const p = node('progress',null,box)
    p.max = total || 1
    p.value = value
    p.setAttribute('aria-label',name+' '+cell.textContent)
  }
  if (!local) {
    const r = report.reach[scope]
    for (const [name,key] of [['Any road trace','traces'],['Agency designation','designated'],['Verified speed','speed'],['Usable schedule','scheduled'],['Optional frontage','frontage']]) {
      row(name,r[key],r.total)
    }
    const empty = report.states.filter(s => !number(s,'traces')).map(label)
    $('gaps').textContent = format(r.total-r.traces)+' counties or equivalents have no core road traces. A single trace counts a county once. This cannot tell us the percentage of actual school zones covered.' +
      (scope==='US' && empty.length ? ' No core road traces in '+empty.join(', ')+'.' : '')
  } else {
    const count = k=>number(scope,k)
    for (const [name,key] of [['Agency designation','designated'],['Verified speed','speed'],['Usable schedule','scheduled']]) {
      row(name,count(key),count('traces'))
    }
    $('gaps').textContent = count('traces') ?
      format(count('traces')-count('speed'))+' traces have no verified speed. '+format(count('conditional')-count('scheduled'))+
      ' conditional speed traces lack a usable schedule. The number of missing zones is unknown.' :
      'No core road evidence in this release. Absence of a record does not rule out a school zone.'
  }
  const audit=report.screen?.[scope]
  $('siteAudit').textContent=audit ? format(audit.unmatched || 0)+' of '+format(audit.checked || 0)+
    ' public and private school records have no core road within 250 m. A nearby road does not establish coverage. '+
    format(number(scope,'screenedCautions'))+' traces are cautions based on conditional road tags and school records. '+
    format(audit.pending || 0)+' more segments await corroboration. These counts do not measure verified restrictions.' : ''
  const meta=report.frontage[filter]
  const count=number(scope,'frontage')
  $('nearCount').textContent=format(count)
  $('nearText').textContent='Estimated street sections along mapped school grounds. These contribute zero school zones, limits and schedules to the road totals.'
  $('nearDownload').replaceChildren()
  if (!meta) {
    $('nearInfo').textContent='Select a state for its separate download. A campus may border several streets.'
  } else {
    const until=calendar(meta.until)
    $('nearInfo').textContent=label(filter)+' · '+format(meta.sites)+' mapped campus objects statewide. '+format(meta.retired)+' retired street sections. Map dated '+calendar(meta.vintage)+'. '+(meta.issue ? 'Check held. ' : '')+
      (meta.until<now?'Expired ':'Valid through ')+until+'.'
    if (meta.until>=now && meta.count) {
      const url=repository+'/releases/download/db-'+meta.sequence+'/near-'+filter+'-'+meta.sequence+'.gmosites'
      link($('nearDownload'),'Signed '+filter+' frontage · '+format(Math.ceil(meta.bytes/1024))+' KiB ↓',url)
    }
  }
  $('roadLabel').textContent=label(scope)+' · Road evidence'
  roadList()
}

let directory, page = 0
function normalized(street) {
  return street.toUpperCase().replace(/(\d+)(ST|ND|RD|TH)\b/g,'$1')
    .replace(/\b(AVENUE|AVE)\b/g,'AV').replace(/\bSTREET\b/g,'ST')
    .replace(/\bROAD\b/g,'RD').replace(/\bDRIVE\b/g,'DR')
    .replace(/\bSOUTHWEST\b/g,'SW').replace(/\bNORTHWEST\b/g,'NW')
    .replace(/\bNORTHEAST\b/g,'NE').replace(/\bSOUTHEAST\b/g,'SE')
    .replace(/[^A-Z0-9]/g,'')
}
function roadList(change=0) {
  if (!directory) return
  const scope=$('county').value||filter
  const kind=$('kind').value
  const query=normalized($('street').value)
  const hits=[]
  const body=$('streets')
  body.replaceChildren()
  for (const [county,rows] of Object.entries(directory.areas)) {
    if (!(scope==='US' || scope===county || county.startsWith(report.codes[scope]))) continue
    for (const data of rows) {
      const [name,,id,status,mph,,until] = data
      if (kind==='expired' ? until>=now : kind==='speed' ? !mph : kind!=='all'&&kind!==status) continue
      if (query && !normalized(name).includes(query) && !normalized(id).includes(query)) continue
      hits.push([county,data])
    }
  }
  hits.sort((a,b)=>Number(!!b[1][4])-Number(!!a[1][4])||a[1][0].localeCompare(b[1][0],'en-US'))
  const size=8
  page=change?Math.max(0,Math.min(page+change,Math.ceil(hits.length/size)-1)):0
  const start=page*size
  const tags={conflict:'Conflicting evidence',inferred:'Inferred caution',generic:'Speed unknown',
    permanent:'All hours',conditional:'Conditional',scheduled:'Schedule on file',flashing:'When flashing'}
  for (const [code,[name,src,id,status,mph,direction,until]] of hits.slice(start,start+size)) {
    const tr=node('tr',null,body)
    const street=node('td',name||'Unnamed trace',tr)
    const st=report.states.find(k=>report.codes[k]===code.slice(0,2))
    node('small',label(code)+' · '+st,street)
    const expired=until<now
    const info=node('td',expired?'Expired':mph?mph+' mph':tags[status],tr)
    if (mph && !expired) node('small',tags[status],info)
    node('td',direction,tr)
    node('td',calendar(until),tr)
    const source=node('td',null,tr)
    const [credit,url]=directory.sources[src]
    link(source,credit,url)
    node('small',id,source)
  }
  $('matches').textContent=hits.length ? format(start+1)+'–'+format(Math.min(start+size,hits.length))+' of '+countLabel(hits.length,'agency trace') : 'No matching agency records.'
  $('roadTable').hidden=!hits.length
  $('prevRoad').disabled=!page
  $('nextRoad').disabled=start+size>=hits.length
}
async function loadRoads() {
  try {
    const data=await read('roads.json')
    if (data.revision!==report.revision) throw new Error('Release mismatch')
    directory=data
    $('kind').addEventListener('change',()=>roadList())
    $('street').addEventListener('input',()=>roadList())
    $('prevRoad').addEventListener('click',()=>roadList(-1))
    $('nextRoad').addEventListener('click',()=>roadList(1))
    roadList()
  } catch {
    directory=undefined
    $('matches').textContent='Road directory unavailable for this release. See the regional downloads.'
    $('roadTable').hidden=true
  }
}

const descriptions = {
  speed:'Road with speed evidence', designation:'Agency designation', caution:'Road caution',
  frontage:'Proximity only', unresolved:'Unresolved', conflict:'Conflicting evidence',
  excluded:'Excluded by virtual / online name filter'
}
for (const [k,v] of Object.entries(descriptions)) $('category').add(new Option(v,k))
let schoolRequest = 0
function schoolAudit(scope) {
  const ticket=++schoolRequest
  const info=report.ledger
  const s=info?.stats[scope] ?? {}
  $('auditScope').textContent=label(scope)+' · '+format(s.total)+' school records'
  $('schoolCounts').textContent=Object.entries(descriptions).map(([k,v])=>v+' '+format(s[k])).join('  ·  ')
  $('sampling').textContent=info ? 'National sample for this edition · '+format(info.sample)+' schools, '+format(info.withoutMatch)+' without a street match. '+format(info.short)+' with a trace too short for two fixes at 26 mph for at least one simulated 1 Hz offset. Geometry simulation only. No phone or speech is tested here.' : ''
  $('schoolList').hidden=true
  $('schoolDownload').hidden=true
  $('scoutNote').textContent='Choose a county on the map below to inspect individual schools.'
  if (scope.length!==5) return
  const file='schools/'+scope+'.json'
  $('schoolDownload').href=file
  $('schoolDownload').hidden=!s.total
  $('scoutNote').textContent='Checking discovery status…'
  fetch('scout.json').then(r=>r.json()).then(d=>{
    if(ticket!==schoolRequest)return
    const q=d.queries[scope], m=d.monitors[scope]
    $('scoutNote').textContent=(q?.date?'Catalog search '+calendar(q.date)+' · '+q.items.length+' candidate links. County names can overlap across states. Leads require review. ':'Catalog search pending. ')+(q?.failed?'Last attempt failed. ':'')+(m?.failed?'Agency monitor failed.':m?'Agency inventory · '+m.segments+' segments. '+(m.changed?'Change detected.':''):'')
  }).catch(()=>{if(ticket===schoolRequest)$('scoutNote').textContent='Source status unavailable.'})
  if (!s.total)return
  fetch(file).then(r=>r.json()).then(rows=>{
    if(ticket!==schoolRequest)return
    $('schoolList').hidden=false
    const search=$('schoolName'), category=$('category')
    search.value=category.value=''
    function show(){
      const matches=rows.filter(([id,name,k])=>(!category.value||category.value===k)&&(id+' '+name).toLowerCase().includes(search.value.trim().toLowerCase()))
      $('schoolTotal').textContent=format(matches.length)+' results · '+format(s.nearOnly)+' unresolved records in this county have a nearby trace within 150 m.'
      const panel=$('schoolRows')
      panel.replaceChildren()
      for(const [id,name,k,key,distance,near] of matches){
        const item=document.createElement('div')
        item.textContent=name+' · '+id+' — '+descriptions[k]+(key?' · '+distance+' m · '+key:near?' · nearby trace only':'')
        panel.append(item)
      }
    }
    search.oninput=category.onchange=show
    show()
  }).catch(()=>{if(ticket===schoolRequest)$('scoutNote').textContent='County records unavailable. Retry after refreshing.'})
}
