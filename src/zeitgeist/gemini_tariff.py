"""Current public standard-paid tariffs for the two approved Gemini operations.

The 3.8 Flash table published a dated schedule (a 2026 rate through December 31, the 2027
rate from January 1); once Google drops that wording it publishes one current rate. The
embedding table publishes a current rate only; no validity commitment is invented for either.
"""
from __future__ import annotations
from html.parser import HTMLParser
import hashlib
import time
import httpx
from html import escape
import re

from .automatic_spend import digest
from .spend_guard import SpendBlocked, money

SOURCE_URL = 'https://ai.google.dev/gemini-api/docs/pricing'
MAX_HTML_BYTES = 2_000_000
CURRENCY_PREFIX = re.escape(chr(36))
HYDROGEN_SECTION = 'gemini-4-hydrogen'
NEON_SECTION = 'gemini-4-neon'
EMBEDDING_2_SECTION = 'gemini-embedding-2'
MODELS = {'gemini-3.8-flash': 'gemini-3.8-flash', HYDROGEN_SECTION: 'gemini-4-hydrogen',
          NEON_SECTION: 'gemini-4-neon',
          EMBEDDING_2_SECTION: 'gemini-embedding-2', 'gemini-embedding': 'gemini-embedding-001'}
# Sections of the new models: trouble there leaves the operation out instead of
# making the page unreadable. The old models' sections stay strict.
OPTIONAL_SECTIONS = frozenset({HYDROGEN_SECTION, NEON_SECTION, EMBEDDING_2_SECTION})
# The six Standard rows a Gemini 4 section carries.
GEMINI_4_ROWS = ('input price', 'output price (including thinking tokens)', 'context caching price',
                 'grounding with google search', 'grounding with google maps', 'used to improve our products')


def _text(value):
    return ' '.join(value.split())


def _label(value):
    return _text(value).casefold()


class _PricingTables(HTMLParser):
    """Read semantic headings/model code/standard tables, never execute markup.

    Each optional section is read by its own parser, so its trouble marks only
    that section unreadable and none of its text reaches the other sections.
    """
    def __init__(self, optional=OPTIONAL_SECTIONS):
        super().__init__(convert_charrefs=True)
        self.optional_ids = optional
        self.optional = {}
        self.delegate = None
        self.section = None
        self.tier = None
        self.heading = None
        self.code = None
        self.seen = []
        self.codes = {key: [] for key in MODELS}
        self.scoped_prose = {key: [] for key in MODELS}
        self.tables = []
        self.table = None
        self.table_depth = 0
        self.row = None
        self.cell = None

    def close(self):
        super().close()
        if self.delegate is not None:
            self._end_delegate()

    def _end_delegate(self):
        name, sub = self.delegate
        self.delegate = None
        if self.optional.get(name) is sub and (sub.table is not None or sub.row is not None or sub.cell is not None
                or sub.table_depth != 0 or sub.heading is not None or sub.code is not None):
            self.optional[name] = None

    def _forward(self, handler, *args):
        name, sub = self.delegate
        if self.optional.get(name) is not sub:
            return
        try:
            getattr(sub, handler)(*args)
        except Exception:
            self.optional[name] = None

    def handle_starttag(self, tag, attrs):
        if self.delegate is not None:
            if tag not in ('h2', 'footer'):
                return self._forward('handle_starttag', tag, attrs)
            self._end_delegate()
        if tag == 'h2' and dict(attrs).get('id') in self.optional_ids:
            name = dict(attrs).get('id')
            sub = _PricingTables(optional=())
            # A second heading for the same model makes that model unreadable.
            self.optional[name] = None if name in self.optional else sub
            self.delegate = (name, sub)
            self.section = None
            self.tier = None
            return self._forward('handle_starttag', tag, attrs)
        if tag == 'table':
            self.table_depth += 1
        if tag == 'footer':
            self.section = None
        if tag == 'h2':
            name = dict(attrs).get('id')
            self.section = name if name in MODELS else None
            self.tier = None
            if self.section:
                self.seen.append(self.section)
        elif tag == 'h3':
            self.heading = []
        elif tag == 'code' and self.section and self.tier is None:
            self.code = []
        elif tag == 'table' and self.section and self.tier == 'standard':
            if self.table is not None or 'pricing-table' not in dict(attrs).get('class', '').split():
                raise ValueError('Unexpected standard pricing table')
            self.table = {'section': self.section, 'rows': []}
        elif tag == 'tr' and self.table is not None:
            self.row = []
        elif tag in ('th','td') and self.row is not None:
            if self.cell is not None:
                raise ValueError('Nested pricing cell')
            self.cell = []
        elif tag == 'br' and self.cell is not None:
            self.cell.append(' ')

    def handle_data(self, data):
        if self.delegate is not None:
            return self._forward('handle_data', data)
        if self.section and self.table_depth == 0 and self.heading is None:
            self.scoped_prose[self.section].append(data)
        if self.heading is not None:
            self.heading.append(data)
        if self.code is not None:
            self.code.append(data)
        if self.cell is not None:
            self.cell.append(data)

    def handle_endtag(self, tag):
        if self.delegate is not None:
            return self._forward('handle_endtag', tag)
        if tag == 'h3' and self.heading is not None:
            self.tier = _label(''.join(self.heading))
            self.heading = None
        elif tag == 'code' and self.code is not None:
            self.codes[self.section].append(_text(''.join(self.code)))
            self.code = None
        elif tag in ('th','td') and self.cell is not None:
            self.row.append(_text(''.join(self.cell)))
            self.cell = None
        elif tag == 'tr' and self.row is not None:
            self.table['rows'].append(self.row)
            self.row = None
        elif tag == 'table' and self.table is not None:
            self.tables.append(self.table)
            self.table = None
        if tag == 'table':
            self.table_depth -= 1
            if self.table_depth < 0:
                raise ValueError('Unbalanced pricing tables')


def _rows(parser, section, allowed):
    if parser.seen.count(section) != 1 or parser.codes[section] != [MODELS[section]]:
        raise ValueError('Exact unique model heading and code required')
    tables = [table for table in parser.tables if table['section'] == section]
    if len(tables) != 1:
        raise ValueError('Exact unique Standard pricing table required')
    rows = tables[0]['rows']
    if not rows or [_label(c) for c in rows[0]] != ['', 'free tier', 'paid tier, per 1m tokens in usd']:
        raise ValueError('Explicit paid-tier per-million USD header required')
    paid = {}
    for row in rows[1:]:
        if len(row) != 3:
            raise ValueError('Ambiguous pricing table columns')
        label = _label(row[0])
        # Only this existing annotated label is reviewed. Markers on input or
        # output prices must not disappear before the eligibility/caveat gate.
        if label == 'grounding with google search*':
            label = 'grounding with google search'
        if label not in allowed or label in paid:
            raise ValueError('Unreviewed or duplicate price condition')
        paid[label] = row[2]
    if set(paid) != set(allowed):
        raise ValueError('Required standard price rows missing')
    return paid, {'scoped_model_caveats': _text(' '.join(parser.scoped_prose[section])),
                  'standard_rows': rows}


def _optional_operation(parser, section, allowed, operation):
    """(operation, conditions) for a new model's section, or None when it is absent or
    does not read cleanly to the exact expected shape. Never raises."""
    sub = parser.optional.get(section)
    if sub is None:
        return None
    try:
        paid, conditions = _rows(sub, section, allowed)
        return operation(paid), conditions
    except Exception:
        return None


def _current_rate(value):
    match = re.fullmatch(CURRENCY_PREFIX + r'(\d+(?:\.\d+)?)', value)
    if not match or money(match[1]) <= 0:
        raise ValueError('Unrecognized current rate')
    return format(money(match[1]).normalize(), 'f')


def _dated_rate(value):
    match = re.fullmatch(CURRENCY_PREFIX + r'(\d+(?:\.\d+)?) through December 31, 2026\. ' + CURRENCY_PREFIX + r'(\d+(?:\.\d+)?) starting January 1, 2027\.', value)
    if not match or money(match[1]) <= 0 or money(match[2]) <= 0:
        raise ValueError('Unrecognized published generation pricing schedule')
    return format(money(match[1]).normalize(),'f'), format(money(match[2]).normalize(),'f')


def _flash_operation(paid):
    """3.8 Flash's rates: the dated 2026/2027 schedule, or one current rate per row once Google drops it.

    Both rows must take the same form; a mix raises. The dated contract is unchanged, so its digest is too.
    """
    rows = paid['input price'], paid['output price (including thinking tokens)']
    try:
        (input_rate, future_input), (output_rate, future_output) = map(_dated_rate, rows)
    except ValueError:
        return _current_only_operation('gemini-3.8-flash')(paid)
    return {'model':'gemini-3.8-flash','input_token_usd_per_million':input_rate,
        'output_token_usd_per_million':output_rate,'output_includes_thinking':True,
        'published_current_rate_through_date':'2026-12-31',
        'published_future_rate_from_date':'2027-01-01',
        'future_input_token_usd_per_million':future_input,
        'future_output_token_usd_per_million':future_output}


def _markdoc_section(identity, heading, content):
    output = []
    output.append('<h2 id="'+identity+'">'+escape(_heading_title(heading))+'</h2>')
    # The model link is required exactly once before the first tab.
    intro = content.split('{% tabs %}', 1)[0]
    codes = re.findall(r'`([^`]+)`', intro)
    if codes != [MODELS[identity]]:
        raise ValueError('Exact model identity required')
    # Only the grounding label's footnote marker is reviewed (_rows maps it); any other sup in a cell raises.
    content = re.sub(r'(?m)^([ \t]*\* Grounding with Google Search)\{% sup %\}\*\{% /sup %\}[ \t]*(?=\n)', r'\1*', content)
    tokens = re.split(r'({%.*?%})', content, flags=re.S)
    in_table = False
    tier = None
    for token in tokens:
        if token.startswith('{%'):
            if token == '{% table %}':
                if in_table: raise ValueError('Nested table')
                in_table = True
            elif token == '{% /table %}':
                if not in_table: raise ValueError('Unbalanced table')
                in_table = False
            elif token.startswith('{% tab title='):
                title = re.fullmatch(r'{% tab title="([^"]+)" %}', token)
                if not title: raise ValueError('Malformed tier')
                tier = title[1]
                output.append('<h3>'+escape(tier)+'</h3>')
            elif in_table and tier == 'Standard':
                # No hidden annotations/conditions in a price cell.
                raise ValueError('Unexpected table markup')
            continue
        if in_table and tier != 'Standard':
            continue
        text = _unlink(token)
        if in_table:
            rows = re.split(r'(?m)^\s*---\s*(?=\n|\Z)', text)
            output.append('<table class="pricing-table">')
            for row in rows:
                cells = re.split(r'(?m)^\s*\* ', row)
                if cells[0].strip() or len(cells) != 4:
                    raise ValueError('Exactly three cells required')
                values = [_text(c) for c in cells[1:]]
                if values[0] == 'Feature': values[0] = ''
                output.append('<tr>'+''.join('<td>'+escape(v)+'</td>' for v in values)+'</tr>')
            output.append('</table>')
        else:
            output.append(_prose(text))
    if in_table: raise ValueError('Unclosed table')
    return output


# A model section's anchor, in each syntax Google has published: Markdoc
# {% id="x" %} and Markdown attribute lists {#x} (spacing tolerated).
_ANCHOR = re.compile(r'\{%\s*id="([^"]+)"\s*%\}|\{\s*#([A-Za-z0-9._-]+)\s*\}')
# The tier labels Google publishes. Anything else above a table (a caption, a
# heading, a sentence) is refused, so a moved or new label cannot pass another
# tier's rate off as Standard.
_TIER_LABELS = frozenset({'Standard', 'Batch', 'Flex', 'Priority', 'Contributor'})
_LINK = re.compile(r'\[([^\]]+)\]\([^)]*\)')


def _unlink(text):
    """Resolve Markdown links to their visible text without discarding words."""
    return _LINK.sub(r'\1', text)


def _section_id(heading):
    match = _ANCHOR.search(heading)
    return match and (match[1] or match[2])


def _heading_title(heading):
    return _ANCHOR.sub('', heading).strip()


def _prose(text):
    """Escape scoped prose; keep inline code so model validation works."""
    text = escape(_unlink(text))
    text = re.sub(r'`([^`]+)`', r'<code>\1</code>', text)
    text = re.sub(r'(?m)^\s*\*(<code>.*?</code>)\*', r'\1', text)
    return text


def _canonical_table(rows):
    """The one table shape _PricingTables reads, whatever form the page used."""
    out = ['<table class="pricing-table">']
    for cells in rows:
        values = [_text(_unlink(c)) for c in cells]
        if values and values[0] == 'Feature': values[0] = ''
        out.append('<tr>'+''.join('<td>'+escape(v)+'</td>' for v in values)+'</tr>')
    out.append('</table>')
    return out


class _TableCells(HTMLParser):
    """Rows of cell text from one HTML table; nested tables or stray cells raise."""
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.rows, self.row, self.cell, self.depth, self.marked = [], None, None, 0, False

    def handle_starttag(self, tag, attrs):
        if tag == 'table':
            self.depth += 1
            if self.depth > 1: raise ValueError('Nested pricing table')
        elif tag == 'tr':
            if self.row is not None: raise ValueError('Nested pricing row')
            self.row = []
        elif tag in ('th', 'td'):
            if self.row is None or self.cell is not None: raise ValueError('Stray pricing cell')
            self.cell = []
        elif tag == 'br' and self.cell is not None:
            self.cell.append(' ')
        elif tag == 'sup' and self.cell is not None:
            self.marked = True

    def handle_data(self, data):
        if self.cell is not None:
            self.cell.append(data)
        elif data.strip() and self.depth:
            raise ValueError('Text outside a pricing cell')

    def handle_endtag(self, tag):
        if tag in ('th', 'td') and self.cell is not None:
            text = ''.join(self.cell)
            # Only the reviewed grounding label carries a footnote marker; a marker
            # anywhere else is an unreviewed condition.
            if self.marked and _label(text) != 'grounding with google search*':
                raise ValueError('Unreviewed footnote marker in a pricing cell')
            self.row.append(text); self.cell = None; self.marked = False
        elif tag == 'tr' and self.row is not None:
            self.rows.append(self.row); self.row = None
        elif tag == 'table':
            self.depth -= 1

    def close(self):
        super().close()
        if self.depth or self.row is not None or self.cell is not None:
            raise ValueError('Unclosed pricing table')


def _html_table_section(identity, heading, content):
    """A Markdown section whose tiers are plain label lines over HTML tables."""
    output = ['<h2 id="'+identity+'">'+escape(_heading_title(heading))+'</h2>']
    parts = re.split(r'(<table\b.*?</table>)', content, flags=re.S | re.I)
    if re.search(r'</?table\b', ''.join(parts[0::2]), re.I):
        raise ValueError('Unbalanced pricing table')
    seen = set()
    for index in range(0, len(parts), 2):
        text, table = parts[index], parts[index+1] if index+1 < len(parts) else None
        tier = None
        if table is not None:
            # The label is the last line above the table. Another tier may put a
            # quoted note between them; a note above Standard is an unreviewed condition.
            lines = text.split('\n')
            at = len(lines) - 1
            quoted = False
            while at >= 0 and (not lines[at].strip() or lines[at].lstrip().startswith('>')):
                quoted = quoted or bool(lines[at].strip())
                at -= 1
            tier = lines[at].strip() if at >= 0 else ''
            if tier not in _TIER_LABELS or tier in seen or (quoted and tier == 'Standard'):
                raise ValueError('Pricing table without one reviewed tier label')
            seen.add(tier)
            text = '\n'.join(lines[:at] + lines[at+1:])
        # A label anywhere but directly above a table means the tiers have moved.
        if any(line.strip() in _TIER_LABELS for line in text.split('\n')):
            raise ValueError('Tier label away from its table')
        if index == 0 and re.findall(r'`([^`]+)`', text) != [MODELS[identity]]:
            raise ValueError('Exact model identity required')
        output.append(_prose(text))
        if table is None:
            continue
        output.append('<h3>'+escape(tier)+'</h3>')
        if tier == 'Standard':
            cells = _TableCells(); cells.feed(table); cells.close()
            output.extend(_canonical_table(cells.rows))
    return output


def _markdown_html(body):
    """Parse only the reviewed model sections of a Markdown page; never execute markup.

    Each section is read in whichever table form it uses (Markdoc tags or HTML
    tables) and converted to the semantic HTML the strict validator reads.
    Retain all scoped prose (including other-tier caveats) in the contract fingerprint.
    """
    sections = re.split(r'(?m)^## ', body)
    output = []
    for section in sections[1:]:
        heading, _, content = section.partition('\n')
        identity = _section_id(heading)
        if identity not in MODELS:
            continue
        reader = _markdoc_section if '{% table %}' in content else _html_table_section
        try:
            output.extend(reader(identity, heading, content))
        except Exception:
            # A new model's unreadable section is left out whole; an old model's raises.
            if identity not in OPTIONAL_SECTIONS:
                raise
    return ''.join(output)


def _is_markdown(body):
    start = body.lstrip()
    return (start.startswith('> ## AI Agent Context') or start.startswith('# Gemini Developer API pricing')
            or any(_section_id(line) for line in re.findall(r'(?m)^## ([^\n]*)', body)))


def _current_only_operation(model):
    """A section's current text rates, when it publishes no dated schedule."""
    return lambda paid: {'model':model,'input_token_usd_per_million':_current_rate(paid['input price']),
        'output_token_usd_per_million':_current_rate(paid['output price (including thinking tokens)']),
        'output_includes_thinking':True,'published_rate_schedule':'current_only'}


def normalize_gemini_tariff(html):
    """Normalize exact standard generation+embedding rows, excluding other models.

    Batch/Flex/Priority, free-tier values, caching storage and grounding are not
    admitted by this contract or the bounded SDK policy. New paid row labels,
    conditional input/output prices and ambiguous model/table identities reject.
    All model-scoped outside-table caveats through the next model/footer and
    full Standard row terms are bound, including caching/grounding eligibility
    conditions. Prices in other traffic-tier tables remain outside the digest.
    """
    try:
        if not isinstance(html,str) or len(html.encode('utf-8')) > MAX_HTML_BYTES:
            raise ValueError('Invalid public pricing body')
        if _is_markdown(html):
            html = _markdown_html(html)
        parser = _PricingTables(); parser.feed(html); parser.close()
        generation, generation_conditions = _rows(parser, 'gemini-3.8-flash', (
            'input price','output price (including thinking tokens)','context caching price',
            'grounding with google search','grounding with google maps','used to improve our products'))
        hydrogen = _optional_operation(parser, HYDROGEN_SECTION, GEMINI_4_ROWS, _current_only_operation('gemini-4-hydrogen'))
        neon = _optional_operation(parser, NEON_SECTION, GEMINI_4_ROWS, _current_only_operation('gemini-4-neon'))
        # Other-modality rows are bound as labels only; only the text rate is emitted.
        embedding_2 = _optional_operation(parser, EMBEDDING_2_SECTION, (
            'text input price','image input price','audio input price','video input price',
            'used to improve our products'),
            lambda paid: {'model':'gemini-embedding-2','input_token_usd_per_million':_current_rate(paid['text input price']),
                'billing_basis':'input_tokens','input_modalities':['text'],'output_type':'embedding'})
        embedding, embedding_conditions = _rows(parser, 'gemini-embedding', ('input price','used to improve our products'))
        match = re.fullmatch(CURRENCY_PREFIX + r'(\d+(?:\.\d+)?)', embedding['input price'])
        if not match or money(match[1]) <= 0:
            raise ValueError('Unrecognized current input-only embedding tariff')
        operations = {
            'generate_content:gemini-3.8-flash':_flash_operation(generation),
            'embed_content:gemini-embedding-001':{
                'model':'gemini-embedding-001','input_token_usd_per_million':format(money(match[1]).normalize(),'f'),
                'billing_basis':'input_tokens','input_modalities':['text'],'output_type':'embedding'}}
        conditions = {'gemini-3.8-flash':generation_conditions, 'gemini-embedding-001':embedding_conditions}
        if hydrogen is not None:
            operations['generate_content:gemini-4-hydrogen'], conditions['gemini-4-hydrogen'] = hydrogen
        if neon is not None:
            operations['generate_content:gemini-4-neon'], conditions['gemini-4-neon'] = neon
        if embedding_2 is not None:
            operations['embed_content:gemini-embedding-2'], conditions['gemini-embedding-2'] = embedding_2
        return {'schema_version':2,'provider':'gemini','api':'gemini_developer_api',
            'currency':'USD','service_tier':'paid_standard','unit':'1000000_tokens',
            'operations':operations,'standard_conditions':conditions,
            'excluded_features':['batch','flex','priority','contributor','grounding','explicit_cache_storage']}
    except (ValueError,TypeError,KeyError,AttributeError,RecursionError):
        raise SpendBlocked('Public Gemini tariff is unavailable, ambiguous or changed') from None


from .public_tariff_http import public_get as _public_get


def observe_gemini_tariff(client, *, now):
    """One anonymous fixed-origin public GET; usable as price_snapshots['gemini']."""
    try:
        sensitive = {'authorization','proxy-authorization','x-key','x-goog-api-key'}
        if now.tzinfo is None or getattr(client,'auth',None) is not None or any(str(k).lower() in sensitive for k in getattr(client,'headers',{})):
            raise ValueError('Anonymous client and real timezone-aware observation clock required')
        response = _public_get(client, SOURCE_URL)
        resolved_url = SOURCE_URL
        if str(response.url) == SOURCE_URL and response.status_code in (301, 308) and response.headers.get('location') == 'https://aistudio.google.com/docs/pricing':
            resolved_url = 'https://aistudio.google.com/docs/pricing'
            response = _public_get(client, resolved_url)
        allowed_types = {'text/html'} if resolved_url == SOURCE_URL else {'text/plain', 'text/markdown'}
        if response.status_code != 200 or str(response.url) != resolved_url or response.headers.get('content-type','').split(';',1)[0].strip().lower() not in allowed_types:
            raise ValueError('Reviewed fixed-origin pricing representation required')
        raw=response.content
        if not isinstance(raw,bytes) or len(raw)>MAX_HTML_BYTES:
            raise ValueError('Public pricing byte ceiling exceeded')
        contract=normalize_gemini_tariff(raw.decode('utf-8'))
        return {'source_url':SOURCE_URL,'observed_at':now.isoformat(),'sha256':digest(contract),
            'contract':contract,'source_body_sha256':hashlib.sha256(raw).hexdigest(),
            'resolved_source_url':resolved_url, 'parser_version':'gemini-tariff-v5'}
    except SpendBlocked:
        raise
    except Exception:
        raise SpendBlocked('Public Gemini tariff observation unavailable; no price inferred') from None
