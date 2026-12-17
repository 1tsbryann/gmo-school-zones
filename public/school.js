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
  fact('Listed hours',format(n('listed')),'Agency clock text only')
  fact('Schedule completeness',n('speed') ? (100*n('scheduled')/n('speed')).toFixed(1)+'%' : '—',
    format(n('scheduled'))+' of '+format(n('speed'))+' speed traces')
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
    ['duplicate traces removed',report.duplicates],['speed conflicts',report.collisions]]) {
    const chip=node('span',null,$('review'))
    node('strong',format(total)+' ',chip)
    chip.append(document.createTextNode(title))
  }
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
  chooseState('US')
  packages()
  health()
}
start().catch(()=>{
  $('status').textContent='Report unavailable'
  $('status').classList.add('issue')
  $('version').textContent=''
  warning('The latest report could not be loaded. Open GitHub Releases for prior validated editions.')
})
