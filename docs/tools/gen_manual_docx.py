"""由 manual.md 生成可跳转的 Word 手册，可选输出同内容离线网页。"""
from argparse import ArgumentParser
from base64 import b64encode
from functools import lru_cache
import re
from dataclasses import dataclass
from html import escape
from itertools import groupby
from pathlib import Path

from docx import Document
from docx.image.image import Image
from docx.enum.table import WD_CELL_VERTICAL_ALIGNMENT
from docx.enum.text import WD_ALIGN_PARAGRAPH, WD_TAB_ALIGNMENT, WD_TAB_LEADER
from docx.oxml import OxmlElement
from docx.oxml.ns import qn
from docx.shared import Pt, RGBColor

DOCS = Path(__file__).resolve().parents[1]
OUT = DOCS / '18-平台用户使用手册.docx'
TITLE = 'AI 自动化测试平台用户使用手册'
INTRO = '按手头的任务选一节。每节都说明从哪里开始、操作后会看到什么，以及遇到不同状态时怎样继续。'
VERSION = '10.0'
ASSETS = DOCS / 'assets' / 'manual-v10'
ORIGINAL = Path(__file__).with_name('manual-example.txt').read_text(encoding='utf-8').strip()
DATE = '2026 年 12 月 31 日'
BLACK, DARK, GRAY, TEAL, BLUE = '000000', '203549', '475F71', '06645E', '15577C'
WIDTH = 504
ASIAN, LATIN = 'Hiragino Sans GB', 'Arial'


@dataclass
class Task:
    no: int
    group: str
    name: str
    path: str
    intro: str
    figure: str
    caption: str
    steps: list
    rows: list
    note: list

    @property
    def key(self):
        return f'task{self.no:02}'


def load():
    tasks = []
    group = ''
    raw = Path(__file__).with_name('manual.md').read_text(encoding='utf-8')
    for block in raw.strip().split('\n\n'):
        lines = block.strip().splitlines()
        if lines[0].startswith('# '):
            group = lines.pop(0)[2:].strip()
        if not group or not lines[0].startswith('## '):
            raise ValueError(f'缺少章节或任务名 {lines[0]}')
        name, path = lines.pop(0)[3:].split(' | ')
        intro = lines.pop(0)
        if not lines[0].startswith('@ '):
            raise ValueError(f'「{name}」缺截图')
        figure, caption = lines.pop(0)[2:].split(' | ')
        if not re.fullmatch('[a-z][a-z0-9-]*', figure) or not caption.strip():
            raise ValueError(f'请检查「{name}」的截图文件名和图注')
        screen(figure)
        steps = [line[2:].split(' | ') for line in lines if line.startswith('- ')]
        rows = [[t.strip() for t in line.strip('|').split('|')] for line in lines
                if line.startswith('|') and not line.startswith('|---')]
        note = lines[-1][2:].split(' | ')
        if (len(steps) != 3 or any(len(s) != 2 for s in steps) or
                not lines[-1].startswith('> ') or len(note) != 2 or not rows or
                len(rows[0]) not in (2, 3) or any(len(r) != len(rows[0]) for r in rows) or
                len(lines) != len(steps) + len(rows) + 2):
            raise ValueError(f'请检查「{name}」下的步骤、表格和提示')
        tasks.append(Task(len(tasks) + 1, group, name, path, intro, figure, caption, steps, rows, note))
    return tasks


def elem(tag, **kwargs):
    x = OxmlElement('w:'+tag)
    for k, v in kwargs.items():
        x.set(qn('w:'+k), str(v))
    return x


def typeface(node, sz, color, bold=False):
    f = node.font
    f.name, f.size, f.color.rgb, f.bold = LATIN, Pt(sz), RGBColor.from_string(color), bold
    pr = node._element.get_or_add_rPr()
    fonts = pr.rFonts
    for k in ('asciiTheme','hAnsiTheme','eastAsiaTheme','cstheme'):
        fonts.attrib.pop(qn('w:'+k), None)
    fonts.set(qn('w:eastAsia'), ASIAN)
    pr.append(elem('lang', val='en-US', eastAsia='zh-CN'))
    return node


def write(p, s, sz=11.5, color=DARK, bold=False):
    return typeface(p.add_run(s), sz, color, bold)


def para(doc, height=19, before=0, after=0, style='Normal', new=False, center=False):
    p = doc.add_paragraph(style=style)
    fmt = p.paragraph_format
    fmt.line_spacing = Pt(height)
    fmt.space_before, fmt.space_after = Pt(before), Pt(after)
    fmt.keep_together = fmt.keep_with_next = fmt.widow_control = False
    fmt.page_break_before = new
    if center:
        p.alignment = WD_ALIGN_PARAGRAPH.CENTER
    pr = p._p.get_or_add_pPr()
    pr.append(elem('snapToGrid', val=0))
    return p


def bookmark(p, key, n):
    p._p.append(elem('bookmarkStart', id=n, name=key))
    p._p.append(elem('bookmarkEnd', id=n))


def link(p, key, string, sz, color, bold=False):
    a = elem('hyperlink', anchor=key, history=1)
    a.append(write(p, string, sz, color, bold)._r)
    p._p.append(a)


def page_field(p):
    fld = elem('fldSimple', instr=' PAGE ')
    fld.append(write(p, '1', 9.5, TEAL, True)._r)
    p._p.append(fld)


def shell(doc):
    props = doc.core_properties
    props.title, props.author, props.version = TITLE, 'AI 自动化测试平台', VERSION
    props.subject, props.comments = INTRO, ''
    section = doc.sections[0]
    section.page_width, section.page_height = Pt(595.3), Pt(841.9)
    section.left_margin = section.right_margin = Pt(45.65)
    section.top_margin = section.bottom_margin = Pt(46)
    section.header_distance = section.footer_distance = Pt(21)
    for style in ('Normal', 'Title', 'Heading 1', 'Heading 2', 'Header', 'Footer'):
        typeface(doc.styles[style], 11.5, BLACK)
    # Word's default Title style may add a blue rule under the title.
    title_props = doc.styles['Title'].element.get_or_add_pPr()
    for border in title_props.findall(qn('w:pBdr')):
        title_props.remove(border)
    header = section.header.paragraphs[0]
    header.style = 'Normal'
    header.paragraph_format.tab_stops.add_tab_stop(Pt(WIDTH), WD_TAB_ALIGNMENT.RIGHT)
    write(header, 'AI 自动化测试平台', 9, TEAL, True)
    write(header, '\t使用手册   /   '+VERSION, 9, GRAY)
    footer = section.footer.paragraphs[0]
    footer.style = 'Normal'
    footer.paragraph_format.tab_stops.add_tab_stop(Pt(WIDTH), WD_TAB_ALIGNMENT.RIGHT)
    link(footer, 'contents', '返回目录', 9, BLUE, True)
    write(footer, '    /    ', 9, GRAY)
    link(footer, 'practice', '九段练习原文', 9, BLUE)
    write(footer, '    /    '+DATE+'\t', 9, GRAY)
    page_field(footer)


@lru_cache(maxsize=None)
def screen(key):
    path = ASSETS / (key + '.png')
    img = Image.from_file(str(path))
    return path, img.px_width, img.px_height


def picture(doc, key, caption, width, height, *, first=False):
    path, w, h = screen(key)
    size = min(width, height * w / h, w * 0.72)
    p = doc.paragraphs[0] if first else para(doc)
    p.alignment = WD_ALIGN_PARAGRAPH.CENTER
    fmt = p.paragraph_format
    fmt.line_spacing = 1.0
    fmt.space_before = fmt.space_after = Pt(0)
    shape = p.add_run().add_picture(str(path), width=Pt(size))
    shape._inline.docPr.set("descr", caption)
    write(para(doc, 13, before=4, after=3), caption, 9.2, GRAY)


def cover(doc):
    write(para(doc, 24, before=9), '快速上手      /      在本机试一次', 11, TEAL, True)
    write(para(doc, 46, after=4, style='Title'), TITLE, 26, DARK, True)
    write(para(doc, 20, after=15), '先用一条报销规则看懂边界，再用九段练习完成审核和导出。', 12.5, GRAY)
    write(para(doc, 24), '报销金额超过500元时需经理审批，否则无需经理审批。', 14, BLUE, True)
    write(para(doc, 17, after=9), '点工作台「粘贴需求」，输入上面这句话。停下输入，等待本机预览。', 11)
    picture(doc, 'first', '相邻两档金额只差一分钱。500 元刚好等于门槛，500.01 元才需要经理审批。', WIDTH, 180)
    write(para(doc, 25, before=12), '接下来，你想做什么？', 15, DARK, True)
    routes = [
        ('task04', '先试一条短需求', '看草稿、找操作步骤，选好项目后再保存。'),
        ('task06', '我有现成文档', '上传、确认版本，选择本机起草或文档分析。'),
        ('task09', '我要交付 Excel', '逐条核实规则、测试点、用例与导出范围。'),
        ('task16', '我要检查设计质量', '定位质量问题，在评测中心抽查并复测。'),
        ('task21', '我要执行自动化', '选择接口或浏览器环境，先检查目标和范围。'),
        ('task29', '我要提交实测结果', '对齐构建、环境和证据，标注失败和未验证项。'),
    ]
    for key, title, summary in routes:
        p = para(doc, 23)
        p.paragraph_format.tab_stops.add_tab_stop(Pt(144))
        link(p, key, title, 11.5, BLUE, True)
        write(p, '\t'+summary, 10.8)
    write(para(doc, 20, before=12), '阅读提示', 11, TEAL, True)
    write(para(doc, 17), '截图来自本版平台的隔离演练。编号与数据仅作示例。手册中的“已通过”要结合页面理解，设计复核、规则评测和业务执行各有自己的结果。', 10.8)
    p = para(doc, 23, before=10)
    link(p, 'contents', '浏览全部任务  →', 11.3, BLUE, True)
    write(p, '        ')
    link(p, 'practice', '复制九段练习原文  →', 11.3, BLUE, True)


def contents(doc, tasks):
    title = para(doc, 34, new=True, style='Heading 1')
    bookmark(title, 'contents', 0)
    write(title, '按任务查找', 21, DARK, True)
    write(para(doc, 17, after=3), '点击任务名跳转。每页底部都能返回目录或打开练习原文。', 10.5, GRAY)

    def entry(key, label, page):
        p = para(doc, 15.9)
        p.paragraph_format.tab_stops.add_tab_stop(
            Pt(WIDTH-3), WD_TAB_ALIGNMENT.RIGHT, WD_TAB_LEADER.DOTS)
        link(p, key, label, 10.8, BLUE)
        write(p, '\t')
        link(p, key, str(page), 10, GRAY)

    for group, members in groupby(tasks, lambda item: item.group):
        write(para(doc, 20.5, before=4), group, 11.4, TEAL, True)
        for t in members:
            entry(t.key, f'{t.no:02}    {t.name}', t.no + 2)
    write(para(doc, 20, before=5), '跟做材料', 11.4, TEAL, True)
    entry('practice', '九段练习原文与结果核对', len(tasks)+3)


def practice(doc):
    p = para(doc, 20, new=True)
    bookmark(p, 'practice', 1000)
    write(p, '附录     /     跟做材料', 10, TEAL, True)
    write(para(doc, 36, after=9, style='Heading 1'), '九段练习原文与结果核对', 21, DARK, True)
    write(para(doc, 18, after=10), '新建一个演练项目。复制下方九行文字，保持原有换行，粘贴到「新增需求」。确认未勾选模型补充，等本机预览完成。', 11.5)
    for line in ORIGINAL.splitlines():
        p = para(doc, 22.5)
        write(p, line, 11.5)
    write(para(doc, 24, before=14, after=4), '按顺序核对', 13, TEAL, True)
    action_table(doc, [
        ['位置', '这组练习应看到的结果'],
        ['本机预览', '一份准备单、九条规则、27 项明确检查和 9 个问题'],
        ['集中核对测试点', '9 个测试点。取消后重新打开，确认前没有新增用例'],
        ['用例复核', '各条规则依次对应 2、3、4、4、2、5、2、3、2 条用例'],
        ['导出确认', '全部复核通过后，原文 9/9、检查 27/27、待答 9 项'],
        ['Excel', '一行表头和 27 行用例。步骤里有判定和追问，预期保留原句'],
    ])
    write(para(doc, 20, before=15), '再试一个反例', 11.5, TEAL, True)
    write(para(doc, 16.5), '另开草稿，输入“离职交接清单每页最多展示 25 条记录。离职交接清单支持分页，单页最多 12 条。” 两句的上限不同，应先核对冲突。练习后取消即可。', 10.7)
    p = para(doc, 21, before=12)
    link(p, 'task05', '回到九条规则的判定说明  →', 11, BLUE, True)


def action_table(doc, rows):
    widths = (147, 357) if len(rows[0]) == 2 else (138, 152, 214)
    if len(rows[0]) == 3 and rows[0][1] == '项数':
        widths = (154, 67, 283)
    tbl = doc.add_table(rows=0, cols=len(widths))
    tbl.autofit = False
    for col, width in zip(tbl.columns, widths):
        col.width = Pt(width)
    props = tbl._tbl.tblPr
    borders = elem('tblBorders')
    for side in ('top', 'left', 'bottom', 'right', 'insideH', 'insideV'):
        borders.append(elem(side, val='single', sz=4, color='D9D9D9'))
    props.append(borders)
    margins = elem('tblCellMar')
    for side, amount in [('top', 74), ('bottom', 74), ('left', 142), ('right', 142)]:
        margins.append(elem(side, w=amount, type='dxa'))
    props.append(margins)
    for i, items in enumerate(rows):
        row = tbl.add_row()
        pr = row._tr.get_or_add_trPr()
        pr.append(elem('cantSplit'))
        if i == 0:
            pr.append(elem('tblHeader'))
        for j, (cell, text) in enumerate(zip(row.cells, items)):
            cell.width = Pt(widths[j])
            cell.vertical_alignment = WD_CELL_VERTICAL_ALIGNMENT.CENTER
            fill = '204565' if not i else ('EFF5FA' if i % 2 == 0 else 'FFFFFF')
            cell._tc.get_or_add_tcPr().append(elem('shd', fill=fill))
            p = cell.paragraphs[0]
            fmt = p.paragraph_format
            fmt.line_spacing, fmt.space_before, fmt.space_after = Pt(15.55), Pt(0), Pt(0)
            write(p, text, 10.45, 'FFFFFF' if not i else DARK, i == 0)


def task_page(doc, t):
    p = para(doc, 18, new=True, after=3)
    bookmark(p, t.key, t.no)
    write(p, f'{t.no:02}    /    {t.group}', 10, TEAL, True)
    write(p, '     ·     '+t.path, 9.6, GRAY)
    write(para(doc, 33, after=5, style='Heading 1'), t.name, 20, DARK, True)
    write(para(doc, 17.8, after=9), t.intro, 11.3)
    _, w, h = screen(t.figure)
    side = h/w >= .97
    if side:
        block = doc.add_table(rows=1, cols=2)
        block.autofit = False
        props = block._tbl.tblPr
        margins = elem('tblCellMar')
        for name in ['top', 'bottom', 'left', 'right']:
            margins.append(elem(name, w=0, type='dxa'))
        props.append(margins)
        steps, fig = block.rows[0].cells
        for i, width in enumerate((235, 269)):
            block.columns[i].width = block.cell(0,i).width = Pt(width)
            block.cell(0,i).vertical_alignment = WD_CELL_VERTICAL_ALIGNMENT.TOP
        picture(fig, t.figure, t.caption, 267, 312, first=True)
    else:
        picture(doc, t.figure, t.caption, WIDTH, 270 if h/w > .63 else 233)
        steps = doc
    for n, (name, body) in enumerate(t.steps, 1):
        if side:
            p = steps.paragraphs[0] if n==1 else para(steps, 18, before=8)
            fmt = p.paragraph_format
            fmt.space_before, fmt.space_after = Pt(0 if n==1 else 8), Pt(1.5)
            fmt.line_spacing = Pt(18)
            write(p, f'{n}   {name}', 11.7, TEAL, True)
            p = para(steps, 15.5)
            p.paragraph_format.right_indent = Pt(13)
            write(p, body, 10.85)
        else:
            p = para(doc, 16.9, before=5)
            write(p, f'{n}    {name}　', 11.2, TEAL, True)
            write(p, body, 11)
    para(doc, 11)
    action_table(doc, t.rows)
    p = para(doc, 16.5, before=10)
    write(p, t.note[0]+'　', 10.7, TEAL, True)
    write(p, t.note[1], 10.5)
    if t.figure == 'nine':
        link(para(doc, 17, before=5), 'practice', '前往附录，复制九段练习原文  →', 10.6, BLUE, True)


def inline_figure(key, caption):
    path, w, h = screen(key)
    image = b64encode(path.read_bytes()).decode("ascii")
    return (f'<figure><button class="zoom" type="button" aria-label="放大截图 · {escape(caption)}">'
            f'<img src="data:image/png;base64,{image}" alt="{escape(caption)}" width="{w}" height="{h}">'
            f'</button><figcaption>{escape(caption)} <span>点图放大</span></figcaption></figure>')


def offline(tasks, dest):
    """用本地锚点和原生搜索，断网时也能查到按钮和状态。"""
    toc = ['<a href="#quick"><small>↗</small>用一条规则上手</a>',
           '<a href="#practice"><small>↗</small>复制九段练习原文</a>']
    body = [f"""
<article id="quick">
  <div class="path">快速上手　/　在本机试一次</div>
  <h2>先试一条报销规则</h2>
  <p>点工作台「粘贴需求」，把下方原文粘贴到「新增需求」。停下输入，等本机预览。</p>
  <div class="source"><p>报销金额超过500元时需经理审批，否则无需经理审批。</p>
    <button class="copy" type="button">复制示例</button><span role="status"></span></div>
  {inline_figure('first','相邻两档金额只差一分钱。500 元等于门槛，500.01 元才超过门槛。')}
  <p>截图来自本版平台的隔离演练，编号和内容仅作示例。设计复核、规则评测和实际执行分别记录。</p>
  <div class="links"><a href="#task04">粘贴自己的需求 →</a>
    <a href="#task06">从文档开始 →</a><a href="#practice">练习九段原文 →</a></div>
</article>"""]
    for group, items in groupby(tasks, lambda item: item.group):
        toc.append(f'<h2>{escape(group)}</h2>')
        for t in items:
            name = escape(t.name)
            toc.append(f'<a href="#{t.key}"><small>{t.no:02}</small>{name}</a>')
            steps = ''.join(f'<li><h3>{escape(key)}</h3>{escape(val)}</li>' for key, val in t.steps)
            head = ''.join(f'<th scope="col">{escape(c)}</th>' for c in t.rows[0])
            rows = ''.join('<tr>'+''.join(f'<td>{escape(c)}</td>' for c in r)+'</tr>' for r in t.rows[1:])
            body.append(f"""
<article id="{t.key}">
  <div class="path">{t.no:02}　{escape(group)}　/　{escape(t.path)}</div>
  <h2>{name}</h2><p class="intro">{escape(t.intro)}</p>
  {inline_figure(t.figure, t.caption)}
  <ol>{steps}</ol>
  <table><thead><tr>{head}</tr></thead><tbody>{rows}</tbody></table>
  <aside><h3>{escape(t.note[0])}</h3>{escape(t.note[1])}</aside>
  <div class="links"><a href="#top">回到目录 ↑</a>
    {'<a href="#practice">复制九段练习原文</a>' if t.figure == 'nine' else ''}
    <a href="#{tasks[t.no].key if t.no<len(tasks) else 'practice'}">{escape(tasks[t.no].name) if t.no<len(tasks) else '九段练习原文'} →</a></div>
</article>""")
    body.append(f"""
<article id="practice">
  <div class="path">附录　/　跟做材料</div>
  <h2>九段练习原文与结果核对</h2>
  <p>在演练项目中打开「粘贴需求」。选择「新增需求」，粘贴下方九行并保留原有换行。保持模型补充关闭，等本机预览。</p>
  <div class="source"><p>{escape(ORIGINAL)}</p>
    <button class="copy" type="button">复制九段原文</button><span role="status"></span></div>
  <h3>复验这组材料</h3>
  <ol>
    <li>确认预览中有 27 项明确检查和 9 个问题。</li>
    <li>逐条核对 9 个测试点。预演取消后，再次打开不应多出用例。</li>
    <li>原文各行依次对应 2、3、4、4、2、5、2、3、2 条用例。</li>
    <li>全部复核后，导出确认框应显示明确规则 9/9、检查 27/27、待答 9 项。文件内有一行表头和 27 行用例，步骤保留判定和追问。</li>
  </ol>
  <aside><h3>再试一个反例</h3>在新草稿里输入“离职交接清单每页最多展示 25 条记录。离职交接清单支持分页，单页最多 12 条。” 两句的上限不同，应先核对冲突。练习后取消即可。</aside>
  <div class="links"><a href="#top">回到目录 ↑</a><a href="#task05">核对九类业务规则 →</a></div>
</article>""")
    html = f"""<!doctype html>
<html lang="zh-CN"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>{TITLE} v{VERSION}</title>
<style>
*{{box-sizing:border-box}}
body{{margin:auto;max-width:1190px;padding:0 28px 50px;background:#f5f7fa;color:#172e45;font:16px/1.8 -apple-system,"PingFang SC","Microsoft YaHei",sans-serif}}
header{{padding:34px 0 26px}}
header p,h1,h2,h3{{margin:0}}
h1{{font-size:clamp(1.55rem,3vw,2.15rem)}}
h2{{line-height:1.4;font-size:1.68rem;margin:.38em 0}}
small,.path,header p{{color:#466276}}
main{{display:grid;grid-template-columns:294px minmax(0,1fr);gap:24px}}
nav{{overscroll-behavior:contain;position:sticky;top:16px;max-height:calc(100vh - 32px);overflow:auto;padding:0 15px 26px 0}}
label{{font-weight:bold}}
input{{font:inherit;width:100%;padding:5px 10px;border:1px solid #91a8b9;border-radius:6px}}
output,.path{{font-size:.9rem}}
.path{{color:#12655e;font-weight:620}}
output{{display:block;color:#475f71;margin:.35rem 0 .9rem}}
figure{{margin:18px 0 24px}}
button{{cursor:pointer;color:inherit;font:inherit}}
.zoom{{width:100%;border:1px solid #d8e4ed;border-radius:7px;background:#f8fafc;padding:0;overflow:hidden;display:block;cursor:zoom-in}}
.zoom:hover{{border-color:#108277}}
.zoom img{{display:block;object-fit:contain;width:100%;height:auto;max-height:540px}}
figcaption{{margin-top:7px;line-height:1.6;color:#475f71;font-size:14px}}
figcaption span{{color:#076258;font-weight:600;display:inline-block}}
.links{{display:flex;flex-wrap:wrap;gap:10px 21px;justify-content:space-between;border-top:1px solid #e1e8ec;margin-top:14px;padding-top:16px;font-size:15px}}
.source{{padding:15px 18px;border-radius:7px;background:#eef5fa}}
.source p{{white-space:pre-wrap;margin:0 0 12px}}
.copy,#close{{background:#075e59;border:0;border-radius:6px;padding:5px 14px;color:white;font-weight:600;font-size:15px}}
.source span{{padding-left:10px;color:#26555b;font-size:14px}}
dialog{{padding:0;width:95vw;max-width:1800px;height:94vh;height:94dvh;border:none;border-radius:10px;color:#203549}}
dialog::backdrop{{background:#0b2138bf}}
dialog[open]{{display:grid;grid-template-rows:auto minmax(0,1fr)}}
dialog form{{padding:10px 14px;display:flex;gap:14px;align-items:center;background:#eff5fa}}
dialog form span{{flex:1;font-size:14px;line-height:1.5}}
dialog form button{{flex:none}}
dialog .stage{{overflow:auto;display:flex;background:#f8fafc}}
#large{{cursor:zoom-in;max-width:100%;max-height:100%;object-fit:contain;margin:auto;flex:none}}
#large.original{{max-width:none;max-height:none;cursor:zoom-out}}
:focus-visible{{outline:3px solid #187aab;outline-offset:3px}}
#zoomMode{{border:1px solid #afc9d6;background:white;font-size:14px;border-radius:5px;padding:4px 12px}}
nav h2{{font-size:1rem;margin:1.18em 0 .45em}}
nav a{{display:flex;gap:10px;align-items:baseline;line-height:1.5;padding:5px 6px;font-size:15px;border-radius:5px}}
a{{color:#135581;text-decoration:none}}
a:hover,a:focus-visible,nav a[aria-current]{{background:#e1ecf6;text-decoration:underline}}
article{{padding:32px 38px;margin-bottom:24px;border-radius:12px;border:1px solid #dce5eb;scroll-margin-top:16px;background:white;overflow-wrap:anywhere}}
ol{{padding-left:1.55em;margin:1.4em 0}}
li{{margin:1em 0}}
li::marker,h3{{font-weight:650;font-size:1.06rem}}
table{{width:100%;border-spacing:0;border-collapse:collapse;font-size:15px;line-height:1.6}}
th,td{{padding:.65em .9em;text-align:left;border:1px solid #d8e1e6}}
th{{color:white;background:#234865}}
td:first-child{{width:29%}}
tr:nth-child(even) td{{background:#f1f6fa}}
aside{{margin:1.6em 0 1em;padding:4px 16px;border-left:3px solid #108277}}
.intro{{color:#314c63}}
[hidden]{{display:none!important}}
@media(max-width:820px){{body{{padding:0 12px}}header{{padding:18px 4px}}main{{display:block}}nav{{position:static;max-height:40vh;max-height:40dvh;padding:0 4px 8px;overscroll-behavior:auto;border-bottom:1px solid #bacbd9;margin-bottom:14px}}
article{{padding:20px 16px}}.links{{font-size:14px}}dialog form{{gap:7px;flex-wrap:wrap}}dialog form span{{flex-basis:100%}}
.zoom img{{max-height:68vh}} td,th{{word-break:normal;overflow-wrap:anywhere}} h2{{font-size:1.44rem}}td,th{{padding:.45em}}table{{font-size:14px}}}}
@media print{{main{{display:block}}nav,.links,.copy,figcaption span,dialog{{display:none!important}}article{{break-before:page;border:0;padding:0}}.zoom img{{max-height:250px}}}}
</style>
<header id="top"><small>使用手册　/　{VERSION}　·　{DATE}</small><h1>{TITLE}</h1><p>{INTRO}</p></header>
<main><nav aria-label="任务目录"><label for="search">查按钮或状态</label>
<input id="search" type="search" placeholder="例如　失效、导出、待核对" autocomplete="off">
<output aria-live="polite"></output>
{''.join(toc)}</nav><section aria-label="操作说明">{''.join(body)}</section></main>
<dialog id="zoom" aria-label="截图查看器">
<form method="dialog"><span id="description"></span><button id="zoomMode" type="button">查看原图</button><button id="close">关闭</button></form>
<div class="stage"><img id="large" alt=""></div></dialog>
<script>
const search=document.querySelector('#search'), links=[...document.querySelectorAll('nav a')];
const chapters=[...document.querySelectorAll('nav h2')];
function filter(){{
  const words=search.value.trim().toLowerCase().split(/\\s+/);
  let count=0;
  for(const a of links){{
    const task=document.querySelector(a.hash);
    const content=[...task.children].filter(el=>!el.classList.contains("links")).map(el=>el.textContent).join(" ").toLowerCase();
    const show=words.every(w=>content.includes(w));
    a.hidden=task.hidden=!show;
    if(show) count++;
  }}
  for(const h of chapters){{
    h.hidden=true;
    for(let el=h.nextElementSibling;el?.matches('a');el=el.nextElementSibling) if(!el.hidden) h.hidden=false;
  }}
  document.querySelector('output').textContent=count?'共 '+count+' 节':'没有匹配的章节，请换一个词或清空搜索。';
}}
function select(){{
  const current=links.find(a=>a.hash===location.hash);
  if(current?.hidden){{ search.value='';filter();document.querySelector(current.hash).scrollIntoView() }}
  links.forEach(a=>a===current ? a.setAttribute('aria-current','location') : a.removeAttribute('aria-current'));
  if(current && matchMedia('(min-width:821px)').matches){{
    const nav=current.parentElement, pos=current.offsetTop;
    if(pos<nav.scrollTop || pos+current.offsetHeight>nav.scrollTop+nav.clientHeight)
      nav.scrollTop=Math.max(0,pos-nav.clientHeight/3);
  }}
}}
const dialog=document.querySelector('#zoom'), large=document.querySelector('#large'), mode=document.querySelector('#zoomMode');
function magnify(){{
  const raw=large.classList.toggle('original');
  mode.textContent=raw?'适应窗口':'查看原图';
}}
large.addEventListener('click',magnify);
mode.addEventListener('click',magnify);
for(const button of document.querySelectorAll('.zoom')) button.addEventListener('click',()=>{{
  const shot=button.querySelector('img');
  large.src=shot.src;large.alt=shot.alt;
  document.querySelector('#description').textContent=shot.alt;
  large.classList.remove('original');mode.textContent='查看原图';
  dialog.showModal();
  dialog.querySelector('.stage').scrollTo(0,0);
}});
dialog.addEventListener('click',event=>{{if(event.target===dialog)dialog.close()}});
for(const b of document.querySelectorAll('button.copy')) b.addEventListener('click',async()=>{{
  const p=b.previousElementSibling, result=b.nextElementSibling;
  try{{await navigator.clipboard.writeText(p.textContent);result.textContent='已复制'}}
  catch{{
    const range=document.createRange();range.selectNodeContents(p);
    const sel=getSelection();sel.removeAllRanges();sel.addRange(range);
    result.textContent='已选中，请手动复制';
  }}
}});
for(const link of document.querySelectorAll('a[href="#top"]')) link.addEventListener('click',()=>{{
  search.value='';filter();document.querySelector('nav').scrollTop=0;search.focus({{preventScroll:true}});
}});
search.addEventListener('input',filter);
window.addEventListener('hashchange',select);
filter();select();
</script></html>"""
    dest.write_text('\n'.join(line.rstrip() for line in html.splitlines()) + '\n', encoding='utf-8')


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument('--html', type=Path, help='另存可离线搜索的网页版')
    parser.add_argument('--docx', type=Path, default=OUT)
    args = parser.parse_args()
    tasks = load()
    doc = Document()
    shell(doc)
    cover(doc)
    contents(doc, tasks)
    for task in tasks:
        task_page(doc, task)
    practice(doc)
    doc.save(args.docx)
    if args.html:
        offline(tasks, args.html)
    print(f'{len(tasks)} 项任务，已生成 {args.docx}')


if __name__ == '__main__':
    main()
