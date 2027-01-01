import base64
import html
import io
import json
import os
import re
import sys
import zlib

import pandas as pd

# --- 配置 ---
CSV_FILE = 'menu.csv'  # 你的CSV文件名
HTML_OUTPUT_FILE = 'mymenu.html'
TITLE = "Xizheng's Bistro"
FONT_FILE = 'assets/OzCarame.ttf'  # 标题用的手写字体；只截取标题用到的字内嵌，文件很小
SHOW_RECIPES = True  # 菜品详情里显示做法；设为False则只显示菜名、视频和点单
IMAGE_WIDTH = 360  # 猫咪图片压缩后的最大宽度（像素），保持网页轻量

# 分类显示顺序（按分类名开头匹配），没列出的分类按CSV顺序排在最后
CATEGORY_ORDER = ['牛', '猪', '羊', '鸡', '鸭', '鱼', '海鲜', '蔬菜', '凉菜', '饭', '面', '米粉', '带馅',
                  '汤', '粥', '早餐', '甜品', '冰激凌', '饮品', '豆浆机', '酱汁']

# 随机配菜（🎲 今天吃什么）的分组，按分类名开头匹配；没列出的分类不参与随机
MEAL_GROUPS = {'荤菜': ['牛', '猪', '羊', '鸡', '鸭', '鱼', '海鲜'], '素菜': ['蔬菜', '凉菜'], '主食': ['饭', '面', '米粉', '带馅']}
MEAL_DEFAULTS = {'荤菜': 2, '素菜': 1, '主食': 1}  # 第一次打开时每组默认几道

# 从Video列（小红书分享文字、B站链接等）中提取链接
URL_RE = re.compile(r'https?://[\w\-./?=&%#~+:@]+|(?:[a-z0-9-]+\.)+[a-z]{2,}/[\w\-./?=&%#~+:@]*',
                    re.ASCII | re.IGNORECASE)
LINK_LABELS = {'xhslink.com': '小红书', 'xiaohongshu.com': '小红书', 'b23.tv': 'B站', 'bilibili.com': 'B站'}

# 做法列里写成Markdown的菜谱，在网页上变成可勾选的步骤清单：
#   ## 标题 分段；- [ ] 可勾选的步骤；- 普通列表；> 提示
#   @sizes: 4寸×2 | 6寸×1   可选尺寸；@default: 6寸×1   默认尺寸
#   {{3个|5个}}   按尺寸切换的用量，个数和 @sizes 一致
CHECKLIST_RE = re.compile(r'^\s*(#{1,6} |[-*] \[[ xX]\] |@sizes:)', re.M)
VARIANT_RE = re.compile(r'\{\{([^{}]*)\}\}')


def category_rank(category):
    return next((i for i, prefix in enumerate(CATEGORY_ORDER) if category.startswith(prefix)), len(CATEGORY_ORDER))


def load_menu():
    """读取CSV，返回 {分类: [菜品]}，分类按 CATEGORY_ORDER 排序"""
    try:
        df = pd.read_csv(CSV_FILE, encoding='utf-8', dtype=str, keep_default_na=False)
    except FileNotFoundError:
        print(f"错误: 找不到文件 '{CSV_FILE}'。请确保文件名正确且文件在同一目录下。")
        sys.exit(1)

    menu = {}
    for _, row in df.iterrows():
        name = ' '.join(row['Name'].split())  # 去掉菜名里的换行和多余空格
        if not name:
            continue  # 跳过空行
        # 和PDF一样：去掉"还没做"，用剩下的第一个类型作为分类；"还没做"改为在菜名旁标注
        types = [t.strip() for t in row['Type'].split(',') if t.strip()]
        category = next((t for t in types if '还没做' not in t), '其他')
        video = row['Video'].strip()
        links = find_links(video)
        recipe = row['做法'].strip() if SHOW_RECIPES else ''
        checklist = parse_checklist(recipe, name)
        menu.setdefault(category, []).append({
            'name': name,
            'cat': category,
            'group': next((g for g, prefixes in MEAL_GROUPS.items() if category.startswith(tuple(prefixes))), ''),
            'todo': any('还没做' in t for t in types),
            'recipe': checklist_text(checklist) if checklist else recipe,  # 清单的纯文字版，用于搜索
            'checklist': checklist,
            'links': links,
            'videoText': '' if links else video,  # Video列里没有链接时，原样显示文字
        })
    return dict(sorted(menu.items(), key=lambda item: category_rank(item[0])))


def parse_checklist(text, name):
    """把Markdown做法解析为清单：{'sizes', 'default', 'v', 'sections': [{'title', 'items'}]}；
    不是Markdown时返回None。items里每项为 {'k': 'check'|'item'|'note'|'text', 'p': [文字或按尺寸的用量列表]}，
    可勾选的步骤另有 'id' 和 'done'。"""
    if not CHECKLIST_RE.search(text):
        return None
    sizes, default, sections, check_id = [], '', [], 0

    def parts(line):
        out, pos = [], 0
        for m in VARIANT_RE.finditer(line):
            out.append(line[pos:m.start()])
            values = [v.strip() for v in m.group(1).split('|')]
            if len(values) == len(sizes) and len(values) > 1:
                out.append(values)
            else:
                if len(values) > 1:
                    print(f"警告: '{name}' 的用量 {m.group(0)} 有 {len(values)} 个值，但 @sizes 有 {len(sizes)} 个尺寸。")
                out.append(' / '.join(values))
            pos = m.end()
        out.append(line[pos:])
        return [p for p in out if p]

    for line in text.splitlines():
        line = line.strip()
        if not line:
            continue
        if m := re.match(r'@sizes:(.*)', line):
            sizes = [v.strip() for v in m.group(1).split('|') if v.strip()]
            continue
        if m := re.match(r'@default:(.*)', line):
            default = m.group(1).strip()
            continue
        if m := re.match(r'(#{1,6})\s+(.*)', line):
            if len(m.group(1)) > 1:  # 一级标题就是菜名，不重复显示
                sections.append({'title': m.group(2), 'items': []})
            continue
        if not sections:
            sections.append({'title': '', 'items': []})
        item = {'k': 'text', 'p': None}
        if m := re.match(r'[-*]\s+\[([ xX])\]\s*(.*)', line):
            item = {'k': 'check', 'id': check_id, 'done': m.group(1) != ' '}
            check_id += 1
            line = m.group(2)
        elif m := re.match(r'[-*]\s+(.*)', line):
            item['k'], line = 'item', m.group(1)
        elif m := re.match(r'>\s?(.*)', line):
            item['k'], line = 'note', m.group(1)
        item['p'] = parts(line)
        sections[-1]['items'].append(item)

    if default and default not in sizes:
        print(f"警告: '{name}' 的 @default '{default}' 不在 @sizes 里，改用第一个尺寸。")
    return {
        'sizes': sizes,
        'default': sizes.index(default) if default in sizes else 0,
        'v': format(zlib.crc32(text.encode()), 'x'),  # 做法改了以后，网页上已勾选的进度自动清空
        'sections': [s for s in sections if s['title'] or s['items']],
    }


def checklist_text(checklist):
    """清单的纯文字版（用默认尺寸的用量）"""
    lines = []
    for section in checklist['sections']:
        if section['title']:
            lines.append(section['title'])
        for item in section['items']:
            lines.append(''.join(p[checklist['default']] if isinstance(p, list) else p for p in item['p']))
    return '\n'.join(lines)


def find_links(text):
    """返回 [(标签, 链接)]"""
    links = []
    for url in URL_RE.findall(text):
        url = url.rstrip('.')
        if not url.lower().startswith(('http://', 'https://')):
            url = 'https://' + url
        label = next((v for k, v in LINK_LABELS.items() if k in url.lower()), '视频')
        links.append((label, url))
    return links


def image_tag(path, css_class):
    """压缩后以base64内嵌图片，网页单文件即可分享；找不到图片时省略"""
    if not os.path.exists(path):
        print(f"警告: 找不到图片 '{path}'，网页中将省略它。")
        return ''
    from PIL import Image  # fpdf2 已依赖 Pillow

    with Image.open(path) as img:
        # 保留RGB颜色配置（如iPhone/Mac导出的Display P3），否则颜色会变淡；PDF也保留了它
        icc = img.info.get('icc_profile') if img.mode in ('RGB', 'RGBA', 'P') else None
        img = img.convert('RGBA')
        img.thumbnail((IMAGE_WIDTH, IMAGE_WIDTH * 10))
        buf = io.BytesIO()
        img.save(buf, 'WEBP', quality=85, icc_profile=icc)
    data = base64.b64encode(buf.getvalue()).decode()
    return f'<img class="{css_class}" src="data:image/webp;base64,{data}" alt="">'


def font_face(text):
    """把字体截取为只含 text 中的字符，以WOFF内嵌；找不到字体文件时返回空字符串"""
    if not os.path.exists(FONT_FILE):
        print(f"提示: 找不到字体文件 '{FONT_FILE}'，标题将使用系统字体。")
        return ''
    from fontTools import subset  # fpdf2 已依赖 fontTools

    options = subset.Options()
    options.flavor = 'woff'
    options.hinting = False  # 网页显示不需要hinting，去掉后体积小一半以上
    font = subset.load_font(FONT_FILE, options)
    subsetter = subset.Subsetter(options)
    subsetter.populate(text=text)
    subsetter.subset(font)
    buf = io.BytesIO()
    subset.save_font(font, buf, options)
    data = base64.b64encode(buf.getvalue()).decode()
    return f"@font-face {{ font-family: 'BrandFont'; src: url(data:font/woff;base64,{data}) format('woff'); }}"


PAGE = """<!DOCTYPE html>
<html lang="zh-CN">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1, viewport-fit=cover">
<title>{{title}}</title>
<script>
  // 尽早套用保存的主题，避免页面先闪一下默认配色
  try { document.documentElement.dataset.theme = JSON.parse(localStorage.getItem('bistro-theme')) || 'retro'; } catch (e) { document.documentElement.dataset.theme = 'retro'; }
</script>
<style>
{{font_face}}
:root {
  color-scheme: light;
  --bg: #faf7f2; --surface: #ffffff; --surface-2: #f3eee6; --text: #1f1b16; --muted: #6f675e;
  --border: #ebe4da; --accent: #d9480f; --accent-text: #ffffff; --soft: #fff0e6;
  --shadow: 0 1px 2px rgba(31, 27, 22, .05), 0 6px 20px rgba(31, 27, 22, .06);
  --font: -apple-system, BlinkMacSystemFont, 'PingFang SC', 'Hiragino Sans GB', 'Microsoft YaHei', 'Noto Sans SC', system-ui, sans-serif;
}
@media (prefers-color-scheme: dark) {
  :root {
    color-scheme: dark;
    --bg: #15120f; --surface: #211d18; --surface-2: #2a251f; --text: #f2ede6; --muted: #a79e93;
    --border: #353029; --accent: #ff8a4c; --accent-text: #1a0f08; --soft: #33241a; --shadow: none;
  }
}
* { box-sizing: border-box; }
[hidden] { display: none !important; }
html { -webkit-text-size-adjust: 100%; }
body { margin: 0; background: var(--bg); color: var(--text); font: 15px/1.5 var(--font); padding-bottom: 96px; }
body:has(dialog[open]) { overflow: hidden; }
button, input, textarea { font: inherit; color: inherit; }
input, textarea { font-size: 16px; }  /* iPhone Safari 会在字号小于16px的输入框获得焦点时自动放大页面 */
button { cursor: pointer; }
:focus-visible { outline: 2px solid var(--accent); outline-offset: 2px; }
.wrap { max-width: 1100px; margin: 0 auto; padding: 0 16px; }

.hero { background: linear-gradient(180deg, var(--soft), transparent); }
.hero-inner { display: flex; flex-wrap: wrap; align-items: center; gap: 12px 16px; padding-top: 20px; padding-bottom: 12px; }
.logo { display: block; height: 64px; width: auto; }
.brand { margin: 0; font-family: 'BrandFont', var(--font); font-size: 32px; font-weight: 600; line-height: 1.1; }
.tagline { margin: 4px 0 0; color: var(--muted); font-size: 14px; }
.hero { position: relative; overflow: hidden; }
.hero-inner { position: relative; }
.hero-actions { display: flex; flex-wrap: wrap; gap: 8px; margin-left: auto; }
.hero-invert { display: none; }

.btn { border: 1px solid transparent; border-radius: 999px; padding: 8px 16px; font-weight: 600; white-space: nowrap; }
.btn-primary { background: var(--accent); color: var(--accent-text); }
.btn-soft { background: var(--soft); color: var(--accent); border-color: color-mix(in srgb, var(--accent) 25%, transparent); }
.btn-ghost { background: transparent; border-color: var(--border); }

.toolbar {
  position: sticky; top: 0; z-index: 5;
  background: color-mix(in srgb, var(--bg) 88%, transparent); backdrop-filter: blur(12px); -webkit-backdrop-filter: blur(12px);
  border-bottom: 1px solid var(--border);
}
.search-row { display: flex; gap: 8px; padding: 10px 0; }
#search {
  flex: 1; min-width: 0; height: 40px; padding: 0 14px; border: 1px solid var(--border); border-radius: 12px;
  background: var(--surface);
}
.toggle { height: 40px; padding: 0 12px; border: 1px solid var(--border); border-radius: 12px; background: var(--surface); white-space: nowrap; }
.toggle[aria-pressed="true"] { background: var(--soft); border-color: var(--accent); color: var(--accent); font-weight: 600; }
/* 左侧分类栏 + 右侧菜品列表 */
.layout { display: flex; align-items: flex-start; gap: 20px; }
.rail {
  position: sticky; top: var(--toolbar-h, 60px); flex: none; width: 168px;
  max-height: calc(100vh - var(--toolbar-h, 60px)); max-height: calc(100dvh - var(--toolbar-h, 60px));
  overflow-y: auto; overscroll-behavior: contain; padding: 16px 0 96px; scrollbar-width: none;
}
.rail::-webkit-scrollbar { display: none; }
.chip {
  position: relative; display: flex; align-items: center; justify-content: space-between; gap: 6px; width: 100%;
  padding: 10px 12px; border: 0; border-radius: 12px; background: none; text-align: left; overflow-wrap: anywhere;
}
.chip-count { flex: none; color: var(--muted); font-size: 12px; }
.chip[aria-pressed="true"] { background: var(--surface); color: var(--accent); font-weight: 600; box-shadow: var(--shadow); }
.chip[aria-pressed="true"] .chip-count { color: inherit; opacity: .7; }
.chip-empty:not([aria-pressed="true"]) { opacity: .45; }
.content { flex: 1; min-width: 0; }

.cat { padding-top: 20px; scroll-margin-top: calc(var(--toolbar-h, 60px) + 8px); }
.cat-title { display: flex; align-items: baseline; gap: 8px; margin: 0 0 12px; font-size: 20px; }
.cat-count { color: var(--muted); font-size: 13px; font-weight: 400; }
.grid { display: grid; grid-template-columns: repeat(auto-fill, minmax(240px, 1fr)); gap: 12px; }
.card {
  display: flex; gap: 12px; padding: 14px;
  background: var(--surface); border: 1px solid var(--border); border-radius: 16px; box-shadow: var(--shadow);
}
.card-body { display: flex; flex: 1; flex-direction: column; gap: 8px; min-width: 0; }
.card > .qty-slot { align-self: flex-end; }
.card-main { display: block; padding: 0; border: 0; background: none; text-align: left; }
.dish-name { display: block; font-size: 16px; font-weight: 600; overflow-wrap: anywhere; }
.card-main:hover .dish-name { color: var(--accent); }
.tags { display: flex; flex-wrap: wrap; gap: 6px; margin-top: 6px; }
.tag { padding: 1px 8px; border-radius: 999px; background: var(--surface-2); color: var(--muted); font-size: 12px; }
.tag-todo { background: var(--soft); color: var(--accent); }
.links { display: flex; flex-wrap: wrap; gap: 6px; }
.link-chip {
  padding: 4px 10px; border-radius: 999px; background: var(--surface-2); color: var(--text);
  font-size: 13px; text-decoration: none; white-space: nowrap;
}
.link-chip:hover { background: var(--soft); color: var(--accent); }

.qty-slot { display: flex; align-items: center; gap: 8px; margin-left: auto; }
.add-btn, .step {
  display: grid; place-items: center; width: 32px; height: 32px; padding: 0; border-radius: 50%;
  font-size: 20px; line-height: 1;
}
.add-btn { border: 0; background: var(--accent); color: var(--accent-text); }
.step { border: 1.5px solid var(--accent); background: transparent; color: var(--accent); }
.qty-n { min-width: 1.5em; text-align: center; font-weight: 700; }
.qty-slot.big .add-btn { width: auto; height: 44px; padding: 0 22px; border-radius: 999px; font-size: 16px; font-weight: 600; }
.qty-slot.big .step { width: 40px; height: 40px; }

.empty { padding: 48px 16px; color: var(--muted); text-align: center; }
.footer { padding-top: 40px; color: var(--muted); font-size: 13px; text-align: center; }
.footer-cat { display: block; height: 96px; width: auto; margin: 0 auto 8px; }

.cartbar {
  position: fixed; left: 50%; bottom: calc(16px + env(safe-area-inset-bottom)); z-index: 6; transform: translateX(-50%);
  width: min(560px, calc(100% - 32px));
}
.cartbar-btn {
  display: flex; align-items: center; gap: 12px; width: 100%; padding: 10px 12px 10px 16px; border: 0; border-radius: 999px;
  background: var(--text); color: var(--bg); box-shadow: 0 10px 30px rgba(0, 0, 0, .25); text-align: left;
}
.cart-icon { position: relative; font-size: 22px; }
#cart-badge {
  position: absolute; top: -6px; right: -10px; min-width: 20px; height: 20px; padding: 0 5px; border-radius: 999px;
  background: var(--accent); color: var(--accent-text); font-size: 12px; font-weight: 700; line-height: 20px; text-align: center;
}
#cart-summary { flex: 1; font-weight: 600; }
.cartbar-cta { padding: 8px 16px; border-radius: 999px; background: var(--accent); color: var(--accent-text); font-weight: 600; }

dialog.sheet {
  width: min(560px, calc(100% - 32px)); max-width: none; padding: 0; border: 0; border-radius: 20px;
  background: var(--surface); color: var(--text); box-shadow: 0 20px 60px rgba(0, 0, 0, .3);
}
dialog.sheet::backdrop { background: rgba(20, 16, 12, .45); }
.sheet-inner { display: flex; flex-direction: column; max-height: min(85vh, 760px); outline: none; }
.sheet-head { display: flex; align-items: flex-start; gap: 12px; padding: 18px 20px 12px; }
.sheet-head h2 { margin: 0; font-size: 20px; overflow-wrap: anywhere; }
.eyebrow { margin: 0 0 2px; color: var(--muted); font-size: 13px; }
.icon-btn {
  flex: none; width: 34px; height: 34px; margin-left: auto; border: 0; border-radius: 50%;
  background: var(--surface-2); color: var(--muted); font-size: 15px;
}
.sheet-body { flex: 1; overflow: auto; padding: 0 20px 16px; }
.sheet-foot { display: flex; align-items: center; gap: 8px; padding: 12px 20px calc(16px + env(safe-area-inset-bottom)); border-top: 1px solid var(--border); }
.dish-links { margin-bottom: 12px; }
.recipe { margin: 0; padding: 14px 16px; border-radius: 12px; background: var(--surface-2); white-space: pre-line; overflow-wrap: anywhere; line-height: 1.7; }
.recipe.muted { color: var(--muted); }
/* Markdown做法生成的步骤清单 */
.checklist-bar {
  position: sticky; top: 0; z-index: 1; display: flex; flex-wrap: wrap; align-items: center; gap: 8px 12px;
  margin: 0 -20px; padding: 2px 20px 10px; background: var(--surface); border-bottom: 1px solid var(--border);
}
.sizes { display: flex; flex-wrap: wrap; gap: 2px; padding: 3px; border-radius: 999px; background: var(--surface-2); }
.size-btn { padding: 4px 12px; border: 0; border-radius: 999px; background: none; color: var(--muted); font-size: 14px; }
.size-btn[aria-pressed="true"] { background: var(--surface); color: var(--accent); font-weight: 600; box-shadow: var(--shadow); }
.progress { display: flex; flex: 1; align-items: center; gap: 8px; min-width: 150px; color: var(--muted); font-size: 13px; white-space: nowrap; }
.progress-track { flex: 1; height: 6px; border-radius: 999px; background: var(--surface-2); overflow: hidden; }
.progress-fill { width: 0; height: 100%; border-radius: inherit; background: var(--accent); transition: width .2s; }
.reset-btn { padding: 3px 10px; border: 1px solid var(--border); border-radius: 999px; background: none; color: var(--muted); font-size: 13px; }
.checklist h3 { margin: 20px 0 6px; font-size: 16px; }
.checklist ul { margin: 0; padding: 0; list-style: none; }
.cl-item { position: relative; padding: 3px 0 3px 16px; }
.cl-item::before { content: '•'; position: absolute; left: 3px; color: var(--muted); }
.cl-check label { display: flex; align-items: flex-start; gap: 10px; padding: 9px 0; border-bottom: 1px solid var(--border); cursor: pointer; }
.cl-check input { flex: none; width: 20px; height: 20px; margin: 2px 0 0; accent-color: var(--accent); cursor: pointer; }
.cl-check.done span { color: var(--muted); text-decoration: line-through; }
.cl-note { margin: 10px 0; padding: 10px 12px; border-left: 3px solid var(--accent); border-radius: 0 10px 10px 0; background: var(--soft); font-size: 14px; }
.cl-text { margin: 8px 0; }
.amt { color: var(--accent); font-weight: 600; }
.cart-list { margin: 0; padding: 0; list-style: none; }
.cart-list li { display: flex; align-items: center; gap: 12px; padding: 10px 0; border-bottom: 1px solid var(--border); }
.cart-item-name { font-weight: 600; overflow-wrap: anywhere; }
.cart-item-cat { display: block; color: var(--muted); font-size: 12px; font-weight: 400; }
.cart-empty { padding: 16px 0 24px; color: var(--muted); text-align: center; }
.empty-cat { display: block; width: 180px; max-width: 60%; height: auto; margin: 0 auto 8px; }
.note-label { display: block; margin: 16px 0 6px; color: var(--muted); font-size: 13px; }
#cart-note { width: 100%; padding: 10px 12px; border: 1px solid var(--border); border-radius: 12px; background: var(--surface); resize: vertical; }
.cart-actions .btn-primary { margin-left: auto; }
.btn:disabled, .step:disabled { opacity: .4; cursor: default; }
.meal-count { display: flex; align-items: center; gap: 12px; padding: 10px 0; border-bottom: 1px solid var(--border); }
.meal-count-label { font-weight: 600; }
.meal-result { margin-top: 8px; }
.meal-item { display: flex; flex: 1; flex-direction: column; gap: 6px; min-width: 0; }
.meal-top { display: flex; align-items: center; gap: 8px; }
.meal-name { padding: 0; border: 0; background: none; font-weight: 600; text-align: left; overflow-wrap: anywhere; }
.meal-name:hover { color: var(--accent); }
.meal-result .icon-btn, .meal-result .qty-slot { margin-left: 0; }
.meal-actions .btn-primary { margin-left: auto; }

.toast {
  position: fixed; left: 50%; bottom: calc(88px + env(safe-area-inset-bottom)); z-index: 20; transform: translate(-50%, 8px);
  max-width: calc(100% - 32px); padding: 8px 16px; border-radius: 999px; background: var(--text); color: var(--bg);
  font-size: 14px; opacity: 0; pointer-events: none; transition: opacity .2s, transform .2s;
}
.toast.show { opacity: 1; transform: translate(-50%, 0); }

@media (max-width: 600px) {
  .logo { height: 48px; }
  .brand { font-size: 26px; }
  .hero-actions { margin-left: 0; }
  /* 手机：分类栏贴左边，每道菜一行 */
  .layout.wrap { gap: 0; padding-left: 0; }
  .rail { width: 84px; padding: 0 0 96px; background: var(--surface-2); }
  .chip { flex-direction: column; justify-content: center; gap: 2px; padding: 14px 6px; border-radius: 0; font-size: 14px; text-align: center; }
  .chip[aria-pressed="true"] { background: var(--bg); box-shadow: none; }
  .chip[aria-pressed="true"]::before {
    content: ''; position: absolute; left: 0; top: 14px; bottom: 14px; width: 3px; border-radius: 0 3px 3px 0; background: var(--accent);
  }
  .content { padding-left: 12px; }
  .cat { padding-top: 12px; }
  .cat-title { margin-bottom: 0; font-size: 16px; }
  .grid { display: block; }
  .card { align-items: center; padding: 12px 0; border: 0; border-bottom: 1px solid var(--border); border-radius: 0; background: none; box-shadow: none; }
  .card:last-child { border-bottom: 0; }
  .card > .qty-slot { align-self: center; }
  .card-body { gap: 6px; }
  dialog.sheet { width: 100%; margin: auto 0 0; border-radius: 20px 20px 0 0; }
  .sheet-inner { max-height: 88vh; }
}
.fab {
  position: fixed; right: 16px; bottom: calc(16px + env(safe-area-inset-bottom)); z-index: 7;
  display: grid; place-items: center; width: 52px; height: 52px; padding: 0; border: 0; border-radius: 50%;
  background: var(--accent); color: var(--accent-text); font-size: 24px; box-shadow: 0 8px 24px rgba(0, 0, 0, .25);
}
.fab-badge {
  position: absolute; top: -4px; right: -4px; min-width: 20px; height: 20px; padding: 0 5px; border-radius: 999px;
  background: var(--text); color: var(--bg); font-size: 12px; font-weight: 700; line-height: 20px; text-align: center;
}
@media (max-width: 720px) { body.has-cart .fab { bottom: calc(80px + env(safe-area-inset-bottom)); } }  /* 窄屏时让到点单栏上面 */
.cook-progress { display: block; color: var(--muted); font-size: 12px; }
#dish-cook[aria-pressed="true"] { background: var(--soft); color: var(--accent); border-color: var(--accent); }

/* ===== 主题：复古街机（retro） ===== */
:root[data-theme="retro"] {
  color-scheme: light;
  --bg: #f6edd6; --surface: #fffaf0; --surface-2: #efe3c4; --text: #22201c; --muted: #6b6150;
  --border: #dccca6; --accent: #1f6f6a; --accent-text: #ffffff; --soft: #f9e3a1;
  --ink: #22201c; --pop: #f2c94c; --pop-text: #22201c; --hl: #f2c94c; --shadow: 3px 3px 0 var(--ink);
}
@media (prefers-color-scheme: dark) {
  :root[data-theme="retro"] {
    color-scheme: dark;
    --bg: #1c1a15; --surface: #27241d; --surface-2: #312c22; --text: #f3ead2; --muted: #b3a78c;
    --border: #3d3628; --accent: #4fb3a9; --accent-text: #0f201e; --soft: #3d3420;
    --ink: #000000; --hl: #8a6d1f;
  }
}
[data-theme="retro"] .hero {
  background: radial-gradient(color-mix(in srgb, var(--text) 13%, transparent) 1.2px, transparent 1.6px) 0 0 / 14px 14px, var(--bg);
  border-bottom: 2px solid var(--ink);
}
[data-theme="retro"] .brand { display: inline; background: linear-gradient(transparent 58%, var(--hl) 58%, var(--hl) 92%, transparent 92%); }
[data-theme="retro"] .toolbar { border-bottom: 2px solid var(--ink); }
[data-theme="retro"] .hero-actions .btn { background: var(--surface); color: var(--text); }
[data-theme="retro"] #random { background: var(--pop); color: var(--pop-text); }
[data-theme="retro"] :is(.btn, #search, .toggle, .chip[aria-pressed="true"], .add-btn, .step, .cartbar-btn, dialog.sheet, .fab) {
  border: 2px solid var(--ink) !important; box-shadow: 3px 3px 0 var(--ink);
}
[data-theme="retro"] .rail { background: var(--surface-2); border-right: 2px solid var(--ink); }
[data-theme="retro"] .chip[aria-pressed="true"] { margin: 4px; width: calc(100% - 8px); border-radius: 10px; background: var(--accent); color: var(--accent-text); }
[data-theme="retro"] .chip[aria-pressed="true"]::before { display: none; }
[data-theme="retro"] .tag { background: var(--pop); color: var(--pop-text); border: 1px solid var(--ink); }
[data-theme="retro"] .tag-todo { background: var(--accent); color: var(--accent-text); }
[data-theme="retro"] .cartbar-btn { background: var(--accent); color: var(--accent-text); }
[data-theme="retro"] :is(.cartbar-cta, #cart-badge) { background: var(--pop); color: var(--pop-text); border: 2px solid var(--ink); }
[data-theme="retro"] .fab { background: var(--pop); color: var(--pop-text); }
[data-theme="retro"] .fab-badge { background: var(--accent); color: var(--accent-text); }
[data-theme="retro"] .size-btn[aria-pressed="true"] { background: var(--accent); color: var(--accent-text); }
[data-theme="retro"] .amt { color: var(--accent); background: color-mix(in srgb, var(--pop) 35%, transparent); padding: 0 2px; border-radius: 3px; }
[data-theme="retro"] .cl-note { background: color-mix(in srgb, var(--pop) 25%, transparent); border-left-color: var(--pop); }
@media (min-width: 601px) { [data-theme="retro"] .card { border: 2px solid var(--ink); } }

/* ===== 主题：冬日小酒馆（bistro）：酒红头部 + 红白格子边 + 大雪花 ===== */
:root[data-theme="bistro"] {
  color-scheme: light;
  --bg: #f7f1e8; --surface: #fffdf9; --surface-2: #efe5d6; --text: #2a1a1a; --muted: #77615c;
  --border: #e6d9c6; --accent: #7a1f2b; --accent-text: #ffffff; --soft: #f3e1e1;
  --shadow: 0 2px 12px rgba(42, 26, 26, .06); --wine: #7a1f2b; --snow: #f7f1e8;
}
@media (prefers-color-scheme: dark) {
  :root[data-theme="bistro"] {
    color-scheme: dark;
    --bg: #181112; --surface: #221819; --surface-2: #2c2021; --text: #f3e9e3; --muted: #b5a29c;
    --border: #3a2a2b; --accent: #e0707e; --accent-text: #2a0d12; --soft: #3a2226; --shadow: none;
  }
}
:root { --flake: url("data:image/svg+xml,<svg xmlns='http://www.w3.org/2000/svg' viewBox='-100 -100 200 200'><g fill='none' stroke='black' stroke-width='7' stroke-linecap='round' stroke-linejoin='round'><path id='a' d='M0-8V-94M0-34L-20-52M0-34L20-52M0-60L-15-74M0-60L15-74M0-82L-8-90M0-82L8-90'/><use href='%23a' transform='rotate(60)'/><use href='%23a' transform='rotate(120)'/><use href='%23a' transform='rotate(180)'/><use href='%23a' transform='rotate(240)'/><use href='%23a' transform='rotate(300)'/><path d='M0-18L15.6-9V9L0 18L-15.6 9V-9Z'/></g></svg>"); }
[data-theme="bistro"] .hero { background: var(--wine); padding-bottom: 14px; }
[data-theme="bistro"] .hero::after {  /* 底部两排红白格子，像桌布边 */
  content: ''; position: absolute; left: 0; right: 0; bottom: 0; z-index: 2; height: 14px;
  background: repeating-conic-gradient(var(--wine) 0 25%, var(--snow) 0 50%) 0 0 / 14px 14px;
}
[data-theme="bistro"] .brand { color: var(--snow); }
[data-theme="bistro"] .tagline { color: #e9c9c9; }
[data-theme="bistro"] .hero-actions .btn { background: var(--snow); color: var(--wine); border-color: var(--snow); }
/* 雪花画在头部右侧；上面再叠一层同样的头部内容，用雪花形状裁剪并反色，压到雪花的文字就变成酒红色 */
[data-theme="bistro"] .hero-inner:not(.hero-invert)::before {
  content: ''; position: absolute; right: 0; top: 50%; width: min(45%, 300px); aspect-ratio: 1; transform: translateY(-50%);
  background: var(--snow); -webkit-mask: var(--flake) center / contain no-repeat; mask: var(--flake) center / contain no-repeat;
  pointer-events: none;  /* 雪花盖住按钮时，点击仍然穿透到按钮 */
}
[data-theme="bistro"] .hero-invert {
  display: flex; position: absolute; top: 0; left: 0; right: 0; z-index: 1; pointer-events: none;
  -webkit-mask: var(--flake) right center / min(45%, 300px) auto no-repeat; mask: var(--flake) right center / min(45%, 300px) auto no-repeat;
}
[data-theme="bistro"] .hero-invert :is(.brand, .tagline) { color: var(--wine); }
[data-theme="bistro"] .hero-invert .hero-actions .btn { background: var(--wine); color: var(--snow); border-color: var(--wine); }
[data-theme="bistro"] :is(.dish-name, .cat-title, .sheet h2, .checklist h3) { font-family: 'Songti SC', 'Noto Serif SC', 'STSong', Georgia, serif; }
[data-theme="bistro"] .rail { background: var(--surface-2); }
[data-theme="bistro"] .fab { background: var(--surface); color: var(--accent); border: 2px solid var(--accent); }
[data-theme="bistro"] .fab-badge { background: var(--accent); color: var(--accent-text); }

@media print { .toolbar, .rail, .cartbar, .fab, .hero-actions, .qty-slot { display: none !important; } body { padding-bottom: 0; } }
</style>
</head>
<body>
<header class="hero">
  <div class="wrap hero-inner">
    {{logo}}
    <div>
      <h1 class="brand">{{title}}</h1>
      <p class="tagline">{{dish_count}} 道家常菜 · 今天想吃点什么？</p>
    </div>
    <div class="hero-actions">
      <button id="random" class="btn btn-soft" type="button">🎲 今天吃什么</button>
      <button id="theme" class="btn btn-ghost" type="button" aria-label="换主题">🎨 主题</button>
    </div>
  </div>
</header>

<div class="toolbar">
  <div class="wrap">
    <div class="search-row">
      <input id="search" type="search" placeholder="搜索菜名、食材…" autocomplete="off" aria-label="搜索菜名、食材">
      <button class="toggle" type="button" data-filter="video" aria-pressed="false">▶ 视频</button>
      <button class="toggle" type="button" data-filter="recipe" aria-pressed="false" {{recipe_toggle}}>📖 做法</button>
    </div>
  </div>
</div>

<div class="wrap layout">
  <nav id="chips" class="rail" aria-label="菜品分类"></nav>
  <div class="content">
    <main id="menu"></main>
    <p id="empty" class="empty" hidden>没有找到符合条件的菜 🐾</p>
  </div>
</div>
<footer class="wrap footer">{{footer_img}}<p>{{title}} · 用心做好每一顿饭</p></footer>

<div id="cartbar" class="cartbar" hidden>
  <button id="open-cart" class="cartbar-btn" type="button">
    <span class="cart-icon" aria-hidden="true">🛒<span id="cart-badge"></span></span>
    <span id="cart-summary"></span>
    <span class="cartbar-cta">查看点单</span>
  </button>
</div>

<dialog id="meal-dialog" class="sheet" aria-labelledby="meal-title">
  <div class="sheet-inner" tabindex="-1" autofocus>
    <div class="sheet-head">
      <div><h2 id="meal-title">🎲 今天吃什么</h2><p id="meal-hint" class="eyebrow"></p></div>
      <button class="icon-btn" type="button" data-close aria-label="关闭">✕</button>
    </div>
    <div class="sheet-body">
      <div id="meal-counts"></div>
      <ul id="meal-result" class="cart-list meal-result"></ul>
    </div>
    <div class="sheet-foot meal-actions">
      <button id="meal-add" class="btn btn-ghost" type="button" hidden>全部加入点单</button>
      <button id="meal-roll" class="btn btn-primary" type="button">🎲 生成</button>
    </div>
  </div>
</dialog>

<dialog id="dish-dialog" class="sheet" aria-labelledby="dish-name">
  <div class="sheet-inner" tabindex="-1" autofocus>
    <div class="sheet-head">
      <div><p id="dish-cat" class="eyebrow"></p><h2 id="dish-name"></h2><div id="dish-tags" class="tags"></div></div>
      <button class="icon-btn" type="button" data-close aria-label="关闭">✕</button>
    </div>
    <div class="sheet-body">
      <div id="dish-links" class="links dish-links"></div>
      <p id="dish-recipe" class="recipe"></p>
      <div id="dish-checklist" class="checklist" hidden></div>
    </div>
    <div class="sheet-foot">
      <button id="dish-cook" class="btn btn-ghost" type="button" aria-pressed="false"></button>
      <div id="dish-qty" class="qty-slot big"></div>
    </div>
  </div>
</dialog>

<button id="cooking-fab" class="fab" type="button" hidden aria-label="正在做的菜">
  <span aria-hidden="true">🍳</span><span id="cooking-badge" class="fab-badge" hidden></span>
</button>

<dialog id="cook-dialog" class="sheet" aria-labelledby="cook-title">
  <div class="sheet-inner" tabindex="-1" autofocus>
    <div class="sheet-head">
      <div><h2 id="cook-title">🍳 正在做</h2><p class="eyebrow">点菜名回到做法，做好了点 ✓</p></div>
      <button class="icon-btn" type="button" data-close aria-label="关闭">✕</button>
    </div>
    <div class="sheet-body"><ul id="cook-list" class="cart-list"></ul></div>
  </div>
</dialog>

<dialog id="cart-dialog" class="sheet" aria-labelledby="cart-title">
  <div class="sheet-inner" tabindex="-1" autofocus>
    <div class="sheet-head">
      <h2 id="cart-title">我的点单</h2>
      <button class="icon-btn" type="button" data-close aria-label="关闭">✕</button>
    </div>
    <div class="sheet-body">
      <div id="cart-empty" class="cart-empty">{{empty_img}}<p>还没有点菜哦，去菜单里挑挑吧</p></div>
      <ul id="cart-list" class="cart-list"></ul>
      <label class="note-label" for="cart-note">备注</label>
      <textarea id="cart-note" rows="2" placeholder="比如：少辣、晚上7点吃"></textarea>
    </div>
    <div class="sheet-foot">
      <button id="clear-cart" class="btn btn-ghost" type="button">清空</button>
      <button id="share-cart" class="btn btn-soft" type="button" hidden>分享</button>
      <button id="copy-cart" class="btn btn-primary" type="button">复制点单</button>
    </div>
  </div>
</dialog>

<div id="toast" class="toast" role="status" aria-live="polite"></div>

<script type="application/json" id="menu-data">{{data}}</script>
<script>
(() => {
  'use strict';
  const data = JSON.parse(document.getElementById('menu-data').textContent);
  const dishes = data.dishes;
  const byName = new Map(dishes.map(d => [d.name, d]));
  const $ = id => document.getElementById(id);
  const el = (tag, cls, text) => {
    const e = document.createElement(tag);
    if (cls) e.className = cls;
    if (text != null) e.textContent = text;
    return e;
  };

  // 点单保存在浏览器本地；隐私模式等无法保存时照常使用
  const store = {
    get(key, fallback) { try { const v = localStorage.getItem(key); return v ? JSON.parse(v) : fallback; } catch (e) { return fallback; } },
    set(key, value) { try { localStorage.setItem(key, JSON.stringify(value)); } catch (e) { /* 忽略 */ } },
  };
  const CART_KEY = 'bistro-cart', NOTE_KEY = 'bistro-note';
  const cart = store.get(CART_KEY, {});
  for (const name of Object.keys(cart)) {
    if (!byName.has(name) || !(cart[name] > 0)) delete cart[name];  // 菜单更新后去掉已删除的菜
  }
  const state = { cat: 'all', q: '', video: false, recipe: false };

  // --- 分类标签 ---
  const chips = $('chips'), menuEl = $('menu'), toolbar = document.querySelector('.toolbar');
  // 左侧分类栏吸顶在搜索栏下面，需要知道搜索栏的高度
  const setToolbarHeight = () => document.documentElement.style.setProperty('--toolbar-h', toolbar.offsetHeight + 'px');
  setToolbarHeight();
  if (window.ResizeObserver) new ResizeObserver(setToolbarHeight).observe(toolbar);
  const addChip = (key, label, count) => {
    const b = el('button', 'chip');
    b.type = 'button';
    b.dataset.cat = key;
    b.append(el('span', null, label), el('span', 'chip-count', count));
    b.addEventListener('click', () => {
      state.cat = key;
      apply();
      b.scrollIntoView({ block: 'nearest', inline: 'nearest' });
      const top = menuEl.getBoundingClientRect().top + scrollY - toolbar.offsetHeight;
      if (scrollY > top) scrollTo({ top, behavior: 'smooth' });
    });
    chips.append(b);
  };
  addChip('all', '全部', dishes.length);
  data.categories.forEach(c => addChip(c.name, c.name, c.count));

  // --- 菜品卡片 ---
  const linkChip = ([label, url]) => {
    const a = el('a', 'link-chip', '▶ ' + label);
    a.href = url;
    a.target = '_blank';
    a.rel = 'noopener';
    return a;
  };
  const tagsFor = d => {
    const tags = [];
    if (d.todo) tags.push(el('span', 'tag tag-todo', '还没做'));
    if (d.recipe) tags.push(el('span', 'tag', d.checklist ? '📋 步骤清单' : '📖 有做法'));
    return tags;
  };
  const qtySlot = (name, cls) => {
    const slot = el('div', cls || 'qty-slot');
    slot.dataset.qty = name;
    renderQty(slot);
    return slot;
  };
  function renderQty(slot) {
    const name = slot.dataset.qty, n = cart[name] || 0;
    const button = (cls, text, role, label, delta) => {
      const b = el('button', cls, text);
      b.type = 'button';
      b.dataset.role = role;
      b.setAttribute('aria-label', label + name);
      b.addEventListener('click', e => { e.stopPropagation(); change(name, delta); });
      return b;
    };
    slot.replaceChildren();
    if (!name) return;
    if (!n) {
      slot.append(button('add-btn', slot.classList.contains('big') ? '+ 加入点单' : '+', 'add', '加入点单：', 1));
    } else {
      slot.append(button('step', '−', 'minus', '减少一份：', -1), el('span', 'qty-n', n), button('step', '+', 'plus', '再加一份：', 1));
    }
  }

  const sections = new Map();
  data.categories.forEach(c => {
    const sec = el('section', 'cat');
    const count = el('span', 'cat-count');
    const title = el('h2', 'cat-title');
    title.append(el('span', null, c.name), count);
    const grid = el('div', 'grid');
    sec.append(title, grid);
    menuEl.append(sec);
    sections.set(c.name, { sec, grid, count, visible: 0 });
  });
  dishes.forEach(d => {
    d.search = (d.name + ' ' + d.cat + ' ' + d.recipe).toLowerCase();
    const card = el('article', 'card');
    const main = el('button', 'card-main');
    main.type = 'button';
    main.append(el('span', 'dish-name', d.name));
    const tags = tagsFor(d);
    if (tags.length) { const t = el('span', 'tags'); t.append(...tags); main.append(t); }
    main.addEventListener('click', () => openDish(d));
    const body = el('div', 'card-body');
    body.append(main);
    if (d.links.length) { const links = el('div', 'links'); links.append(...d.links.map(linkChip)); body.append(links); }
    card.append(body, qtySlot(d.name));
    d.card = card;
    sections.get(d.cat).grid.append(card);
  });

  // --- 筛选：分类、搜索、只看有视频/做法 ---
  function apply() {
    const q = state.q.trim().toLowerCase();
    let total = 0, matched = 0;
    const catCounts = new Map();  // 分类标签上的数字：符合搜索和视频/做法筛选的菜数
    sections.forEach(s => { s.visible = 0; });
    dishes.forEach(d => {
      const match = (!q || d.search.includes(q)) && (!state.video || d.links.length > 0) && (!state.recipe || !!d.recipe);
      d.match = match;
      if (match) { catCounts.set(d.cat, (catCounts.get(d.cat) || 0) + 1); matched++; }
      d.visible = match && (state.cat === 'all' || d.cat === state.cat);
      d.card.hidden = !d.visible;
      if (d.visible) { sections.get(d.cat).visible++; total++; }
    });
    sections.forEach(s => { s.sec.hidden = !s.visible; s.count.textContent = s.visible + ' 道'; });
    $('empty').hidden = total > 0;
    chips.querySelectorAll('.chip').forEach(c => {
      const n = c.dataset.cat === 'all' ? matched : (catCounts.get(c.dataset.cat) || 0);
      c.querySelector('.chip-count').textContent = n;
      c.classList.toggle('chip-empty', n === 0);
      c.setAttribute('aria-pressed', String(c.dataset.cat === state.cat));
    });
  }
  $('search').addEventListener('input', e => { state.q = e.target.value; apply(); });
  document.querySelectorAll('.toggle').forEach(b => b.addEventListener('click', () => {
    state[b.dataset.filter] = !state[b.dataset.filter];
    b.setAttribute('aria-pressed', String(state[b.dataset.filter]));
    apply();
  }));

  // --- 菜品详情 ---
  const dishDialog = $('dish-dialog');
  function openDish(d) {
    $('dish-cat').textContent = d.cat;
    $('dish-name').textContent = d.name;
    $('dish-tags').replaceChildren(...tagsFor(d).filter(t => t.classList.contains('tag-todo')));
    $('dish-links').replaceChildren(...d.links.map(linkChip));
    $('dish-links').hidden = !d.links.length;
    const recipe = $('dish-recipe');
    recipe.textContent = d.recipe || d.videoText || '还没有记录做法';
    recipe.classList.toggle('muted', !d.recipe && !d.videoText);
    recipe.hidden = !data.showRecipes && !d.videoText;
    const checklist = $('dish-checklist');
    checklist.hidden = !d.checklist;
    if (d.checklist) { recipe.hidden = true; renderChecklist(d); }
    $('dish-qty').dataset.qty = d.name;
    renderQty($('dish-qty'));
    currentDish = d;
    renderCookButton();
    if (!dishDialog.open) dishDialog.showModal();
    dishDialog.querySelector('.sheet-body').scrollTop = 0;
  }

  // --- Markdown做法 → 可勾选的步骤清单，用量随尺寸切换；进度保存在浏览器本地 ---
  const CHECK_KEY = 'bistro-checklist';
  const checks = store.get(CHECK_KEY, {});
  function renderChecklist(d) {
    const c = d.checklist, root = $('dish-checklist');
    let saved = checks[d.name];
    if (!saved || saved.v !== c.v) {
      const done = [];
      c.sections.forEach(s => s.items.forEach(it => { if (it.done) done.push(it.id); }));
      saved = { v: c.v, size: c.default, done };
    }
    const size = Math.min(saved.size, Math.max(c.sizes.length - 1, 0));
    const done = new Set(saved.done);
    const save = () => {
      saved.done = [...done];
      checks[d.name] = saved;
      store.set(CHECK_KEY, checks);
      if (cookDialog.open) refreshCooking();  // 从「正在做」列表打开的菜，同步更新列表里的步骤进度
    };
    const textOf = parts => parts.map(p => Array.isArray(p) ? el('b', 'amt', p[size]) : document.createTextNode(p));

    const bar = el('div', 'checklist-bar');
    if (c.sizes.length > 1) {
      const sizes = el('div', 'sizes');
      sizes.setAttribute('role', 'group');
      sizes.setAttribute('aria-label', '选择尺寸');
      c.sizes.forEach((label, i) => {
        const b = el('button', 'size-btn', label);
        b.type = 'button';
        b.setAttribute('aria-pressed', String(i === size));
        b.addEventListener('click', () => {
          saved.size = i;
          save();
          const body = root.closest('.sheet-body'), top = body.scrollTop;
          renderChecklist(d);
          body.scrollTop = top;
          root.querySelectorAll('.size-btn')[i].focus();
        });
        sizes.append(b);
      });
      bar.append(sizes);
    }
    const total = c.sections.reduce((n, s) => n + s.items.filter(it => it.k === 'check').length, 0);
    const progress = el('div', 'progress'), track = el('div', 'progress-track'), fill = el('div', 'progress-fill');
    const count = el('span');
    track.append(fill);
    progress.append(track, count);
    const reset = el('button', 'reset-btn', '重置');
    reset.type = 'button';
    reset.addEventListener('click', () => {
      done.clear();
      save();
      root.querySelectorAll('.cl-check').forEach(li => { li.classList.remove('done'); li.querySelector('input').checked = false; });
      updateProgress();
    });
    function updateProgress() {
      count.textContent = done.size + ' / ' + total + ' 步';
      fill.style.width = (total ? done.size / total * 100 : 0) + '%';
      reset.disabled = !done.size;
    }
    if (total) bar.append(progress, reset);

    const nodes = [];
    if (bar.children.length) nodes.push(bar);
    c.sections.forEach(s => {
      if (s.title) nodes.push(el('h3', null, s.title));
      let list = null;
      s.items.forEach(it => {
        if (it.k === 'note' || it.k === 'text') {
          const p = el(it.k === 'note' ? 'div' : 'p', 'cl-' + it.k);
          p.append(...textOf(it.p));
          nodes.push(p);
          list = null;
          return;
        }
        if (!list) { list = el('ul'); nodes.push(list); }
        const li = el('li', 'cl-' + it.k);
        if (it.k === 'check') {
          const label = el('label'), box = el('input'), text = el('span');
          box.type = 'checkbox';
          box.checked = done.has(it.id);
          li.classList.toggle('done', box.checked);
          text.append(...textOf(it.p));
          box.addEventListener('change', () => {
            if (box.checked) done.add(it.id); else done.delete(it.id);
            li.classList.toggle('done', box.checked);
            save();
            updateProgress();
            if (box.checked && done.size === total) toast('全部完成啦 🎉');
            else if (box.checked && setCooking(d.name, true)) toast('已放到右下角 🍳，随时点它回来');
          });
          label.append(box, text);
          li.append(label);
        } else {
          li.append(...textOf(it.p));
        }
        list.append(li);
      });
    });
    root.replaceChildren(...nodes);
    updateProgress();
  }

  // --- 主题：点「🎨 主题」轮流切换，保存在浏览器本地 ---
  const THEMES = [['retro', '复古街机'], ['bistro', '冬日小酒馆'], ['classic', '经典橙']];
  const heroInner = document.querySelector('.hero-inner');
  const invert = heroInner.cloneNode(true);  // 冬日小酒馆的雪花反色层
  invert.classList.add('hero-invert');
  invert.setAttribute('aria-hidden', 'true');
  invert.inert = true;
  invert.querySelectorAll('[id]').forEach(e => e.removeAttribute('id'));
  heroInner.after(invert);
  $('theme').addEventListener('click', () => {
    const i = THEMES.findIndex(t => t[0] === document.documentElement.dataset.theme);
    const [key, label] = THEMES[(i + 1) % THEMES.length];
    document.documentElement.dataset.theme = key;
    store.set('bistro-theme', key);
    toast('主题：' + label);
  });

  // --- 正在做：点「开始做」或勾选清单步骤后，右下角出现🍳，随时回到这道菜 ---
  const COOK_KEY = 'bistro-cooking';
  const cooking = store.get(COOK_KEY, []).filter(n => byName.has(n));  // 菜单更新后去掉已删除的菜
  const cookDialog = $('cook-dialog'), fab = $('cooking-fab');
  let currentDish = null;  // 详情里正在看的菜
  function setCooking(name, on) {
    const i = cooking.indexOf(name);
    if (on === (i >= 0)) return false;
    if (on) cooking.push(name); else cooking.splice(i, 1);
    store.set(COOK_KEY, cooking);
    refreshCooking();
    return true;
  }
  function cookProgress(d) {
    const c = d.checklist, saved = c && checks[d.name];
    if (!c) return '';
    const total = c.sections.reduce((n, s) => n + s.items.filter(it => it.k === 'check').length, 0);
    return (saved && saved.v === c.v ? saved.done.length : 0) + ' / ' + total + ' 步';
  }
  function renderCookButton() {
    const b = $('dish-cook'), on = !!currentDish && cooking.includes(currentDish.name);
    b.textContent = on ? '✓ 做完了' : '🍳 开始做';
    b.setAttribute('aria-pressed', String(on));
  }
  function refreshCooking() {
    fab.hidden = !cooking.length;
    $('cooking-badge').hidden = cooking.length < 2;
    $('cooking-badge').textContent = cooking.length;
    if (currentDish) renderCookButton();
    $('cook-list').replaceChildren(...cooking.map(name => {
      const d = byName.get(name);
      const open = el('button', 'meal-name', name);
      open.type = 'button';
      open.addEventListener('click', () => openDish(d));
      const info = el('div', 'meal-item');
      info.append(open);
      if (d.checklist) info.append(el('span', 'cook-progress', '📋 ' + cookProgress(d)));
      const finish = el('button', 'icon-btn', '✓');
      finish.type = 'button';
      finish.setAttribute('aria-label', '做完了：' + name);
      finish.addEventListener('click', () => setCooking(name, false));
      const li = el('li');
      li.append(info, finish);
      return li;
    }));
    if (!cooking.length && cookDialog.open) cookDialog.close();
  }
  $('dish-cook').addEventListener('click', () => {
    const on = !cooking.includes(currentDish.name);
    setCooking(currentDish.name, on);
    toast(on ? '已放到右下角 🍳，随时点它回来' : '做好啦，辛苦了 👏');
  });
  // 只做一道菜时直接打开它；多道菜时先列出来
  fab.addEventListener('click', () => {
    if (cooking.length === 1) openDish(byName.get(cooking[0]));
    else { refreshCooking(); cookDialog.showModal(); }
  });

  // --- 随机配菜：选好荤菜/素菜/主食各几道，随机配一桌（不重复） ---
  const MEAL_KEY = 'bistro-meal';
  const mealDialog = $('meal-dialog'), groups = data.mealGroups;
  const mealCounts = store.get(MEAL_KEY, {});
  groups.forEach(g => { if (!(mealCounts[g.name] >= 0)) mealCounts[g.name] = g.default; });
  let meal = [];  // [{group, dish}]
  const poolFor = group => dishes.filter(d => d.group === group && d.match);  // 也遵守搜索和视频/做法筛选
  const pick = (pool, used) => {
    const choices = pool.filter(d => !used.has(d.name));
    return choices.length ? choices[Math.floor(Math.random() * choices.length)] : null;
  };
  function renderMealCounts() {
    const focused = document.activeElement && document.activeElement.getAttribute('aria-label');
    $('meal-counts').replaceChildren(...groups.map(g => {
      const n = mealCounts[g.name], available = poolFor(g.name).length;
      const step = (text, delta, disabled, label) => {
        const b = el('button', 'step', text);
        b.type = 'button';
        b.disabled = disabled;
        b.setAttribute('aria-label', label + g.name);
        b.addEventListener('click', () => { mealCounts[g.name] = n + delta; store.set(MEAL_KEY, mealCounts); renderMealCounts(); });
        return b;
      };
      const label = el('div', 'meal-count-label', g.name);
      label.append(el('span', 'cart-item-cat', '可选 ' + available + ' 道'));
      const stepper = el('div', 'qty-slot');
      stepper.append(step('−', -1, n <= 0, '少一道'), el('span', 'qty-n', n), step('+', 1, n >= Math.min(available, 9), '多一道'));
      const row = el('div', 'meal-count');
      row.append(label, stepper);
      return row;
    }));
    const filters = [state.video && '有视频', state.recipe && '有做法', state.q.trim() && '搜索“' + state.q.trim() + '”'].filter(Boolean);
    $('meal-hint').textContent = filters.length ? '只从符合筛选的菜里选：' + filters.join('、') : '选好每类几道，帮你随机配一桌';
    $('meal-roll').disabled = !groups.some(g => mealCounts[g.name] > 0);
    const again = focused && $('meal-counts').querySelector('[aria-label="' + CSS.escape(focused) + '"]');
    if (again) (again.disabled ? again.parentNode.querySelector('button:not(:disabled)') || $('meal-roll') : again).focus();
  }
  function renderMeal() {
    $('meal-result').replaceChildren(...meal.map((m, i) => {
      const name = el('button', 'meal-name', m.dish.name);
      name.type = 'button';
      name.addEventListener('click', () => openDish(m.dish));
      const top = el('div', 'meal-top');
      top.append(el('span', 'tag', m.group), name);
      const info = el('div', 'meal-item');
      info.append(top);
      if (m.dish.links.length) { const links = el('div', 'links'); links.append(...m.dish.links.map(linkChip)); info.append(links); }
      const swap = el('button', 'icon-btn', '🔄');
      swap.type = 'button';
      swap.setAttribute('aria-label', '换一道' + m.group + '：' + m.dish.name);
      swap.addEventListener('click', () => swapMeal(i));
      const li = el('li');
      li.append(info, swap, qtySlot(m.dish.name));
      return li;
    }));
    $('meal-add').hidden = !meal.length;
    $('meal-roll').textContent = meal.length ? '🎲 重新生成' : '🎲 生成';
  }
  function rollMeal() {
    const used = new Set();
    let short = false;
    meal = [];
    groups.forEach(g => {
      const pool = poolFor(g.name);
      for (let i = 0; i < mealCounts[g.name]; i++) {
        const d = pick(pool, used);
        if (!d) { short = true; break; }
        used.add(d.name);
        meal.push({ group: g.name, dish: d });
      }
    });
    renderMeal();
    if (short) toast('符合条件的菜不够，已经尽量选了');
  }
  function swapMeal(i) {
    const d = pick(poolFor(meal[i].group), new Set(meal.map(m => m.dish.name)));
    if (!d) { toast('这一类没有别的菜可以换了'); return; }
    meal[i] = { group: meal[i].group, dish: d };
    renderMeal();
    $('meal-result').children[i].querySelector('.icon-btn').focus();
  }
  $('random').addEventListener('click', () => { renderMealCounts(); renderMeal(); mealDialog.showModal(); });
  $('meal-roll').addEventListener('click', rollMeal);
  $('meal-add').addEventListener('click', () => {
    let added = 0;
    meal.forEach(m => { if (!cart[m.dish.name]) { cart[m.dish.name] = 1; added++; } });
    store.set(CART_KEY, cart);
    refreshCart();
    toast(added ? '已加入 ' + added + ' 道菜' : '这些菜都已经在点单里了');
  });

  // --- 点单 ---
  const cartDialog = $('cart-dialog'), noteEl = $('cart-note');
  noteEl.value = store.get(NOTE_KEY, '');
  noteEl.addEventListener('input', () => store.set(NOTE_KEY, noteEl.value));
  function change(name, delta) {
    const before = cart[name] || 0, after = Math.max(0, before + delta);
    if (after) cart[name] = after; else delete cart[name];
    store.set(CART_KEY, cart);
    refreshCart();
    if (!before && after) toast('已加入：' + name);
  }
  function refreshCart() {
    // 重新渲染后把焦点放回同一个菜的按钮上，方便键盘操作
    const active = document.activeElement;
    const slot = active && active.closest ? active.closest('[data-qty]') : null;
    const scope = slot ? (slot.id ? slot : slot.closest('[id]')) : null;
    const focus = slot && { name: slot.dataset.qty, role: active.dataset.role, scopeId: scope && scope.id };

    const names = Object.keys(cart);
    const list = $('cart-list');
    list.replaceChildren(...names.map(name => {
      const li = el('li'), label = el('div', 'cart-item-name', name);
      label.append(el('span', 'cart-item-cat', byName.get(name).cat));
      li.append(label, qtySlot(name));
      return li;
    }));
    document.querySelectorAll('[data-qty]').forEach(renderQty);
    const portions = names.reduce((sum, n) => sum + cart[n], 0);
    $('cartbar').hidden = !names.length;
    document.body.classList.toggle('has-cart', names.length > 0);
    $('cart-badge').textContent = portions;
    $('cart-summary').textContent = '已点 ' + names.length + ' 道菜';
    $('cart-empty').hidden = names.length > 0;
    ['clear-cart', 'copy-cart', 'share-cart'].forEach(id => { $(id).disabled = !names.length; });

    if (focus && focus.scopeId) {
      const root = $(focus.scopeId);
      const target = root.matches('[data-qty]') ? root : root.querySelector('[data-qty="' + CSS.escape(focus.name) + '"]');
      const button = target && (target.querySelector('[data-role="' + focus.role + '"]') || target.querySelector('button'));
      if (button) button.focus();
    }
  }
  const orderText = () => {
    const names = Object.keys(cart);
    const lines = names.map((n, i) => (i + 1) + '. ' + n + (cart[n] > 1 ? ' ×' + cart[n] : ''));
    const note = noteEl.value.trim();
    return data.title + ' 点单（' + names.length + ' 道菜）\\n' + lines.join('\\n') + (note ? '\\n备注：' + note : '');
  };
  async function copyText(text) {
    try { await navigator.clipboard.writeText(text); return true; } catch (e) { /* 退回旧方法 */ }
    const ta = el('textarea');
    ta.value = text;
    cartDialog.append(ta);  // 放在对话框里，避免被模态对话框挡住
    ta.select();
    let ok = false;
    try { ok = document.execCommand('copy'); } catch (e) { /* 忽略 */ }
    ta.remove();
    return ok;
  }
  $('open-cart').addEventListener('click', () => cartDialog.showModal());
  $('copy-cart').addEventListener('click', async () => {
    toast(await copyText(orderText()) ? '已复制，发给大厨吧 👨‍🍳' : '复制失败，请手动截图');
  });
  if (navigator.share) {
    $('share-cart').hidden = false;
    $('share-cart').addEventListener('click', () => navigator.share({ title: data.title, text: orderText() }).catch(() => {}));
  }
  $('clear-cart').addEventListener('click', () => {
    if (!confirm('确定清空点单吗？')) return;
    for (const name of Object.keys(cart)) delete cart[name];
    store.set(CART_KEY, cart);
    refreshCart();
  });

  // --- 对话框：点背景或✕关闭 ---
  document.querySelectorAll('dialog').forEach(dialog => {
    dialog.addEventListener('click', e => { if (e.target === dialog) dialog.close(); });
    dialog.querySelectorAll('[data-close]').forEach(b => b.addEventListener('click', () => dialog.close()));
  });
  dishDialog.addEventListener('close', () => {
    if (dishDialog.open) return;  // 关闭后又立刻打开了别的菜，不要清掉它
    $('dish-qty').dataset.qty = '';
    renderQty($('dish-qty'));
    currentDish = null;
  });

  let toastTimer;
  function toast(message) {
    const t = $('toast');
    // 有对话框打开时，把提示放进对话框，才能显示在最上层
    const host = [...document.querySelectorAll('dialog[open]')].pop() || document.body;
    if (t.parentNode !== host) host.append(t);
    t.textContent = message;
    t.classList.add('show');
    clearTimeout(toastTimer);
    toastTimer = setTimeout(() => t.classList.remove('show'), 1800);
  }

  apply();
  refreshCart();
  refreshCooking();
})();
</script>
</body>
</html>
"""


def main():
    menu = load_menu()
    dishes = [d for ds in menu.values() for d in ds]
    data = {
        'title': TITLE,
        'showRecipes': SHOW_RECIPES,
        'categories': [{'name': c, 'count': len(ds)} for c, ds in menu.items()],
        'mealGroups': [{'name': g, 'default': MEAL_DEFAULTS.get(g, 1)} for g in MEAL_GROUPS],
        'dishes': dishes,
    }
    values = {
        'title': html.escape(TITLE),
        'font_face': font_face(TITLE),
        'logo': image_tag('assets/pipi3.png', 'logo'),
        'empty_img': image_tag('assets/pipi4.png', 'empty-cat'),
        'footer_img': image_tag('assets/pipi2.png', 'footer-cat'),
        'dish_count': str(len(dishes)),
        'recipe_toggle': '' if SHOW_RECIPES else 'hidden',
        # "</" 转义后放进 <script>，菜名/做法里有 </script> 也不会破坏网页
        'data': json.dumps(data, ensure_ascii=False).replace('</', '<\\/'),
    }
    page = re.sub(r'\{\{(\w+)\}\}', lambda m: values[m.group(1)], PAGE)
    with open(HTML_OUTPUT_FILE, 'w', encoding='utf-8') as f:
        f.write(page)
    print(f"菜谱网页 '{HTML_OUTPUT_FILE}' 已成功生成！（{len(dishes)} 道菜，{os.path.getsize(HTML_OUTPUT_FILE) / 1024:.0f} KB）")


if __name__ == '__main__':
    main()
