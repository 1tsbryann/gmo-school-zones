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
  const key = new URL(location.href).searchParams.get('area')
  if (states.includes(key)) el('area').value = key
  const renderTable = () => {
    const area = el('area').value
    const query = el('filter').value.toLowerCase().trim()
    const rows = el('rows')
    rows.replaceChildren()
    const selected = doc.sources.filter(s => (!area || s.state === area) && (s.jurisdiction + ' ' + (s.county || '')).toLowerCase().includes(query))
    for (const s of selected.sort((a,b) => (a.state+a.jurisdiction).localeCompare(b.state+b.jurisdiction))) {
      const row = add(rows,'tr')
      const link = add(add(row,'td'),'a',s.state+' · '+s.jurisdiction)
      if (s.url.startsWith('https://')) link.href = s.url
      add(row,'td',s.date)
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
  el('gaps').textContent = 'No published sites in ' + states.filter(k => !doc.states[k].sites).join(', ') + '. ' + doc.unassignedCounty+' sites still need county matching. '+doc.withdrawals+' prior source records absent.'
  el('health').textContent = (failed.length ? 'Source checks held for review or retry — '+failed.join(', ')+'. ' : 'No collection failures reported. ') + 'Discovery results are research leads only.'
}
fetch(url,{credentials:'omit',referrerPolicy:'no-referrer'}).then(r => {
  if (!r.ok) throw Error()
  return r.json()
}).then(render).catch(() => {
  el('status').classList.add('issue')
  el('status').textContent = 'Coverage unavailable. See the collection log.'
})
