"""Сохранение текста в .docx по ГОСТ Р 7.0.97-2025: А4, поля 20/10/20/20 мм, Times New Roman 14 пт,
интервал 1,5, красная строка 1,25 см, выравнивание по ширине, номер страницы вверху по центру со второй страницы."""
import re

# python-docx (и lxml) загружается при первом сохранении документа (план 2.3, Н15, W4-B)

TITLE_RE = re.compile(r"^[А-ЯЁ\s\-«»()]{5,60}$")


def _page_number(section):
    from docx.enum.text import WD_ALIGN_PARAGRAPH
    from docx.oxml import OxmlElement
    from docx.oxml.ns import qn
    from docx.shared import Pt
    section.different_first_page_header_footer = True
    p = section.header.paragraphs[0]
    p.alignment = WD_ALIGN_PARAGRAPH.CENTER
    run = p.add_run()
    for tag, text in (("begin", None), (None, "PAGE"), ("end", None)):
        if tag:
            el = OxmlElement("w:fldChar"); el.set(qn("w:fldCharType"), tag)
        else:
            el = OxmlElement("w:instrText"); el.set(qn("xml:space"), "preserve"); el.text = text
        run._r.append(el)
    run.font.name = "Times New Roman"; run.font.size = Pt(12)


def save_docx(path, text):
    from docx import Document
    from docx.enum.text import WD_ALIGN_PARAGRAPH, WD_LINE_SPACING
    from docx.oxml.ns import qn
    from docx.shared import Cm, Mm, Pt
    doc = Document()
    sec = doc.sections[0]
    sec.page_width, sec.page_height = Mm(210), Mm(297)
    sec.left_margin, sec.right_margin, sec.top_margin, sec.bottom_margin = Mm(20), Mm(10), Mm(20), Mm(20)
    sec.header_distance = Mm(10)
    st = doc.styles["Normal"]
    st.font.name = "Times New Roman"; st.font.size = Pt(14)
    st.element.rPr.rFonts.set(qn("w:eastAsia"), "Times New Roman")
    pf = st.paragraph_format
    pf.line_spacing_rule = WD_LINE_SPACING.ONE_POINT_FIVE; pf.space_before = Pt(0); pf.space_after = Pt(0)
    _page_number(sec)

    body = text.split("\n---\n")[0].strip()          # служебный перечень после «---» в документ не включается
    paras = [x.strip() for x in re.split(r"\n\s*\n|\n", body)]
    title_idx = next((i for i, x in enumerate(paras) if TITLE_RE.match(x or "")), None)
    for i, t in enumerate(paras):
        if not t:
            continue
        t = t.replace("**", "")
        p = doc.add_paragraph(t)
        if title_idx is not None and i < title_idx:          # «шапка»: адресат и заявитель — справа
            p.alignment = WD_ALIGN_PARAGRAPH.LEFT
            p.paragraph_format.left_indent = Cm(8.5)
            p.paragraph_format.line_spacing_rule = WD_LINE_SPACING.SINGLE
        elif i == title_idx:
            p.alignment = WD_ALIGN_PARAGRAPH.CENTER
            p.paragraph_format.space_before = Pt(12); p.paragraph_format.space_after = Pt(6)
            for r in p.runs:
                r.bold = True
        elif title_idx is not None and i == title_idx + 1 and len(t) < 120 and t[:1].islower():
            p.alignment = WD_ALIGN_PARAGRAPH.CENTER            # подзаголовок «о …»
            p.paragraph_format.space_after = Pt(6)
        else:
            p.alignment = WD_ALIGN_PARAGRAPH.JUSTIFY
            p.paragraph_format.first_line_indent = Cm(1.25)
    doc.save(str(path))
    return path
