'use strict';

const $ = s => document.querySelector(s);
const content = $('#content'), panel = $('#digest'), search = $('#search'), jump = $('#jump');
const desktop = matchMedia('(min-width:901px)');
const query = params => '?' + new URLSearchParams(params);
const pid = p => p.version ? p.id + 'v' + p.version : p.id;
const papers = new Map(), topics = new Map(), details = new Map();
let data, request = 0, timer;

// Treat every paper, annotation and model field as text. Only construct links
// to known local routes and version-bound arXiv pages.
function el(tag, cls = '', ...children) {
  const node = document.createElement(tag);
  if (cls) node.className = cls;
  node.append(...children.filter(c => c != null && c !== false));
  return node;
}
function link(text, href, cls = '') {
  const a = el('a', cls, text);
  a.href = href;
  return a;
}
function visit(text, params, cls = '') {
  const a = link(text, query(params), cls);
  a.dataset.page = '';
  return a;
}
function button(text, click, cls = '') {
  const node = el('button', cls, text);
  node.onclick = click;
  return node;
}
function external(text, href) {
  const a = link(text + ' ↗', href);
  a.target = '_blank';
  a.rel = 'noopener noreferrer';
  return a;
}
function section(id, title) {
  const node = el('section', 'section', el('h2', '', title));
  node.id = id;
  content.append(node);
  return node;
}
function note(text) {
  return el('p', 'notice', text);
}
function toast(text) {
  const box = $('#toast');
  box.textContent = text;
  box.hidden = false;
  clearTimeout(timer);
  timer = setTimeout(() => box.hidden = true, 2200);
}
function heading(group, text) {
  $('#scope').textContent = group;
  document.title = text + ' · 研究洞察 · Ohana Research';
  content.append(el('h1', '', text));
}

// Share the reader's local choices. Never upload a local image or read private notes.
function appearance() {
  const select = $('#palette');
  const searchHint = search.placeholder;
  const paths = {stitch:'reader.webp', 'anpu-reading':'background-anpu.webp',
    'anpu-immersive':'background-anpu.webp', mikasa:'background-mikasa.webp', qin:'background-qin.webp'};
  const wallKey = 'ohana.reader.wall.v1', themesKey = 'ohana.reader.theme-selection.v1';
  const png = value => /^data:image\/png;base64,[A-Za-z0-9+/=]+$/.test(value);
  const defaults = ['stitch', 'mikasa'];
  let original = defaults, wall;
  try {
    const avatar = localStorage.getItem('robot-papers:' + new URL('./', location.href).pathname + ':avatar');
    if (png(avatar)) {
      $('#brandMark img').src = avatar;
      $('#brandMark').classList.remove('default-avatar');
    }
    wall = localStorage.getItem(wallKey);
    const saved = JSON.parse(localStorage.getItem(themesKey));
    if (Array.isArray(saved)) {
      const valid = Object.keys(paths).filter(id => saved.includes(id));
      if (valid.length) original = valid;
    }
  } catch {}
  if (png(wall)) select.add(new Option('本机背景', 'custom'));
  if (original.length > 1 && original.join() !== defaults.join()) select.add(new Option('已选多种', 'saved'));
  select.value = wall === 'off' ? 'off' : png(wall) ? 'custom' : original.length === 1 ? original[0] :
    original.join() === defaults.join() ? 'default' : 'saved';
  function render() {
    search.placeholder = desktop.matches ? searchHint : '搜索论文';
    panel.querySelector('.peek')?.remove();
    const theme = select.value === 'default' ? defaults[0] : select.value === 'saved' ? original[0] : select.value;
    document.body.dataset.activeTheme = theme;
    if (!desktop.matches || theme === 'off') return;
    const img = el('img', 'peek ' + (theme.startsWith('anpu') ? 'anpu' : theme === 'custom' ? 'custom-wall' : theme));
    img.alt = '';
    img.fetchPriority = 'low';
    img.onerror = () => img.remove();
    img.src = theme === 'custom' ? wall : paths[theme];
    panel.prepend(img);
  }
  select.onchange = () => {
    const choice = select.value;
    render();
    try {
      if (choice === 'off' || choice === 'custom') localStorage.setItem(wallKey, choice === 'off' ? 'off' : wall);
      else {
        localStorage.setItem(themesKey, JSON.stringify(choice === 'default' ? defaults : choice === 'saved' ? original : [choice]));
        localStorage.removeItem(wallKey);
      }
    } catch { toast('背景仅在本次访问中生效'); }
  };
  desktop.onchange = render;
  render();
}

async function load(file) {
  const response = await fetch('insights/' + file, {cache:file === 'index.json' ? 'no-cache' : 'default'});
  if (!response.ok) throw Error('Unavailable');
  return response.json();
}
async function detail(p) {
  if (!/^[\w-]+\.json$/.test(p.shard)) return null;
  try {
    if (!details.has(p.shard)) details.set(p.shard, load(p.shard));
    return (await details.get(p.shard))[p.id];
  } catch {
    details.delete(p.shard);
    return null;
  }
}
function reader(p) {
  if (p.reader?.startsWith('./?date=') && new URL(p.reader, location.href).searchParams.get('paper') === pid(p)) {
    const labels = {L2:'L2 阅读报告', L1:'L1 初筛', '速览':'中文速览'};
    return link(labels[p.level] || '论文库', p.reader);
  }
}
function refs(p, d) {
  const row = el('div', 'refs', reader(p));
  row.append(external('arXiv ' + pid(p), 'https://arxiv.org/abs/' + pid(p)));
  if (d?.html?.startsWith('https://arxiv.org/html/' + pid(p) + '#')) row.append(external('原文章节', d.html));
  return row;
}
// Render a few common arXiv title fragments as Unicode, without evaluating TeX.
function displayTitle(title) {
  const symbols = {Phi:'Φ', Sigma:'Σ', infty:'∞', pi:'π'};
  return title.replace(/\$([A-Za-z]?)([_^])(?:\{(\d)\}|(\d))\$/g,
    (_,name,sign,braced,digit) => name + (sign === '^' ? '⁰¹²³⁴⁵⁶⁷⁸⁹' : '₀₁₂₃₄₅₆₇₈₉')[braced || digit])
    .replace(/\$\\(Phi|Sigma|infty|pi)\$/g, (_,name) => symbols[name]);
}
function paperLink(p, text = p.title) {
  return visit(text, {paper:p.id, v:p.version}, 'title-link');
}
function compare(a, b, label = '对照阅读') {
  const versions = [a,b].map(id => papers.get(id).version);
  return visit(label, {compare:a + ',' + b, v:versions.join(',')}, 'compare');
}
function topicsFor(p) {
  return p.topics.map(id => topics.get(id)).filter(Boolean).map(t => visit(t.title, {topic:t.id}, 'chip'));
}
function level(p) {
  return el('span', '', p.level + (p.date ? ' · 公告 ' + p.date : ''));
}
function paperRow(p, base) {
  const action = base ? compare(base, p.id, '对读') : visit('选作对照', {with:p.id, q:''}, 'compare');
  const detail = el('div', 'row-detail', el('div', 'meta', level(p), ...topicsFor(p)),
    paperLink(p), p.title_zh && el('div', 'subtitle', p.title_zh));
  return el('div', 'paper-row', detail, action);
}
function pairTitle(item) {
  const a = papers.get(item.a), b = papers.get(item.b);
  const node = el('div', 'pair-title', compare(a.id, b.id, item.title));
  node.append(el('div', 'pair-byline', paperLink(a, 'A · ' + a.title), paperLink(b, 'B · ' + b.title)));
  return node;
}
function pairList(container, pairs) {
  for (const item of pairs) {
    container.append(el('div', 'pair', pairTitle(item), el('p', '', item.difference), compare(item.a, item.b, '查看证据与实验条件 →')));
  }
}
function showDiscovery() {
  heading('研究专题','待核查的新方向');
  content.append(el('p','lede','从现有路线之外的论文中查找重复短语。每组列出三篇作者摘要原句。它们可能共用方法，也可能只共用场景。'));
  if (!data.discovery.length) content.append(note('当前没有足够的跨论文证据。'));
  for (const item of data.discovery) {
    const group = section(item.id, item.title);
    group.append(el('p','',item.reason));
    for (const example of item.examples) {
      const p = papers.get(example.id);
      group.append(el('div','pair',paperLink(p),el('blockquote','',example.quote),
        external('作者摘要 · ' + pid(p), 'https://arxiv.org/abs/' + pid(p))));
    }
  }
}
function showAutomatic() {
  heading('论文对读','自动技术对照');
  content.append(el('p','lede','根据已有 L2 方法段和实验条件选择候选。仅对照报告中出现的机制，不代表另一篇没有采用，也不能推断技术继承。'));
  if (!data.analyses.length) content.append(note('目前没有同时具备方法和实验依据的对照。'));
  pairList(content, data.analyses.slice().reverse());
}
function automaticEvidence(item) {
  const source = el('div','independent');
  for (const [i,side] of item.evidence.entries()) {
    const p = papers.get(i ? item.b : item.a);
    const test = side.protocol;
    const citation = '报告 · 方法 ' + side.method.number + '，结果 ' + side.test;
    const row = el('div','',el('strong','',(i ? 'B · ' : 'A · ') + side.method.label),
      el('blockquote','',side.method.quote),
      el('p','',el('b','','评测条件　'),test['基准'] + ' · ' + test['指标'] + ' · ' + test['比较条件']),
      side.result && el('details','more',el('summary','','查看实验结果 · ' + (side.partial ? '部分报告转述' : '报告转述')),
        el('p','',side.result)),
      el('div','meta',paperLink(p,pid(p)),link(citation,p.reader)));
    source.append(row);
  }
  return source;
}

function showPairs() {
  heading('论文对读', '精读对照');
  content.append(el('p', 'lede', '按研究问题与技术差异选读。也可以从', visit('全部论文', {q:''}), ' 中选择任意两篇。'));
  if (!data.comparisons.length) content.append(note('当前没有精读对照。'));
  pairList(content, data.comparisons);
}
function showTopic(topic) {
  heading('研究专题', topic.title);
  const routes = topic.routes.filter(r => r.ids.some(id => papers.has(id)));
  const pairs = data.comparisons.filter(item => touches(item,topic.id));
  const automatic = data.analyses.filter(item => touches(item,topic.id)).reverse();
  const example = pairs.find(x => [x.a,x.b].every(id => papers.get(id).topics.includes(topic.id)));
  const reading = topic.reading.filter(x => papers.has(x.id));
  const links = el('div', 'shortcuts');
  if (routes.length) links.append(link('路线对照', '#routes'));
  if (reading.length) links.append(link('阅读顺序', '#reading'));
  if (pairs.length) links.append(link('精读对照', '#pairs'));
  if (automatic.length) links.append(link('自动对照', '#auto'));
  const week = data.weeks.find(w => w.items.some(item => touches(item,topic.id)));
  if (week) links.append(visit('近期进展 →', {week:week.end, topic:topic.id}));
  content.append(el('p', 'question', topic.question), el('p', 'lede', topic.description), links);
  if (example) {
    const current = week?.items.some(x => x.a === example.a && x.b === example.b);
    const label = current ? week.start.slice(5) + ' — ' + week.end.slice(5) + ' · 对读' : '推荐对读';
    const feature = el('div', 'featured', el('span', '', label), compare(example.a,example.b,example.title + ' →'));
    feature.append(el('p', '', example.difference));
    content.append(feature);
  }
  if (!routes.length) content.append(note('目前缺少可归入技术路线的论文。'));
  else {
    const table = section('routes', '路线对照');
    table.querySelector('h2').append(el('small', '', '按摘要归类，一篇可属多条路线'));
    table.append(el('div', 'route-head', el('span', '', '技术路线'), el('span', '', '核心机制与验证边界'), el('span', '', '论文依据')));
    for (const route of routes) {
      const rows = route.ids.map(id => papers.get(id)).filter(Boolean);
      const title = el('h3', '', route.name);
      const text = el('div', '', el('p', '', route.mechanism), route.limit && el('p', 'limit', route.limit));
      const examples = el('div', 'examples');
      for (const p of rows.slice(0,2)) examples.append(paperLink(p));
      const block = el('div', 'route', title, text, examples);
      if (rows.length > 2) {
        const more = el('details', 'more', el('summary', '', '查看全部 ' + rows.length + ' 篇'));
        more.ontoggle = () => {
          if (more.open && more.childElementCount === 1) for (const p of rows) more.append(paperRow(p));
        };
        block.append(more);
      }
      table.append(block);
    }
  }
  if (reading.length) {
    const list = el('ol', 'reading');
    for (const {id,why} of reading) list.append(el('li', '', paperLink(papers.get(id)), el('p', '', why)));
    section('reading', '建议阅读顺序').append(list);
  }
  if (automatic.length) pairList(section('auto','自动技术对照 · 据 L2 报告'),automatic);
  if (pairs.length) pairList(section('pairs', '精读对照'), pairs);
}
function touches(pair,id) {
  return [pair.a,pair.b].some(k => papers.get(k).topics.includes(id));
}
function showWeek(week, topic, fixed = false) {
  const period = fixed ? {calendar:week.start} : {week:week.end};
  heading('每周进展', '每周进展');
  content.append(el('time', 'period', week.start + ' 至 ' + week.end), el('p', 'coverage', week.coverage));
  if (!week.items.length) {
    content.append(note('本期缺少足够的论文依据，暂不作变化判断。'));
    return;
  }
  const filters = el('nav', 'weekly-filters', visit('全部', period));
  filters.setAttribute('aria-label','按专题筛选进展，任一篇匹配即可');
  for (const t of topics.values()) {
    if (week.items.some(item => touches(item,t.id))) filters.append(visit(t.title, {...period, topic:t.id}));
  }
  for (const a of filters.children) {
    if (new URL(a.href).searchParams.get('topic') === topic) a.setAttribute('aria-current', 'page');
  }
  content.append(filters);
  const relevance = item => [item.a,item.b].filter(id => papers.get(id).topics.includes(topic)).length;
  const items = topic ? week.items.filter(relevance).sort((a,b) => relevance(b) - relevance(a)) : week.items;
  if (!items.length) content.append(note('本期没有与该专题匹配的对读，试试其他专题。'));
  for (const item of items) {
    const a = papers.get(item.a), b = papers.get(item.b);
    const curated = data.comparisons.some(x => x.a === a.id && x.b === b.id);
    const article = el('div', 'change', el('h2', '', item.title));
    const kind = curated ? '技术差异' : item.analysis ? '自动对照 · L2' : '系统建议';
    article.append(el('p', '', el('b', '', kind + '　'), item.change));
    for (const p of [a,b]) {
      const when = p.date < week.start ? '此前' : '本期';
      const date = el('time', '', when + '公告 ' + p.date.slice(5));
      article.append(el('div', 'week-paper', date, paperLink(p), reader(p)));
    }
    const next = el('details', 'more', el('summary', '', '验证边界与追踪问题'));
    if (item.caution) next.append(el('p', '', item.caution));
    if (item.analysis) next.append(automaticEvidence(item.analysis));
    if (item.evidence) {
      for (const [i,sentence] of item.evidence.entries()) {
        next.append(el('strong', '', i === 0 ? '本期摘要原句' : '此前摘要原句'), el('blockquote', '', sentence));
      }
    }
    if (item.followup) next.append(el('p', '', el('strong', '', '建议追踪　'), item.followup));
    article.append(compare(a.id, b.id, '查看方法与实验 →'));
    if (next.childElementCount > 1) article.append(next);
    content.append(article);
  }
}

// Keep interpretation separate from quotes, automatic matches and author claims.
function record(p, d) {
  const box = el('div', 'record', el('div', 'meta', p.level, ...topicsFor(p)));
  box.append(refs(p, d));
  if (d?.source) box.append(el('div', 'source', '内容来源 · ' + d.source));
  if (d?.protocol && d.source?.startsWith('L2')) box.append(el('div', 'locator', '报告协议 · ' + d.protocol));
  if (d?.locator) box.append(el('p', 'locator', d.locator));
  const quotes = new Map();
  if (d?.quote) quotes.set(d.quote, []);
  for (const [route,sentence] of Object.entries(d?.support || {})) {
    if (typeof sentence !== 'string' || !sentence.trim()) continue;
    if (!quotes.has(sentence)) quotes.set(sentence, []);
    quotes.get(sentence).push(route);
  }
  if (quotes.size) {
    const excerpt = el('details', 'more', el('summary', '', '作者摘要原文节选'));
    for (const [sentence,routes] of quotes) {
      if (routes.length) excerpt.append(el('div', 'source', '分析线索 · ' + routes.join('、')));
      excerpt.append(el('blockquote', '', sentence));
    }
    box.append(excerpt);
  }
  if (d?.dates && Object.keys(d.dates).length) {
    const dates = el('dl', 'dates');
    for (const [key,value] of Object.entries(d.dates)) if (value) dates.append(el('dt', '', key), el('dd', '', value));
    if (dates.childElementCount) box.append(el('details', 'more', el('summary', '', '日期与版本'), dates));
  }
  for (const [day, issue] of Object.entries(d?.issues || {})) {
    const source = issue.source === 'abstract' ? '仅据摘要' : '据当期正文速览';
    box.append(el('details','more issue',el('summary','',day + ' 速读专栏 · ' + source),
      el('p','source','仅适用于该期，未用作论文的常规速览或实验依据。'),
      el('p','',el('b','','研究问题　'),issue.research_question),
      el('p','',el('b','','核心思路　'),issue.core_idea)));
  }
  if (!d) box.append(note('证据暂时无法加载。请刷新页面或核对原文。'));
  return box;
}
const columns = [
  ['question','研究问题'], ['motivation','研究动机'], ['challenge','难点'],
  ['method','核心思路'], ['technique','技术方法'], ['backbone','基础模型'],
  ['training','训练数据与设置'], ['testing','测试数据与协议'], ['baselines','对照方法'],
  ['evaluation','实验结果'], ['limitations','局限与待核实项'],
  ['difference','技术差异分析'], ['inspiration','科研建议']
];

function entryView(p, d, item) {
  const node = el('div', 'entry', el('p', '', item.text));
  const refs = el('div', 'entry-ref', [item.role, item.stage, item.section + ' ' + item.number].filter(Boolean).join(' · '));
  for (const id of item.blocks) {
    const anchor = d.anchors?.[id];
    if (anchor && /^[\w.-]+$/.test(anchor)) refs.append(external(id, 'https://arxiv.org/html/' + pid(p) + '#' + anchor));
    else refs.append(el('span', '', id));
  }
  if (item.experiment) {
    const terms = el('dl', 'dates experiment');
    for (const k of ['基准','任务','比较条件','指标','方法','数值','单位','基线','基线数值']) {
      if (item.experiment[k]) terms.append(el('dt','',k),el('dd','',item.experiment[k]));
    }
    node.append(el('details', 'more', el('summary','','实验条件与数值'),terms));
  }
  node.append(refs);
  return node;
}

function groupedEvidence(p,d,k) {
  if (!d) return null;
  const groups = d.sections;
  const box = el('div','');
  if (d[k] && (!groups || d.source.startsWith('精读笔记'))) {
    box.append(el('p','',d[k]));
    if (groups) box.append(el('div','source','精读笔记'));
  }
  const items = groups?.[k] || [];
  if (items.length) {
    const offset = box.childElementCount ? 0 : 1;
    if (offset) box.append(entryView(p,d,items[0]));
    if (items.length > offset) {
      const caption = offset ? '展开其余 ' + (items.length-1) + ' 条' : '查看 L2 报告 · ' + items.length + ' 条';
      box.append(el('details','more entries', el('summary','',caption),
        ...items.slice(offset).map(item => entryView(p,d,item))));
    }
  } else if (k === 'testing' && groups) {
    const seen = new Set();
    for (const item of groups.evaluation || []) {
      const x = item.experiment;
      if (!x?.['基准']) continue;
      const scope = ['基准','任务','比较条件'].map(field => x[field]).filter(Boolean).join(' · ');
      if (seen.has(scope)) continue;
      seen.add(scope);
      box.append(el('p','',scope), el('div','source','据实验结果 ' + item.number + ' 的结构化记录'));
    }
  }
  return box.childElementCount ? box : null;
}

function evidence(rows) {
  const grid = el('div', rows.length === 1 ? 'matrix single' : 'matrix');
  const fields = [
    ['路线推断', p => p.routes.join(' · ')],
    ['初筛或速览', (p,d) => d?.summary],
    ...columns.map(([k,label]) => [label, (p,d) => groupedEvidence(p,d,k)]),
    ['摘要提及的数据与基准', p => p.benchmarks.join(' · ')]
  ];
  for (const [label, extract] of fields) {
    const cells = rows.map(([p,d]) => extract(p,d));
    if (!cells.some(Boolean)) continue;
    const line = el('div', 'line', el('h3', '', label));
    cells.forEach((value,i) => line.append(el('div', value ? 'cell' : 'cell missing',
      rows.length > 1 && el('span', 'letter', i ? 'B' : 'A'), value || '未提取到对应信息')));
    grid.append(line);
  }
  if (grid.childElementCount) {
    const box = section('evidence', rows.length === 1 ? '研究内容' : '逐项比较');
    if (rows.some(([,d]) => d?.sections)) {
      box.append(el('p','caption','报告转述与分析均来自已有 L2，实验未经独立复现。编号对应报告内的原文块，可点击的编号有同版本原文锚点。'));
    }
    box.append(grid);
  } else section('evidence', '研究内容').append(note('当前仅有题录或有限摘要，无法进一步比较方法与实验。'));
}
async function showPaper(p, turn) {
  heading('论文关联', p.title);
  if (p.title_zh) content.append(el('p', 'subtitle', p.title_zh));
  const label = el('p', 'status', '正在加载论文依据…');
  content.append(label);
  const d = await detail(p);
  if (turn !== request) return;
  label.remove();
  if (d?.question && (d.sections || d.source.startsWith('精读'))) content.append(el('p', 'prompt', d.question));
  const shortcuts = el('div', 'shortcuts', visit('选另一篇对读', {with:p.id, q:''}), link('研究内容', '#evidence'), link('关联线索', '#links'));
  content.append(record(p,d), shortcuts);
  const related = (d?.relations || []).filter(r => papers.has(r.id));
  const matches = data.comparisons.filter(x => [x.a,x.b].includes(p.id));
  if (matches.length) pairList(section('pairs', '精读对照'), matches);
  const extra = data.analyses.filter(x => [x.a,x.b].includes(p.id));
  if (extra.length) pairList(section('auto','自动技术对照 · 据 L2 报告'),extra);
  evidence([[p,d]]);
  const box = section('links', '关联线索');
  if (!related.length) box.append(note('暂无依据充分的自动关联，可从同一专题继续查找。'));
  else {
    box.append(el('p', 'caption', '系统提出的对读建议，不能据此推断引用关系或性能优劣。'));
    for (const r of related) {
      const other = papers.get(r.id);
      const item = el('div', 'related', el('div', 'meta', r.kind), paperLink(other), el('p', '', r.reason));
      if (r.caution) item.append(el('p', 'limit', r.caution));
      item.append(compare(p.id, r.id, '逐项对照 →'));
      box.append(item);
    }
  }
}
async function showCompare(a,b,turn) {
  const matching = x => x.a === a.id && x.b === b.id || x.a === b.id && x.b === a.id;
  const automatic = data.analyses.find(matching);
  const pair = data.comparisons.find(matching) || automatic;
  if (automatic) activate({auto:''});
  // Preserve the authored left/right order when opening a curated comparison in reverse.
  if (pair && pair.b === a.id) [a,b] = [b,a];
  heading('论文对读', pair?.title || '论文对照');
  if (!pair) activate(null, '自选对读');
  const heads = el('div', 'heads');
  for (const [p,other,id] of [[a,b,'A'],[b,a,'B']]) {
    heads.append(el('div', '', el('span', 'letter', id), paperLink(p),
      el('div', 'meta', level(p), visit('换一篇', {with:other.id, q:''}))));
  }
  content.append(heads);
  const pending = el('p', 'status', '正在加载论文依据…');
  content.append(pending);
  const [x,y] = await Promise.all([detail(a),detail(b)]);
  if (turn !== request) return;
  pending.remove();
  const rel = x?.relations?.find(r => r.id === b.id) || y?.relations?.find(r => r.id === a.id);
  const block = el('div', 'analysis');
  if (pair) {
    const lines = [['共同问题',pair.common],['技术差异',pair.difference],['比较边界',pair.caution],['建议验证',pair.followup]];
    block.append(el('strong', '', automatic ? '自动技术对照 · L2 报告摘录' : '对读分析'));
    if (automatic) block.append(automaticEvidence(automatic));
    for (const [label,text] of lines) if (text) block.append(el('p', '', el('b', '', label), text));
  } else if (rel) {
    block.append(el('strong', '', '系统关联 · ' + rel.kind), el('p', '', rel.reason));
    if (rel.caution) block.append(el('p', '', rel.caution));
  } else block.append('自选对读 · 暂无经核实的技术关联。请先核对任务、数据划分与评测协议。');
  content.append(block);
  const sources = el('div', 'sources', record(a,x), record(b,y));
  [...sources.children].forEach((child,i) => child.firstChild.prepend(el('span','letter',i ? 'B' : 'A')));
  content.append(sources);
  evidence([[a,x],[b,y]]);
  content.append(note('对读分析未核实两篇论文之间的引用或继承关系。请以原文为准。'));
}
function showResults(q, base) {
  heading('论文对读', base ? '选择对读论文' : '全部论文');
  if (base) content.append(el('div', 'chosen', '已选　', paperLink(base)));
  const terms = q.normalize('NFKC').toLowerCase().trim().split(/\s+/).filter(Boolean);
  const results = [...papers.values()].filter(p => p !== base && terms.every(term => p.tokens.includes(term)));
  const count = el('p', 'caption', el('span', '', results.length + ' 篇'), '　按标题、编号、路线或基准搜索');
  count.setAttribute('role','status');
  content.append(count);
  if (!results.length) {
    content.append(note('当前索引中没有匹配的论文。试试更短的关键词。'));
    return;
  }
  let offset = 0;
  const list = el('div');
  const more = button('加载更多', append, 'more-results');
  function append() {
    for (const p of results.slice(offset,offset+30)) list.append(paperRow(p,base?.id));
    offset += 30;
    more.hidden = offset >= results.length;
  }
  do { append(); } while (offset < history.state?.loaded && !more.hidden);
  content.append(list, more);
}
function unavailable() {
  heading('研究洞察', '未找到此内容');
  content.append(note('请确认所选论文版本、专题或周报仍在当前索引中。'), visit('浏览全部论文', {q:''}));
}
function navigation() {
  function addGroup(title, links) {
    if (!links.length) return;
    const nav = el('nav');
    const group = el('optgroup');
    group.label = title;
    for (const [text,params] of links) {
      nav.append(visit(text, params));
      group.append(new Option(text,query(params)));
    }
    $('#sections').append(el('section', '', el('h3', '', title), nav));
    jump.append(group);
  }
  addGroup('研究专题', data.topics.map(t => [t.title,{topic:t.id}]));
  if (data.discovery.length) addGroup('专题发现', [['待核查的新方向',{discover:''}]]);
  addGroup('自然周', data.calendar.map(w => [w.start.slice(5) + ' — ' + w.end.slice(5), {calendar:w.start}]));
  addGroup('滚动七日', data.weeks.map(w => [w.start.slice(5) + ' — ' + w.end.slice(5), {week:w.end}]));
  addGroup('论文对读', [['精读对照',{pairs:''}], ['自动技术对照',{auto:''}], ['全部论文',{q:''}]]);
  $('#sections').append(el('footer', '', el('strong', '', '阅读提示'),
    el('div', '', '路线与关联是系统分析。核对实验条件时，请查看论文页中的原文与报告。')));
  jump.disabled = false;
  jump.onchange = () => go(jump.value);
}
function activate(params, label) {
  jump.querySelector('option:disabled')?.remove();
  if (!params) {
    const current = new Option(label, '');
    current.disabled = true;
    jump.prepend(current);
  }
  const selected = params ? query(params) : '';
  for (const a of document.querySelectorAll('#sections nav a')) {
    if (a.search === selected) a.setAttribute('aria-current','page');
    else a.removeAttribute('aria-current');
  }
  jump.value = selected;
}
async function render() {
  const turn = ++request;
  const state = history.state;
  const params = new URLSearchParams(location.search);
  const get = key => params.get(key);
  const first = topics.get(get('topic') || data.topics[0]?.id);
  $('#back').hidden = !state?.internal;
  if (search.value !== (get('q') || '')) search.value = get('q') || '';
  content.replaceChildren();
  panel.scrollTop = 0;
  if (params.has('compare')) {
    activate({pairs:''});
    const ids = get('compare').split(',');
    const [a,b] = ids.map(id => papers.get(id));
    if (ids.length === 2 && a && b && a !== b && (!get('v') || get('v') === [a.version,b.version].join(','))) {
      await showCompare(a,b,turn);
    }
    else unavailable();
  } else if (params.has('paper')) {
    activate(null, '论文关联');
    const p = papers.get(get('paper'));
    if (p && (!get('v') || String(p.version) === get('v'))) await showPaper(p,turn);
    else unavailable();
  } else if (params.has('q')) {
    activate({q:''});
    const base = papers.get(get('with'));
    if (get('with') && !base) unavailable();
    else showResults(get('q'),base);
  } else if (params.has('calendar')) {
    activate({calendar:get('calendar')});
    const week = data.calendar.find(w => w.start === get('calendar'));
    if (week) showWeek(week,get('topic'),true);
    else unavailable();
  } else if (params.has('discover')) {
    activate({discover:''});
    showDiscovery();
  } else if (params.has('auto')) {
    activate({auto:''});
    showAutomatic();
  } else if (params.has('week')) {
    activate({week:get('week')});
    const week = data.weeks.find(w => w.end === get('week'));
    if (week) showWeek(week, get('topic'));
    else unavailable();
  } else if (params.has('pairs') || !first && !params.has('topic')) {
    activate({pairs:''});
    showPairs();
  } else if (first) {
    activate({topic:first.id});
    showTopic(first);
  } else unavailable();
  if (turn !== request) return;
  if (state?.open) content.querySelectorAll('details').forEach((node,i) => {
    if (!state.open.includes(i)) return;
    node.open = true;
    node.ontoggle?.();
  });
  if (state?.scroll) panel.scrollTop = state.scroll;
  else if (location.hash) document.getElementById(location.hash.slice(1))?.scrollIntoView();
}
function go(href, replace = false) {
  if (!replace) {
    const open = [...content.querySelectorAll('details')].flatMap((node,i) => node.open ? [i] : []);
    const loaded = content.querySelectorAll('.paper-row').length;
    history.replaceState({...history.state, scroll:panel.scrollTop, open, loaded}, '');
  }
  if (replace) history.replaceState({internal:history.state?.internal}, '', href);
  else history.pushState({internal:true}, '', href);
  render().catch(failed);
}
function interact() {
  search.disabled = false;
  search.oninput = () => {
    const params = new URLSearchParams(location.search);
    const filter = {q:search.value};
    if (params.get('with')) filter.with = params.get('with');
    go(query(filter), params.has('q'));
  };
  document.addEventListener('keydown', e => {
    if (e.key === '/' && e.target !== search && !e.ctrlKey && !e.metaKey && !e.altKey) {
      e.preventDefault(); search.focus(); search.select();
    }
  });
  document.addEventListener('click', e => {
    const a = e.target.closest('a[data-page],.shortcuts a[href^="#"]');
    if (!a || e.button || e.ctrlKey || e.metaKey || e.shiftKey || e.altKey) return;
    e.preventDefault();
    go(a.href);
    if (new URL(a.href).searchParams.get('with')) search.focus();
    else content.focus({preventScroll:true});
  });
  window.onpopstate = () => render().catch(failed);
  $('#back').onclick = () => history.back();
  $('#copy').onclick = async () => {
    try { await navigator.clipboard.writeText(location.href); toast('已复制链接'); }
    catch { window.prompt('复制当前页链接', location.href); }
  };
}
function failed() {
  content.replaceChildren(note('研究索引暂时无法读取，请刷新重试。'), link('返回论文库','./?mode=library'));
}
async function init() {
  data = await load('index.json');
  if (data.schema !== 1) throw Error('Unsupported schema');
  for (const t of data.topics) topics.set(t.id, t);
  const index = Object.values(data.papers).sort((a,b) => (b.date || '').localeCompare(a.date || '') || b.id.localeCompare(a.id));
  for (const p of index) {
    if (!/^\d{4}\.\d{4,5}$/.test(p.id)) continue;
    const title = displayTitle(p.title);
    p.tokens = [p.id, pid(p), p.title, title, p.title_zh, ...p.routes, ...p.benchmarks,
      ...p.topics.map(id => topics.get(id)?.title)].join(' ').normalize('NFKC').toLowerCase();
    p.title = title;
    papers.set(p.id, p);
  }
  const valid = item => papers.has(item.a) && papers.has(item.b);
  data.comparisons = data.comparisons.filter(valid);
  data.calendar ||= [];
  data.analyses = (data.analyses || []).filter(valid);
  data.discovery = (data.discovery || []).filter(t => t.examples.every(e => papers.has(e.id)));
  for (const w of data.weeks.concat(data.calendar)) w.items = w.items.filter(valid);
  if (data.asOf) $('#update').textContent = '索引截至 ' + data.asOf;
  navigation();
  interact();
  await render();
}
appearance();
init().catch(failed);
