"""Build the reusable internal form, not a sendable legal digest.

Usage: digest_template.py REFERENCE.pptx TEMPLATE.pptm
Template placeholders must be replaced with current verified facts before release.
"""
import argparse
import io
import re
from copy import deepcopy
from pathlib import Path
from zipfile import ZipFile, ZIP_DEFLATED
import cv2
import numpy as np
import qrcode
from pptx import Presentation
from pptx.util import Inches, Pt
from pptx.dml.color import RGBColor
from pptx.enum.shapes import MSO_SHAPE
from lxml import etree as E

MAP = 'https://luxtendebant-ux.github.io/Sanctions_map_v.2.1/'
CONTACT = 'TradePolicyCompliance@irkutskoil.ru'
NAVY, TEAL, PALE = '104D4D', '008873', 'EEF5F2'
STAMP = 'Карта 2.1 · {MODEL_VERSION} · {RELEASE_DATE}'
SECTIONS = [
 ('Резюме и содержание', 'Три главных изменения; что применяется сейчас; ближайший срок.\nЧисла — только из пересчитанных приложений.\nПереход к разделам по кнопкам.'),
 ('Принятые акты и охват', 'Орган → акт и пункт → дата акта → дата применения.\nИменованное включение / замораживание / запрет сделок / экспортный контроль — раздельно.\nНовые записи, изменения и исключения — раздельно.'),
 ('Новые включения', 'Точное имя / alias / идентификатор → приложение и позиция → правовой эффект.\nРоссийская связь третьестранового объекта — с подтверждающим источником.\nПолные перечни при необходимости — на дополнительных слайдах.'),
 ('Меры, исключения и сроки', 'Норма → адресат запрета → объект операции → юрисдикционная связь.\nДата применения, часовой пояс срока, wind-down, исключение или разрешение.\nНомер приложения проверяется по первичному акту.'),
 ('Частная нефтяная компания: вывод', 'Применимость: какая операция и при каком условии затронута.\nПоследствие: только следующее из изученной принятой нормы.\nДействие: что проверить в банке, договоре, грузе, судне или сервисе.\nБез данных об операциях компании адресное воздействие не установлено.'),
 ('ТЭК России: вывод', 'Добыча / сервис / переработка / логистика / страхование / расчёты.\nДля каждого затронутого сегмента: норма → реальное ограничение → действие.\nНет основания в изученных актах — не заявлять последствие.'),
 ('Практические действия', 'Действие → объект проверки → применимая норма → срок.\nНе вводить общий запрет там, где норма адресная.\nНе выдавать совпадение имени за установленное тождество.'),
 ('Сверка источников', 'Акт и источник → проверенный объём → пункт / приложение / позиция.\nПересчёт итогов и сверка имён, идентификаторов, дат и исключений.\nОграничения сверки — в сопроводительном письме.'),
 ('Источники и QR', 'Кликабельный первичный акт и краткая подпись QR.\nQR источника ведёт на точный официальный документ.\nQR содержания на обложке и последней странице содержит публичное краткое резюме.\nЗакрытые сведения и ключи в QR не включаются.')]


def text(slide, value, x, y, w, h, size=18, color=NAVY, bold=False, name=None):
    shape = slide.shapes.add_textbox(Inches(x), Inches(y), Inches(w), Inches(h))
    if name: shape.name = name
    tf = shape.text_frame; tf.clear(); tf.word_wrap = True
    tf.margin_left = tf.margin_right = Inches(.03)
    tf.margin_top = tf.margin_bottom = Inches(.02)
    for i, line in enumerate(value.split('\n')):
        p = tf.paragraphs[0] if not i else tf.add_paragraph()
        p.text = line; p.space_after = Pt(10)
        for r in p.runs:
            r.font.name = 'Arial'; r.font.size = Pt(size); r.font.bold = bold
            r.font.color.rgb = RGBColor.from_string(color)
    return shape


def qr(slide, value, x, y, caption, role, caption_color=NAVY):
    image = qrcode.make(value, box_size=8, border=4).convert('RGB')
    decoded, _, _ = cv2.QRCodeDetector().detectAndDecode(np.asarray(image))
    if decoded != value: raise ValueError('QR decode does not match payload')
    buf = io.BytesIO(); image.save(buf, format='PNG'); buf.seek(0)
    s = slide.shapes.add_picture(buf, Inches(x), Inches(y), width=Inches(1.7), height=Inches(1.7))
    s.name = 'CM21 QR: '+role
    s._element.xpath('.//p:cNvPr')[0].set('descr', value)
    if value.startswith('https://'): s.click_action.hyperlink.address = value
    text(slide, caption, x-.05, y+1.73, 1.85, .55, 11, caption_color)


def build(reference, output):
    ref = Presentation(reference)
    p = Presentation(); p.slide_width = ref.slide_width; p.slide_height = ref.slide_height
    slides = []
    for i, (title, body) in enumerate([('Санкционный дайджест', '')]+SECTIONS):
        s = p.slides.add_slide(p.slide_layouts[6]); slides.append(s)
        s.background.fill.solid(); s.background.fill.fore_color.rgb = RGBColor.from_string('FFFFFF')
        header = s.shapes.add_shape(MSO_SHAPE.ROUNDED_RECTANGLE, 0, 0, p.slide_width, Inches(.8))
        header.fill.solid(); header.fill.fore_color.rgb=RGBColor.from_string(NAVY); header.line.fill.background()
        text(s, title, .45, .16, 8.3, .5, 23, 'FFFFFF', True, 'CM21 section title')
        text(s, STAMP, 9.0, .14, 3.8, .53, 10, 'D7E9E4', name='CM21 model stamp')
        if i:
            panel = s.shapes.add_shape(MSO_SHAPE.ROUNDED_RECTANGLE, Inches(.45), Inches(1.18), Inches(12.4), Inches(4.75))
            panel.fill.solid(); panel.fill.fore_color.rgb=RGBColor.from_string(PALE); panel.line.fill.background()
            text(s, body, .7, 1.45, 11.8, 3.9, 21, name='CM21 template instructions')
            text(s, '[Источник: акт, пункт / приложение / позиция]', .7, 6.05, 10.8, .4, 12, name='CM21 source locator').click_action.hyperlink.address=MAP
        else:
            text(s, 'ВНУТРЕННЯЯ ТИПОВАЯ ФОРМА — НЕ ДЛЯ ОТПРАВКИ', .7, 1.25, 9.5, .6, 21, TEAL, True)
            text(s, '[Орган / дата принятия / предмет выпуска]\n[Два–три подтверждённых изменения]\n[Краткий практический вывод]', .7, 2.2, 9.1, 2.4, 25)
            qr(s, 'Шаблон CM21. Публичное резюме текущего выпуска заполняется после сверки первичных актов.', 10.4, 2.1, 'Краткое содержание', 'content')
        text(s, 'Строго конфиденциально. Распространение/пересылка запрещены.', 4.7, 7.08, 8.0, .25, 10)
    # Preserve the sample closing page, including its building, logo and contact.
    closing = p.slides.add_slide(p.slide_layouts[6]); slides.append(closing)
    source = ref.slides[-1]
    mapping = {}
    for rel in source.part.rels.values():
        if rel.reltype.endswith(('/image', '/hyperlink')):
            mapping[rel.rId] = closing.part.relate_to(rel.target_ref if rel.is_external else rel.target_part, rel.reltype, rel.is_external)
    for shape in source.shapes:
        if shape.has_text_frame:
            value = shape.text
            if re.fullmatch(r'\s*\d+\s*/\s*\d+\s*', value) or 'Автоматическая сборка' in value or 'github.io/' in value or 'Краткое содержание' in value: continue
        # Replace the sample's stale content QR with the current summary QR.
        if shape.shape_type == 13 and shape.left > p.slide_width*.7 and shape.top < p.slide_height*.45: continue
        element = deepcopy(shape.element)
        for node in element.iter():
            for key, value in list(node.attrib.items()):
                if key.startswith('{http://schemas.openxmlformats.org/officeDocument/2006/relationships}') and value in mapping: node.set(key, mapping[value])
        closing.shapes._spTree.insert_element_before(element, 'p:extLst')
    text(closing, STAMP, .55, .1, 7, .5, 10, 'FFFFFF', name='CM21 model stamp')
    qr(closing, 'Шаблон CM21. Публичное резюме текущего выпуска заполняется после сверки первичных актов.', 10.7, .45, '', 'content', 'FFFFFF')
    text(closing, 'Краткое содержание', 10.45, 2.8, 2.4, .4, 11, 'FFFFFF')
    for shape in closing.shapes:
        if shape.has_text_frame and CONTACT in shape.text: shape.click_action.hyperlink.address='mailto:'+CONTACT
    # Bidirectional navigation; every section remains reachable after pagination.
    toc = slides[1]
    qr(slides[-2], MAP, 10.4, 3.8, 'Комплаенс-карта 2.1', 'map')
    for index, slide in enumerate(slides):
        text(slide, f'{index+1} / {len(slides)}', .45, 7.03, 1.0, .35, 11, '617A71' if index<len(slides)-1 else 'FFFFFF', name='CM21 page number')
        if index != 1:
            b=text(slide, 'Содержание', 1.7, 7.03, 1.4, .35, 11, TEAL if index<len(slides)-1 else 'FFFFFF', name='CM21 TOC link'); b.click_action.target_slide=toc
    # Agenda uses explicit internal slide relationships, never stale sample links.
    for j in range(2,len(slides)):
        b=text(toc, str(j+1), .7+(j-2)*1.3, 5.45, 1.0, .4, 16, TEAL, True)
        b.click_action.target_slide=slides[j]
    tmp = Path(output).with_suffix('.pptx'); p.save(tmp)
    with ZipFile(tmp) as z: parts={n:z.read(n) for n in z.namelist()}
    types=E.fromstring(parts['[Content_Types].xml'])
    for node in types:
        if node.get('PartName')=='/ppt/presentation.xml': node.set('ContentType','application/vnd.ms-powerpoint.presentation.macroEnabled.main+xml')
    parts['[Content_Types].xml']=E.tostring(types,encoding='UTF-8',xml_declaration=True,standalone=True)
    with ZipFile(output,'w',ZIP_DEFLATED) as z:
        for name, raw in parts.items(): z.writestr(name,raw)
    return len(slides)


if __name__=='__main__':
    a=argparse.ArgumentParser(description=__doc__);a.add_argument('reference');a.add_argument('output');v=a.parse_args()
    print('Internal template slides:',build(v.reference,v.output))
