// Match each task independently so one table can only occupy one result.
async function searchTables(query) {
  const results = document.getElementById('table-results');
  const normalise = text => text.toLowerCase().trim().replace(/\s+/g, ' ');
  const term = normalise(query);
  const input = document.getElementById('table-query');
  if (!term || !input) return;
  input.value = query;
  const permitted = new Set(Array.from(document.querySelectorAll('dataset[name]'), el => el.getAttribute('name')));
  const [index, fields] = await Promise.all(['index','fields'].map(async name => {
    const response = await fetch('/duck/catalogue/' + name + '.json');
    if (!response.ok) throw new Error(response.statusText);
    return response.json();
  }));
  const words = term.split(' ');
  const score = text => {
    if (!text) return 0;
    const phrase = normalise(text);
    if (phrase === term) return 3;
    if (phrase.includes(term)) return 2;
    return words.every(word => phrase.includes(word)) ? 1 : 0;
  };
  const columns = new Map();
  for (const field of fields) {
    const rank = Math.max(score(field.field_name), score(field.title), score(field.description));
    if (rank > (columns.get(field.resource_id)?.rank || 0)) columns.set(field.resource_id, {rank, field});
  }
  const matches = [];
  for (const table of index.resources) {
    if (!permitted.has(table.dataset_url)) continue;
    const column = columns.get(table.id);
    let rank = Math.max(score(table.title), score(table.description), column?.rank || 0);
    let reason = column?.rank === rank ? column.field.field_name : '';
    for (const task of table.use_for) {
      const taskRank = score(task);
      if (taskRank && taskRank + 3 > rank) {
        rank = taskRank + 3;
        reason = task;
      }
    }
    if (rank) matches.push({rank, table, reason});
  }
  if (!matches.length) return;
  matches.sort((a,b) => b.rank - a.rank);
  const title = document.createElement('h2');
  title.textContent = 'Matching tables (' + matches.length + ')';
  results.append(title);
  for (const {table, reason} of matches) {
    const entry = document.createElement('article');
    const link = document.createElement('a');
    link.href = table.dataset_url + '#' + table.anchor;
    link.textContent = table.title;
    const heading = document.createElement('h3');
    heading.append(link);
    entry.append(heading, table.package + ' · ' + table.version);
    if (reason) {
      const description = document.createElement('p');
      description.textContent = reason;
      entry.append(description);
    }
    results.append(entry);
  }
}
searchTables(new URLSearchParams(location.search).get('q') || '').catch(console.error);
