import re
import unittest
import urllib.parse
from html.parser import HTMLParser
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
INLINE = {"a", "span", "mark", "strong", "em", "b", "i", "code", "small", "abbr", "sup", "sub"}
VOID = {"meta", "link", "br", "hr", "img", "input"}


def page():
    return (ROOT / "index.html").read_text(encoding="utf-8")


class _Text(HTMLParser):
    """Collects text; inline tags join without space, block tags separate with a space."""

    def __init__(self, section_id=None):
        super().__init__(convert_charrefs=True)
        self.section_id = section_id
        self.parts = []
        self.skip = 0
        self.depth = None  # depth counter inside the target section
        self.stack = []

    def _active(self):
        return self.section_id is None or self.depth is not None

    def handle_starttag(self, tag, attrs):
        if tag in VOID:
            if self._active() and tag not in INLINE:
                self.parts.append(" ")
            return
        self.stack.append(tag)
        if tag in ("script", "style"):
            self.skip += 1
        if self.section_id is not None and self.depth is None:
            if tag == "section" and dict(attrs).get("id") == self.section_id:
                self.depth = 0
            return
        if self.depth is not None:
            self.depth += 1
        if self._active() and tag not in INLINE:
            self.parts.append(" ")

    def handle_endtag(self, tag):
        if tag in VOID:
            return
        if self.stack and self.stack[-1] == tag:
            self.stack.pop()
        if tag in ("script", "style"):
            self.skip -= 1
        if self.depth is not None:
            self.depth -= 1
            if self.depth < 0:
                self.depth = None
                self.section_id = "\0done"
                return
        if self._active() and tag not in INLINE:
            self.parts.append(" ")

    def handle_data(self, data):
        if self.skip == 0 and self._active():
            self.parts.append(data)

    def result(self):
        return re.sub(r"\s+", " ", "".join(self.parts)).strip()


def section_text(id):
    p = _Text(id)
    p.feed(page())
    return p.result()


def visible_text():
    p = _Text()
    p.feed(page())
    return p.result()


class _Links(HTMLParser):
    def __init__(self):
        super().__init__()
        self.items = []

    def handle_starttag(self, tag, attrs):
        if tag == "a":
            self.items.append({k: (v if v is not None else "") for k, v in attrs})


def links():
    p = _Links()
    p.feed(page())
    return p.items


def tokens(selector):
    """CSS variables of the rule whose selector equals `selector` exactly."""
    css = "".join(re.findall(r"<style[^>]*>(.*?)</style>", page(), re.S))
    for m in re.finditer(r"([^{}]+)\{([^{}]*)\}", css):
        sels = [s.strip() for s in m.group(1).split(",")]
        if selector in sels:
            return dict(re.findall(r"(--[\w-]+)\s*:\s*([^;]+?)\s*;", m.group(2)))
    return {}


def print_tokens():
    """Tokens of the last rule inside @media print (the one covering dark selectors)."""
    css = "".join(re.findall(r"<style[^>]*>(.*?)</style>", page(), re.S))
    m = re.search(r"@media print\s*\{(.*)\}\s*$", css.strip(), re.S)
    if not m:
        return None, {}
    for r in re.finditer(r"([^{}]+)\{([^{}]*)\}", m.group(1)):
        sels = [x.strip() for x in r.group(1).split(",")]
        if ":root" in sels:
            return sels, dict(re.findall(r"(--[\w-]+)\s*:\s*([^;]+?)\s*;", r.group(2))), r.group(2)
    return None, {}


def _lum(hex_color):
    h = hex_color.strip().lstrip("#")
    ch = []
    for i in (0, 2, 4):
        c = int(h[i:i + 2], 16) / 255
        ch.append(c / 12.92 if c <= 0.03928 else ((c + 0.055) / 1.055) ** 2.4)
    return 0.2126 * ch[0] + 0.7152 * ch[1] + 0.0722 * ch[2]


def contrast(a, b):
    la, lb = sorted((_lum(a), _lum(b)), reverse=True)
    return (la + 0.05) / (lb + 0.05)


class TestFrame(unittest.TestCase):
    def test_head(self):
        self.assertIn('<html lang="ru"', page())
        self.assertIn('<title>ИИ без лишних данных. Воркшоп для компании</title>', page())
        self.assertIn('name="viewport"', page())
        self.assertIn('<link rel="icon" href="data:,">', page())
        self.assertIn('content="Полудневный воркшоп для собственника и топ-менеджера: какие данные можно отдавать ИИ и как."', page())

    def test_sections_in_order(self):
        pos = [page().index(f'<section id="{i}"') for i in ("hero", "problem", "solution", "outcomes", "cta")]
        self.assertEqual(pos, sorted(pos))

    def test_no_external_resources(self):
        for bad in ("<img", "<iframe", "<form", "@import", "url(", "fetch(", "<script src", 'rel="stylesheet"'):
            self.assertNotIn(bad, page())

    def test_forbidden_words(self):
        for bad in ("без утечек", "гарант", "соответств", "внедрим"):
            self.assertNotIn(bad, visible_text().lower())

    def test_toggle_hidden_without_js(self):
        self.assertRegex(page(), r'<button[^>]*id="theme-toggle"[^>]*\bhidden\b')

    def test_dark_tokens_identical(self):
        a = tokens(':root[data-theme="dark"]')
        b = tokens(':root:not([data-theme="light"])')
        self.assertTrue(a)
        self.assertEqual(a, b)

    def test_format_detection(self):
        self.assertIn('<meta name="format-detection" content="telephone=no">', page())

    def test_print_block_matches_light(self):
        css = "".join(re.findall(r"<style[^>]*>(.*?)</style>", page(), re.S)).strip()
        self.assertTrue(css.endswith("}\n}") or re.search(r"@media print\s*\{.*\}\s*$", css, re.S))
        res = print_tokens()
        self.assertTrue(res[0], "print block missing or not last")
        sels, toks, body = res
        self.assertEqual(set(sels), {":root", ':root[data-theme="dark"]', ':root:not([data-theme="light"])'})
        self.assertIn("color-scheme: light", body)
        light = tokens(":root")
        self.assertTrue(light)
        self.assertEqual(toks, light)
        self.assertRegex(css, r"(?s)@media print\s*\{.*\.btn\s*\{[^}]*border:\s*1px solid")

    def test_hover_contrast(self):
        for sel in (":root", ':root[data-theme="dark"]'):
            t = tokens(sel)
            self.assertGreaterEqual(contrast(t["--on-accent"], t["--accent-hover"]), 4.5, sel)

    def test_outcomes_list_role(self):
        self.assertIn('<ol class="grid outcomes" role="list">', page())

    def test_contrast(self):
        for sel in (":root", ':root[data-theme="dark"]'):
            t = tokens(sel)
            for fg, bg in (("text", "bg"), ("text", "surface"), ("muted", "bg"), ("muted", "surface"),
                           ("accent", "surface"), ("accent", "bg"), ("on-accent", "accent")):
                self.assertGreaterEqual(contrast(t["--" + fg], t["--" + bg]), 4.5, (sel, fg, bg))


MSG = 'Здравствуйте! Интересует воркшоп "ИИ без лишних данных". Хотим автоматизировать: '
TELEGRAM_URL = "https://t.me/ahtlv?text=" + urllib.parse.quote(MSG)


class TestHero(unittest.TestCase):
    def test_hero_texts(self):
        t = section_text("hero")
        for s in ("Воркшоп · полдня · собственник и топ-менеджер",
                  "ИИ для рутины. Наружу уходит только обезличенное",
                  "За полдня собственник и топ-менеджер договариваются, какие данные можно отдавать ИИ, и закрепляют это регламентом.",
                  "Подготовь ответ клиенту: Иванов Иван Иванович, тел. +375 (29) 000-00-00, договор № 17, долг 4 200 BYN.",
                  "Подготовь ответ клиенту: [Клиент-1], тел. [Телефон-1], договор [Договор-1], долг [Сумма-1].",
                  "Пример. Данные вымышленные."):
            self.assertIn(s, t)

    def test_single_h1(self):
        self.assertEqual(page().count("<h1"), 1)

    def test_hero_link(self):
        a = [l for l in links() if l.get("href") == TELEGRAM_URL]
        self.assertGreaterEqual(len(a), 1)
        self.assertEqual((a[0]["target"], a[0]["rel"]), ("_blank", "noopener noreferrer"))

    def test_hero_structure(self):
        h = re.search(r'<section id="hero".*?</section>', page(), re.S).group(0)
        self.assertEqual(len(re.findall(r'<a [^>]*class="btn"[^>]*>Написать в Telegram</a>', h)), 1)
        self.assertIn('class="card before"', h)
        self.assertIn('class="card after"', h)
        self.assertEqual(h.count("<mark>"), 4)


class TestBlocks(unittest.TestCase):
    def test_problem(self):
        t = section_text("problem")
        self.assertIn("Почему разговор застревает", t)
        self.assertIn("Вы видите, что можно автоматизировать. Собственник видит риск: данные компании и персональные данные могут уйти наружу.", t)
        self.assertIn("Персональные данные защищает закон № 99-З, коммерческую тайну приходится беречь самим. Пока правил нет, ответ — «нет».", t)

    def test_solution(self):
        t = section_text("solution")
        self.assertIn("Что делаем за полдня", t)
        self.assertIn("Разбираем ваши процессы и данные.", t)
        self.assertIn("Решаем, какие данные отдаём ИИ после обезличивания, а какие не отдаём совсем.", t)
        self.assertIn("На живом примере показываем, как это работает.", t)

    def test_four_outcomes_in_order(self):
        t = section_text("outcomes")
        self.assertIn("С чем вы выходите", t)
        pos = [t.index(s) for s in ("Регламент данных", "Выбранная модель", "План обучения", "Ответственность и риски")]
        self.assertEqual(pos, sorted(pos))
        for s in ("Что можно отдавать ИИ и в каком виде.", "С какой работаете: внешней или локальной.",
                  "Кого и чему учить в работе с ИИ.", "Кто за что отвечает и какие риски приняты."):
            self.assertIn(s, t)
        out = re.search(r'<section id="outcomes".*?</section>', page(), re.S).group(0)
        self.assertEqual(out.count("<li"), 4)
        self.assertEqual(out.count("<h3"), 4)


class TestCta(unittest.TestCase):
    def test_cta(self):
        t = section_text("cta")
        self.assertIn("Обсудим вашу компанию?", t)
        self.assertIn("Напишите, какую рутину хотите автоматизировать и чего опасается собственник.", t)

    def test_two_same_telegram_links(self):
        a = [l for l in links() if l.get("href") == TELEGRAM_URL]
        self.assertEqual(len(a), 2)
        for l in a:
            self.assertEqual((l["target"], l["rel"]), ("_blank", "noopener noreferrer"))

    def test_footer(self):
        f = re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", page().split("<footer", 1)[1].split("</footer>")[0]))
        self.assertIn("Анатолий Хотулёв", f)
        self.assertIn("@ahtlv", f)
        self.assertIn("Воркшоп не заменяет юридическую консультацию.", f)
        footer = page().split("<footer", 1)[1].split("</footer>")[0]
        f_links = re.findall(r'<a [^>]*href="https://t\.me/ahtlv"[^>]*>', footer)
        self.assertEqual(len(f_links), 1)
        self.assertIn('target="_blank"', f_links[0])
        self.assertIn('rel="noopener noreferrer"', f_links[0])

    def test_cta_link_text(self):
        c = re.search(r'<section id="cta".*?</section>', page(), re.S).group(0)
        self.assertEqual(len(re.findall(r'<a [^>]*href="https://t\.me/ahtlv\?text=[^"]*"[^>]*>Написать в Telegram</a>', c)), 1)


if __name__ == "__main__":
    unittest.main()
