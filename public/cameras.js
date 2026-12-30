const el = id => document.getElementById(id)
const add = (parent, tag, label = '') => {
  const item = document.createElement(tag)
  item.textContent = label
  parent.append(item)
  return item
}
const count = n => n.toLocaleString('en-US')
const url = 'https://raw.githubusercontent.com/1tsbryann/gmo-school-zones/redlight-v1/coverage.json'
function render(doc) {
  const failed = Object.keys(doc.checks).filter(k => doc.checks[k].error)
  const stale = Date.now() - Date.parse(doc.issued) > 15 * 86400000
  el('status').textContent = stale ? 'Publication delayed' : failed.length ? 'Published with source gaps' : 'Signed release published'
  el('status').classList.toggle('issue', stale || failed.length > 0)
  el('version').textContent = doc.issued + ' · ' + doc.revision
  const states = Object.keys(doc.states).sort()
  const covered = states.filter(k => doc.states[k].sites)
  for (const [n,label] of [[doc.sites,'Estimated intersections'],[doc.directions,'Reported directions'],[doc.geometry,'Approach paths before merging'],[covered.length,'States or districts represented']]) {
    const box = add(el('stats'),'div')
    add(box,'strong',count(n))
    add(box,'span',label)
  }
  for (const key of states) {
    const option = add(el('area'),'option',key + ' · ' + count(doc.states[key].sites) + ' sites')
    option.value = key
  }
  if (doc.expirations?.length) {
    const last = new Date(Date.now() + 7*86400000).toISOString().slice(0,10)
    const risk = doc.expirations.filter(r=>r.through<=last)
    const total = key=>count(risk.reduce((sum,r)=>sum+r[key],0))
    el('expiry-summary').textContent = risk.length ?
      'Without new evidence, '+total('observations')+' observations will have reached their last valid day by '+last+
      '. That would leave '+total('sites')+' sites and '+total('directions')+' directions without supporting evidence.' :
      'No observations reach their last valid day in the next week. The next deadline is '+doc.expirations[0].through+'.'
    for (const row of doc.expirations) {
      const line=add(el('expiry-days'),'tr')
      add(line,'th',row.through).scope='row'
      for (const key of ['observations','sites','directions']) add(line,'td',count(row[key]))
    }
    el('deadlines').hidden=false
  }
  const series = doc.comparison
  if (series?.previous) {
    const old = series.previous.locations
    const net = doc.sites - old
    el('comparison').hidden = false
    el('delta').textContent = count(old) + ' → ' + count(doc.sites) + ' estimated intersections (' +
      (net > 0 ? '+' : '') + count(net) + '). Source records added: ' + count(series.added) + ' · Removed or expired: ' + count(series.dropped) + '.'
    el('accounting').textContent = (old !== series.previousPublished
      ? 'The earlier dashboard showed ' + count(series.previousPublished) + '. Both totals above use the same updated grouping. ' : '') +
      'Approach addresses at one intersection can be grouped using agency data. The earlier proximity and street-name method would show ' + count(series.withoutAddressJoin) + ' locations in this edition.'
  }
  const d = doc.discovery
  if (d?.governmentPool) {
    el('research').hidden = false
    el('progress').textContent = count(d.arcgis) + ' ArcGIS items and ' + count(d.socrata) +
      ' Socrata entries screened. ' + count(d.reviewLinks) + ' links in the research queue, including ' +
      count(d.agencyLinks) + ' from government sites. These may include unrelated or non-US sources. They do not trigger warnings.'
    if (d.inventoryAssessments && d.governmentMethods && el('assess')) {
      el('assess').hidden = false
      const item = (list, label, number) => {
        add(el(list),'dt',label)
        add(el(list),'dd',count(number))
      }
      const labels = {
        known:'Already registered', duplicate:'Related or duplicate map', review:'Point data to verify',
        mixed:'Mixed camera types', geography:'Location needs review', secondary:'Secondary or unclear source',
        stale:'Age or status needs review', restricted:'Access or reuse concern', unavailable:'Metadata unavailable',
        deferred:'Pending check', nonpoint:'No point layer', roster:'Possible agency list', page:'Page to review'
      }
      const reasons = {DNS:'No DNS address',Certificate:'Certificate rejected',Connection:'Connection failed',
        Timeout:'Timed out',TLS:'TLS error',CrawlDelay:'Long crawl delay',RobotsDenied:'Disallowed by robots.txt',
        OffsiteRedirect:'Redirect to another site', RedirectLoop:'Redirect loop', AliasRedirect:'Change of host',
        InvalidMarkup:'Unreadable page', InvalidRobots:'Unreadable robots.txt', ConnectionRefused:'Connection refused',
        RemoteDisconnected:'Site disconnected',RedirectPath:'Redirect path changed'}
      const order = o => Object.entries(o).sort((a,b)=> b[1]-a[1] || a[0].localeCompare(b[0]))
      for (const [k,n] of order(d.inventoryAssessments)) item('assessments',labels[k] || k,n)
      item('origins','Sitemaps read',d.governmentMethods.sitemap || 0)
      item('origins','Homepage only',d.governmentMethods.homepage || 0)
      if (d.governmentMethods.unspecified) item('origins','Other checks',d.governmentMethods.unspecified)
      el('failure-count').textContent = count(d.governmentFailed) + ' unavailable or deferred'
      for (const [k,n] of order(d.governmentOutcomes)) item('reasons',reasons[k] || (/^\d+$/.test(k) ? 'HTTP '+k : k),n)
      el('audit-summary').textContent = count(d.inventoryProcessed) + ' of ' + count(d.possibleInventories) +
        ' inventory leads classified. A map can repeat another dataset or combine several camera types. New sources require confirmation of the operator, reuse rights, current status and road locations.'
    }
    if (d.documents && el('document-scan')) {
      const docs = d.documents
      el('document-scan').hidden = false
      el('document-totals').textContent = count(docs.pdf || 0)+' PDFs and '+count(docs.html || 0)+
        ' webpages read. The text reader found '+count(docs.rows)+' references to '+count(docs.pairs)+
        ' distinct street pairs grouped by agency. '+count(docs.match)+' pairs match street names already on file.'
      const pairs = docs.verification
      if (pairs && el('pair-results')) {
        el('pair-results').textContent = 'Of the '+count(pairs.unmatched)+' remaining pairs, '+
          count(pairs.assessed)+' have a geographic check and '+count(pairs.junctions)+
          ' resolve to a compact road junction. '+count(pairs.decisions['current roster overlap'] || 0)+
          ' match current records through additional roster checks. These groups can overlap. A road match alone cannot activate a warning.'
      }
      el('document-holds').textContent = 'These totals include historical and proposed locations. Only verified records count toward coverage. '+
        count(docs.limited || 0)+' limited reads, '+count(docs.failed || 0)+' unavailable, '+count(docs.deferred || 0)+' pending, '+count(docs.excluded || 0)+' personal citation links excluded.'
    }
    el('research-health').textContent = count(d.governmentExamined) + ' of ' + count(d.governmentPool) +
      ' eligible .gov domains attempted, including ' + count(d.governmentFailed) + ' unavailable or deferred. ' +
      count(d.governmentAttempts) + ' attempted in this run. ' + (d.governmentRetried ? count(d.governmentRecovered) + ' of ' + count(d.governmentRetried) + ' previous failures recovered. ' : '') + count(d.expiring) + (d.expiring === 1 ? ' source has' : ' sources have') + ' records expiring within 14 days.' + (d.errors.length ? ' Checks held: ' + d.errors.join(', ') + '.' : '')
  }
  const key = new URL(location.href).searchParams.get('area')
  if (states.includes(key)) el('area').value = key
  const national = el('delta').textContent
  const renderTable = () => {
    const area = el('area').value
    const query = el('filter').value.toLowerCase().trim()
    const rows = el('rows')
    rows.replaceChildren()
    if (area && series?.previous) {
      const prior = series.previous.states[area] || 0
      el('delta').textContent = national + '  ' + area + '  ·  ' + count(prior) + ' → ' + count(doc.states[area].sites) + ' estimated intersections, using the same grouping for both editions.'
    } else if (series?.previous) {
      el('delta').textContent = national
    }
    const selected = doc.sources.filter(s => (!area || s.state === area) && (s.jurisdiction + ' ' + (s.county || '')).toLowerCase().includes(query))
    for (const s of selected.sort((a,b) => (a.state+a.jurisdiction).localeCompare(b.state+b.jurisdiction))) {
      const row = add(rows,'tr')
      const link = add(add(row,'td'),'a',s.state+' · '+s.jurisdiction)
      if (s.url.startsWith('https://')) link.href = s.url
      const dates = add(row,'td',s.date)
      if (s.monitoring) add(dates,'small',s.monitoring)
      if (s.nextExpiry) add(dates,'small','Valid through '+s.nextExpiry+
        (s.expiryCounts?' · '+count(s.expiryCounts[s.nextExpiry])+' first due':''))
      add(row,'td',(s.reported ?? 'Unknown')+' '+s.unit+(s.reportedCameras !== undefined ? ' · '+s.reportedCameras+' cameras' : '')+(s.asOf ? ' as of '+s.asOf : ''))
      add(row,'td',count(s.sites))
      add(row,'td',count(s.directions))
      add(row,'td',Object.entries(s.outcomes).map(([k,n]) => count(n)+' '+k).join(' · ') || 'No matched rows')
    }
    el('context').textContent = selected.length ? selected.length+' source entries. Overlapping rows are counted once in national site totals.' : 'No reviewed source matches. This is an open research gap.'
  }
  el('area').addEventListener('change',renderTable)
  el('filter').addEventListener('input',renderTable)
  renderTable()
  el('gaps').textContent = 'No published sites in ' + states.filter(k => !doc.states[k].sites).join(', ') + '. ' + doc.unassignedCounty+' sites still need county matching. '+doc.withdrawals+(doc.withdrawals === 1 ? ' prior source record absent.' : ' prior source records absent.')
  el('health').textContent = (failed.length ? 'Source checks held for review or retry — '+failed.join(', ')+'. ' : 'No collection failures reported. ') + 'Discovery results are research leads only.'
}
fetch(url,{credentials:'omit',referrerPolicy:'no-referrer'}).then(r => {
  if (!r.ok) throw Error()
  return r.json()
}).then(render).catch(() => {
  el('status').classList.add('issue')
  el('status').textContent = 'Coverage unavailable. See the collection log.'
})
