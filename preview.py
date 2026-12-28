from pathlib import Path
import sys

root = Path(__file__).resolve().parent
sys.path.insert(0, str(root / 'scripts'))
from generate_page import parse_digest_md, render_page
from generate_html import render_index

dst = root / 'preview'
(dst / 'digests' / 'assets' / 'css').mkdir(parents=True, exist_ok=True)
css = Path('digests/assets/css/newsroom.css')
(dst / css).write_bytes((root / css).read_bytes())
source = root / 'examples/sample.md'
day = '2025-01-06'
data = parse_digest_md(source.read_text(encoding='utf-8'))
page = render_page(day, data)
(dst / 'digests' / (day + '.html')).write_text(page, encoding='utf-8')
(dst / 'index.html').write_text(render_index([(day, source)], 1, 1, latest=(day, source)), encoding='utf-8')
print('Open preview/index.html')
