'use strict'
const repo = '1tsbryann/gmo-school-zones'
const raw = 'https://raw.githubusercontent.com/' + repo + '/refs/heads/'
const api = 'https://api.github.com/repos/' + repo
const byId = id => document.getElementById(id)
const day = 86400000
const today = new Date().toISOString().slice(0,10)
const visible = n => n.toLocaleString('en-US')
const utc = days => new Date(days*day).toISOString().slice(0,10)
const plus = (date,n) => utc(Date.parse(date)/day + n)
const list = values => [...new Set(values)].sort()
const summarize = (all,key) => all.reduce((total,x)=>total+x[key],0)
function expect(condition) {
  if (!condition) throw new Error('Invalid feed')
}
function node(parent,tag,text) {
  const el = document.createElement(tag)
  if (text !== undefined) el.textContent = text
  parent.append(el)
  return el
}
async function read(url,binary=false) {
  const response=await fetch(url,{credentials:'omit',signal:AbortSignal.timeout(18000),referrerPolicy:'no-referrer'})
  if(!response.ok) throw new Error('Source unavailable')
  return binary ? response.arrayBuffer() : response.json()
}
async function verified(branch,file,key,max) {
  const [der, data] = await Promise.all([read('keys/'+key+'.der',true),read(raw+branch+'/'+file,true)])
  expect(data.byteLength > 384 && data.byteLength <= max)
  const algorithm='RSASSA-PKCS1-v1_5'
  const authority=await crypto.subtle.importKey('spki',der,{name:algorithm,hash:'SHA-256'},false,['verify'])
  const body=data.slice(384)
  expect(await crypto.subtle.verify(algorithm,authority,data.slice(0,384),body))
  const lines=new TextDecoder('utf-8',{fatal:true}).decode(body).trimEnd().split('\n').map(x=>x.split('\t'))
  return {lines,data}
}
let warnings=0
function show(id,label,issue,edition,values,notes,more) {
  const out=byId(id).querySelector('.result')
  const fragment=document.createDocumentFragment()
  const h=node(fragment,'h3')
  const badge=node(h,'b',label)
  if(issue) badge.setAttribute('data-attention','')
  node(h,'span',edition)
  if(values.length) {
    const numbers=node(fragment,'dl')
    for(const [value,title] of values){
      expect(Number.isSafeInteger(value)&&value>=0)
      const group=node(numbers,'div')
      node(group,'dt',title)
      node(group,'dd',visible(value))
    }
  }
  notes.forEach(text=>node(fragment,'p',text))
  if(more?.[1]?.length) {
    const details=node(fragment,'details')
    node(details,'summary',more[0])
    const group=node(details,'ul')
    for (const label of more[1]) node(group,'li',label)
  }
  out.replaceChildren(fragment)
  if(issue) warnings++
}
function school(x){
  const c=x.coverage.US, area=x.reach.US
  const errors=x.sources.filter(s=>s.error)
  const expired=utc(x.valid)<today
  const old=Date.now()-Date.parse(x.checked)>72*3600000
  show('schools',expired?'Index expired':old?'Check overdue':errors.length?'Source gaps':'Published',
    expired||old||errors.length,'db-'+x.revision+' · '+x.published.slice(0,10),
    [[c.traces,'road traces'],[c.speed,'with verified speed'],[c.scheduled,'with schedules'],[x.errors,'failed checks']],
    [visible(area.traces)+' of '+visible(area.total)+' counties or equivalents have a trace. '+visible(area.speed)+' have a verified speed. Neither figure measures complete coverage.',
    'Download checked '+x.checked.slice(0,10)+'. The signed index is valid through '+utc(x.valid)+'.'],
    ['Unavailable sources',errors.map(s=>s.label+' · '+s.error+(s.backup?.usable?' · fallback available':''))])
}
function frontage(x){
  const entries=Object.entries(x.frontage), packets=Object.values(x.frontage)
  expect(packets.length>0)
  const versions=list(packets.map(p=>p.sequence)).sort((a,b)=>a-b)
  const through=utc(Math.min(...packets.map(p=>p.until)))
  const issues=entries.filter(([,p])=>p.issue||utc(p.until)<today)
  show('near',issues.length?'Check regions':'Published',issues.length,versions.length===1?'Edition '+versions[0]:versions.length+' editions · latest '+versions.at(-1),
    [[entries.length,'regions'],[summarize(packets,'count'),'proximity records'],[summarize(packets,'sites'),'school references']],
    ['These records support optional nearby-school cautions. They establish neither a designated zone nor a speed. Earliest regional end date '+through+'.'],
    ['Regional evidence dates',entries.sort().map(([code,p])=>code+' · edition '+p.sequence+' · '+visible(p.count)+' records · '+utc(p.vintage)+' through '+utc(p.until)+(p.issue?' · check source':''))])
}
function cameras(x){
  const failed=Object.values(x.checks).filter(s=>s.error)
  const risk=(x.expirations||[]).filter(s=>s.through<=plus(today,7))
  const soon=risk.length?summarize(risk,'observations'):0
  const stale=plus(x.issued,3)<today
  const notes=['Revision '+x.revision+' groups observations from multiple publishers. Sites are estimates of distinct intersections.']
  if(soon) notes.push(visible(soon)+' observations reach or have passed their last valid day by '+plus(today,7)+'. '+visible(summarize(risk,'sites'))+' sites would lose all supporting evidence without renewal.')
  if(!x.expirations) notes.push('This edition has no consolidated expiry schedule. See the source table.')
  show('red',stale?'Check overdue':soon?'Renewal due':failed.length?'Source gaps':'Published',
    stale||soon||failed.length,x.issued+' · '+failed.length+' failed collection '+(failed.length===1?'group':'groups'),
    [[x.sites,'estimated sites'],[x.directions,'reported directions'],[x.status.confirmed,'source observations'],[x.states.FL.sites,'Florida sites']],
    notes,['Upcoming or past deadlines',risk.map(s=>s.through+' · '+visible(s.observations)+' observations · '+visible(s.sites)+' sites')])
}
async function equipment() {
  const publication=read(api+'/commits/equipment-v1').catch(()=>null)
  const {lines}=await verified('equipment-v1','rules.gmo','equipment',65536)
  const [schema,edition]=lines.shift()
  expect(schema==='GMO-EQUIPMENT-1'&&Number.isSafeInteger(Number(edition))&&lines.every(r=>r.length===9))
  const contextual=lines.filter(row=>row[6]==='context').length
  const commit=await publication
  const date=commit?.commit?.committer?.date?.slice(0,10)
  show('radio','Signature verified',false,'Edition '+edition+(date?' · branch updated '+date:' · publication date unavailable'),
    [[lines.length,'rules'],[contextual,'context only'],[list(lines.map(r=>r[1])).length,'families']],
    ['Reference checks flag changes for manual review. Rules have no automatic expiry. A match cannot establish a particular person, location or activity.'])
}
async function aircraft(){
  const {lines,data}=await verified('aviation-v1','aircraft.gma','aviation',240000)
  const [schema,edition,checked,registry,reviewed,provider,,errors,pending]=lines.shift()
  expect(schema==='GMO-AIR-1')
  const agencies=new Map(lines.filter(r=>r[0]==='A').map(row=>[row[1],row[2]]))
  const aircraft=lines.filter(r=>r[0]==='R')
  const types=lines.filter(r=>r[0]==='T').length
  const regions={}
  const globalLimit=list([plus(registry,30),plus(reviewed,180)])[0]
  const active=aircraft.filter(row=>today<globalLimit && today<row[6] && today>=row[5])
  for (const row of active) {
    const code=agencies.get(row[3])
    expect(/^[A-Z]{2}$/.test(code))
    regions[code]=(regions[code]||0)+1
  }
  const expired=today>=globalLimit||today>=plus(checked,365)
  const stale=utc(Number(edition)/86400+10)<today
  const reasons={'primary-unavailable':'FAA download unavailable','registry-retained':'prior registry retained','type-order-retained':'prior order retained'}
  const failures=errors==='-'?[]:errors.split(',').map(key=>reasons[key]||key.replaceAll('-',' '))
  const issue=expired||stale||failures.length>0||Number(pending)>0
  const source=provider==='faa'?'FAA registry':'FAA registry archive mirror'
  show('air',expired?'Expired evidence':stale?'Check overdue':failures.length?'Source degraded':Number(pending)?'Review pending':'Signature verified',
    issue,edition+' · '+utc(Number(edition)/86400),
    [[types,'type codes'],[active.length,'current registrations'],[Object.keys(regions).length,'states or territories'],[regions.FL||0,'Florida registrations']],
    [source+' dated '+registry+'. Registration evidence ends '+globalLimit+' or earlier for individual aircraft. Type codes checked '+checked+' and due '+plus(checked,365)+'. Agency review due '+plus(reviewed,180)+'.',
    'Verified signature · '+visible(data.byteLength)+' bytes · '+pending+' awaiting review. '+(failures.length?failures.join(', ')+'. ':'')+'No live positions. Registration does not establish a mission.'],
    ['Current government registrations by region',Object.keys(regions).sort().map(k=>k+' · '+visible(regions[k]))])
}
async function workflows() {
  const schedule=[['database','Schools and frontage','Daily'],['redline','Cameras','Daily'],['equipment','Equipment','Tuesdays'],['aviation','Aircraft','Thursdays']]
  const body=await read(api+'/actions/runs?branch=main&per_page=100&exclude_pull_requests=true').catch(()=>null)
  const runs=body?.workflow_runs||[]
  for (const [name,title,when] of schedule) {
    const item=node(byId('jobs'),'li')
    const link=node(item,'a',title)
    link.href='https://github.com/'+repo+'/actions/workflows/'+name+'.yml'
    node(item,'span',when)
    const relevant=runs.filter(r=>r.path==='.github/workflows/'+name+'.yml')
    const latest=relevant[0]
    const success=relevant.find(r=>r.conclusion==='success')
    node(item,'span',latest?(latest.conclusion||latest.status).replaceAll('_',' ')+' · '+latest.created_at.slice(0,10)
      +(success&&success!==latest?' · last success '+success.updated_at.slice(0,10):''):'See workflow history')
  }
  byId('jobNote').textContent=runs.length?'Showing published workflow results from the latest 100 main-branch runs.':'Recent run history unavailable. Each workflow link opens the complete log.'
}
const schools=read('report.json')
const jobs={schools:()=>schools.then(school),near:()=>schools.then(frontage),
  red:()=>read(raw+'redlight-v1/coverage.json').then(cameras),radio:equipment,air:aircraft}
Promise.all(Object.entries(jobs).map(async ([id,task])=>{
  try {await task()} catch {
    show(id,'Unavailable',true,'No verified reading',[],['The update could not be read or validated. Check the source history and retry.'])
  }
})).then(()=>{
  byId('status').textContent=warnings?warnings+' of 5 need attention':'5 feeds checked'
  byId('status').classList.toggle('issue',warnings>0)
  byId('version').textContent='Checked '+today
})
workflows().catch(()=>{byId('jobNote').textContent='Use the full history to check run status.'})
